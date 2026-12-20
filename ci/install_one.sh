#!/usr/bin/env bash
# Install one distribution into a clean venv and run its public entry smoke.
# Usage: ci/install_one.sh <distribution-name> <wheel-name>
set -euo pipefail

dist="$1"
wheel="$2"
venv="/tmp/memassure-one-${dist}"
rm -rf "$venv"
uv venv --python 3.12 "$venv"
uv pip install --python "$venv/bin/python" --find-links "${DIST_DIR:-dist}" "${DIST_DIR:-dist}/${wheel}-"*.whl
PATH="$venv/bin:$PATH" "$venv/bin/python" ci/smoke_package.py "$dist"