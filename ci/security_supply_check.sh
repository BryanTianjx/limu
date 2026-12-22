#!/usr/bin/env bash
# Supply-chain checks for G3: distribution metadata, licenses, and artifact
# contents. Secret scanning of tracked sources is separate (ci-security.yml).
set -u

unset PYTHONPATH VIRTUAL_ENV
export EVIDENCE_DIR="${EVIDENCE_DIR:-ci-evidence/supply-chain}"
source ci/gate.sh
export DIST_DIR="${DIST_DIR:-dist}"
mkdir -p "$DIST_DIR"

PACKAGES=(core apps/cli providers/hindsight interfaces/sdk-python interfaces/mcp-server)
for p in "${PACKAGES[@]}"; do
  gate "build-$p" uv build "$p" --out-dir "$DIST_DIR"
done

gate install-all-clean-venv bash -c '
  set -euo pipefail
  rm -rf /tmp/memassure-supply-venv
  uv venv --python 3.12 /tmp/memassure-supply-venv
  uv pip install --no-cache --python /tmp/memassure-supply-venv/bin/python "$DIST_DIR"/*.whl
'

gate twine-check bash -c 'set -euo pipefail; uv run --with twine twine check "$DIST_DIR"/*'

gate licenses uv run --with pip-licenses python ci/check_licenses.py

gate artifact-contents bash ci/check_artifact_contents.sh "$DIST_DIR"

summary