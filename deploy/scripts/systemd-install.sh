#!/usr/bin/env bash
# Install a user-level systemd unit for the selected Compose profile.
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
MODE="${HINDSIGHT_DEPLOY_MODE:-basic}"
SERVICE_NAME="hindsight"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT_FILE="$UNIT_DIR/$SERVICE_NAME.service"
UNINSTALL=false

while (($#)); do
  case "$1" in
    --mode) [[ $# -ge 2 ]] || { echo "Missing mode" >&2; exit 2; }; MODE="$2"; shift 2 ;;
    --uninstall) UNINSTALL=true; shift ;;
    -h|--help) echo "Usage: $0 [--mode basic|production] [--uninstall]"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

if [[ "$UNINSTALL" == true ]]; then
  systemctl --user disable --now "$SERVICE_NAME.service" 2>/dev/null || true
  rm -f "$UNIT_FILE"
  systemctl --user daemon-reload
  echo "Removed $UNIT_FILE"
  exit 0
fi

[[ "$MODE" == basic || "$MODE" == production ]] || { echo "Mode must be basic or production" >&2; exit 2; }
[[ "$REPO_ROOT" != *[[:space:]]* ]] || { echo "Repository path must not contain whitespace for this systemd unit generator" >&2; exit 1; }
COMPOSE_DIR="$REPO_ROOT/deploy/compose/$MODE"
COMPOSE_FILE="$COMPOSE_DIR/hindsight.yaml"
ENV_FILE="$COMPOSE_DIR/.env"
[[ -f "$COMPOSE_FILE" ]] || { echo "Missing compose file: $COMPOSE_FILE" >&2; exit 1; }
[[ -f "$ENV_FILE" ]] || { echo "Missing env file: $ENV_FILE (copy .env.example first)" >&2; exit 1; }

# Same optional local deviation as deploy.sh: the read-only Hermes
# credential mount is a separate override, included only when the path
# is known. A unit that hardcoded the base file would silently drop the
# mount, so the file list is baked in at install time.
COMPOSE_FILES=("$COMPOSE_FILE")
CREDENTIAL_CONFIGURED=0
CREDENTIAL_ENV_LINE=""
if [[ "${HERMES_AUTH_JSON_HOST+x}" ]]; then
  [[ -n "$HERMES_AUTH_JSON_HOST" ]] || {
    echo "HERMES_AUTH_JSON_HOST is set but empty; refusing to install." >&2
    exit 1
  }
  [[ -f "$HERMES_AUTH_JSON_HOST" ]] || {
    echo "Hermes credential file does not exist: $HERMES_AUTH_JSON_HOST" >&2
    exit 1
  }
  if [[ "$HERMES_AUTH_JSON_HOST" == *[[:space:]]* ||
        "$HERMES_AUTH_JSON_HOST" == *\"* ||
        "$HERMES_AUTH_JSON_HOST" == *\\* ||
        "$HERMES_AUTH_JSON_HOST" == *%* ]]; then
    echo "Hermes credential path contains unsupported systemd characters." >&2
    exit 1
  fi
  # systemd does not inherit arbitrary variables from the installer shell.
  CREDENTIAL_ENV_LINE="Environment=HERMES_AUTH_JSON_HOST=$HERMES_AUTH_JSON_HOST"
  CREDENTIAL_CONFIGURED=1
elif grep -Eq '^[[:space:]]*(export[[:space:]]+)?HERMES_AUTH_JSON_HOST=' "$ENV_FILE"; then
  CREDENTIAL_CONFIGURED=1
fi
if [[ "$CREDENTIAL_CONFIGURED" == 1 ]]; then
  CRED_OVERRIDE="$COMPOSE_DIR/hindsight.auth-mount.yaml"
  [[ -f "$CRED_OVERRIDE" ]] || { echo "Missing credential override: $CRED_OVERRIDE" >&2; exit 1; }
  COMPOSE_FILES+=("$CRED_OVERRIDE")
fi
COMPOSE_ARGS=""
COMPOSE_ARG_ARRAY=()
for f in "${COMPOSE_FILES[@]}"; do
  COMPOSE_ARGS+=" -f $f"
  COMPOSE_ARG_ARRAY+=(-f "$f")
done

command -v docker >/dev/null 2>&1 || { echo "Docker not found" >&2; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker daemon unavailable" >&2; exit 1; }
docker compose --env-file "$ENV_FILE" "${COMPOSE_ARG_ARRAY[@]}" config >/dev/null || {
  echo "Compose configuration is invalid; refusing to install the unit." >&2
  exit 1
}

DOCKER_BIN="$(command -v docker)"
mkdir -p "$UNIT_DIR"
chmod 700 "$UNIT_DIR"
chmod 600 "$ENV_FILE"

cat > "$UNIT_FILE" <<EOF
[Unit]
Description=Hindsight Compose Deployment ($MODE)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=$COMPOSE_DIR
$CREDENTIAL_ENV_LINE
ExecStart=$DOCKER_BIN compose --env-file $ENV_FILE$COMPOSE_ARGS up -d
ExecStop=$DOCKER_BIN compose --env-file $ENV_FILE$COMPOSE_ARGS stop
TimeoutStartSec=300
TimeoutStopSec=120

[Install]
WantedBy=default.target
EOF
chmod 600 "$UNIT_FILE"
systemctl --user daemon-reload
systemctl --user enable --now "$SERVICE_NAME.service"
echo "Installed and started $UNIT_FILE"
echo "Check: systemctl --user status $SERVICE_NAME.service"
echo "Logs:  journalctl --user -u $SERVICE_NAME.service"

# ── Also install the boot catch-up backup unit ─────────────────────────────
# Only when the backup script it runs actually exists: installing a unit whose
# ExecStart is missing makes every boot log a failure and gives false confidence
# that a catch-up backup ran. The unit is optional, so skip with a notice.
BACKUP_SCRIPT="${HINDSIGHT_BACKUP_SCRIPT:-}"
if [[ -n "$BACKUP_SCRIPT" && -x "$BACKUP_SCRIPT" ]]; then
  CATCHUP_UNIT_FILE="$UNIT_DIR/hindsight-backup-catchup.service"
  cat > "$CATCHUP_UNIT_FILE" <<EOF
[Unit]
Description=Hindsight External boot catch-up backup
Documentation=file://$REPO_ROOT/README.md
After=network-online.target hindsight.service
Wants=hindsight.service

[Service]
Type=oneshot
# LOCAL DEVIATION: --catch-up makes the run a no-op when a verified backup is
# already fresh. This host is WSL and is powered off overnight, so the fixed
# daily cron slot never fires on those days; without the gate every boot
# would take a redundant full dump.
ExecStart=$BACKUP_SCRIPT --mode $MODE --catch-up
TimeoutStartSec=300

[Install]
WantedBy=default.target
EOF
  chmod 600 "$CATCHUP_UNIT_FILE"
  systemctl --user daemon-reload
  systemctl --user enable "$CATCHUP_UNIT_FILE"
  echo "Installed $CATCHUP_UNIT_FILE"
else
  echo "Skipping catch-up backup unit: set HINDSIGHT_BACKUP_SCRIPT to enable (optional)." >&2
fi
echo "For boot without an active login, enable user lingering if appropriate."

