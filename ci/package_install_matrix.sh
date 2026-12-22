#!/usr/bin/env bash
# G3 pep420-matrix: build all five distributions, install each in its own
# clean venv, and install them together in both supported orders.
set -u

unset PYTHONPATH VIRTUAL_ENV
export EVIDENCE_DIR="${EVIDENCE_DIR:-ci-evidence/pep420-matrix}"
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

for i in "${!DIST_NAMES[@]}"; do
  gate "install-${DIST_NAMES[$i]}" \
    bash ci/install_one.sh "${DIST_NAMES[$i]}" "${WHEEL_NAMES[$i]}"
done

gate pep420-order-core-cli-provider-sdk-mcp bash ci/pep420_check.sh \
  "memassure_core memassure_cli memassure_provider_hindsight memassure memassure_mcp"

gate pep420-order-mcp-sdk-provider-cli-core bash ci/pep420_check.sh \
  "memassure_mcp memassure memassure_provider_hindsight memassure_cli memassure_core"

summary