#!/usr/bin/env bash
# G3 package-builds: clean builds of all five distributions plus a clean
# full-resolution install and functional smoke test.
set -u

unset PYTHONPATH VIRTUAL_ENV
export EVIDENCE_DIR="${EVIDENCE_DIR:-ci-evidence/package-builds}"
source ci/gate.sh
export DIST_DIR="${DIST_DIR:-dist}"
mkdir -p "$DIST_DIR"

PACKAGES=(core apps/cli providers/hindsight interfaces/sdk-python interfaces/mcp-server)

for p in "${PACKAGES[@]}"; do
  gate "build-$p" uv build "$p" --out-dir "$DIST_DIR"
done

gate install-all-clean-venv bash -c '
  set -euo pipefail
  rm -rf /tmp/memassure-full-venv
  uv venv --python 3.12 /tmp/memassure-full-venv
  uv pip install --no-cache --python /tmp/memassure-full-venv/bin/python "$DIST_DIR"/*.whl
  /tmp/memassure-full-venv/bin/python ci/wheel_check.py
'

summary