#!/usr/bin/env bash
# Validate both Compose profiles, including the fail-closed credential mount.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
for mode in basic production; do
  tmp="$(mktemp -d)"
  cp -r "$root/deploy/compose/$mode/." "$tmp/"
  cp "$tmp/.env.example" "$tmp/.env"
  docker compose --env-file "$tmp/.env" -f "$tmp/hindsight.yaml" config --quiet
  echo "compose config OK: $mode"
  if [ "$mode" = "basic" ]; then
    : > "$tmp/auth.json"
    HERMES_AUTH_JSON_HOST="$tmp/auth.json" \
      docker compose --env-file "$tmp/.env" \
      -f "$tmp/hindsight.yaml" -f "$tmp/hindsight.auth-mount.yaml" \
      config --quiet
    echo "compose config OK: $mode (credential override)"
    if env -u HERMES_AUTH_JSON_HOST \
      docker compose --env-file "$tmp/.env" \
      -f "$tmp/hindsight.yaml" -f "$tmp/hindsight.auth-mount.yaml" \
      config --quiet 2>/dev/null; then
      echo "ERROR: credential override must require HERMES_AUTH_JSON_HOST" >&2
      rm -rf "$tmp"
      exit 1
    fi
    echo "compose config OK: $mode (override fails closed when unset)"
  fi
  rm -rf "$tmp"
done