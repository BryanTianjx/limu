#!/usr/bin/env bash
# Install one distribution into a clean venv and run its public entry smoke.
# Usage: ci/install_one.sh <distribution-name> <wheel-name>
set -euo pipefail

dist="$1"
wheel="$2"
venv="/tmp/memassure-one-${dist}"
rm -rf "$venv"
uv venv --python 3.12 "$venv"
# --no-cache: the five wheels always carry the same file name
# ("<name>-0.1.0-py3-none-any.whl"), so a cache keyed by that name can
# serve the *previous* build. The matrix has to test the artifacts it
# just built, not a cached copy of them (REV-011).
uv pip install --no-cache --python "$venv/bin/python" --find-links "${DIST_DIR:-dist}" "${DIST_DIR:-dist}/${wheel}-"*.whl
PATH="$venv/bin:$PATH" "$venv/bin/python" ci/smoke_package.py "$dist"