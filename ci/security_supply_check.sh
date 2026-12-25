#!/usr/bin/env bash
# Supply-chain checks for G3: distribution metadata, licenses, and artifact
# contents. Secret scanning of tracked sources is separate (ci-security.yml).
set -u

unset PYTHONPATH VIRTUAL_ENV
export EVIDENCE_DIR="${EVIDENCE_DIR:-ci-evidence/supply-chain}"
source ci/gate.sh
export DIST_DIR="${DIST_DIR:-dist}"
mkdir -p "$DIST_DIR"

# Unrolled, not looped: the manifest parses these `gate` lines into the
# expected-command list, and a loop variable would not be a literal name.
gate build-core uv build core --out-dir "$DIST_DIR"
gate build-apps-cli uv build apps/cli --out-dir "$DIST_DIR"
gate build-providers-hindsight uv build providers/hindsight --out-dir "$DIST_DIR"
gate build-interfaces-sdk-python uv build interfaces/sdk-python --out-dir "$DIST_DIR"
gate build-interfaces-mcp-server uv build interfaces/mcp-server --out-dir "$DIST_DIR"

gate install-all-clean-venv bash -c '
  set -euo pipefail
  rm -rf /tmp/limu-supply-venv
  uv venv --python 3.12 /tmp/limu-supply-venv
  uv pip install --no-cache --python /tmp/limu-supply-venv/bin/python "$DIST_DIR"/*.whl
'

gate twine-check bash -c 'set -euo pipefail; uv run --with twine twine check "$DIST_DIR"/*'

gate licenses uv run --with pip-licenses python ci/check_licenses.py

gate artifact-contents bash ci/check_artifact_contents.sh "$DIST_DIR"

# This script is a gate for its own nine commands. Scope completeness
# to them so it fails when one never ran, instead of silently relying
# on the other commands of its group. The names are recorded with "/"
# replaced by "-" (see ci/gate.sh), so they are written in that form.
export GATE_EXPECT_COMPLETE=1
export GATE_EXPECT_COMMANDS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/security_supply_check.sh"

summary
