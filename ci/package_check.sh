#!/usr/bin/env bash
# G3 packaging gate: clean builds, independent installs, full-install smoke,
# and PEP 420 namespace orders. Every command's real exit code is recorded.
set -u

export EVIDENCE_DIR="${EVIDENCE_DIR:-ci-evidence/package}"
source ci/gate.sh
export DIST_DIR="${DIST_DIR:-dist}"
mkdir -p "$DIST_DIR"

PACKAGES=(core apps/cli providers/hindsight interfaces/sdk-python interfaces/mcp-server)
DIST_NAMES=(
  memassure-core
  memassure-cli
  memassure-provider-hindsight
  memassure
  memassure-mcp
)
WHEEL_NAMES=(
  memassure_core
  memassure_cli
  memassure_provider_hindsight
  memassure
  memassure_mcp
)

for i in "${!PACKAGES[@]}"; do
  gate "build-${PACKAGES[$i]}" uv build "${PACKAGES[$i]}" --out-dir "$DIST_DIR"
done

gate install-all-clean-venv bash -c '
  set -euo pipefail
  rm -rf /tmp/memassure-full-venv
  uv venv --python 3.12 /tmp/memassure-full-venv
  uv pip install --no-cache --python /tmp/memassure-full-venv/bin/python "$DIST_DIR"/*.whl
  /tmp/memassure-full-venv/bin/python ci/wheel_check.py
'

for i in "${!DIST_NAMES[@]}"; do
  gate "install-${DIST_NAMES[$i]}" bash ci/install_one.sh "${DIST_NAMES[$i]}" "${WHEEL_NAMES[$i]}"
done

gate pep420-order-core-cli-provider-sdk-mcp bash ci/pep420_check.sh \
  "memassure_core memassure_cli memassure_provider_hindsight memassure memassure_mcp"

gate pep420-order-mcp-sdk-provider-cli-core bash ci/pep420_check.sh \
  "memassure_mcp memassure memassure_provider_hindsight memassure_cli memassure_core"

summary