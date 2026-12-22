#!/usr/bin/env bash
# Install all five distributions into one target directory in the given order
# and verify the PEP 420 namespace package still exposes every public surface.
# Usage: ci/pep420_check.sh "<wheel-name> [<wheel-name> ...]"
set -euo pipefail

order="$1"
base="/tmp/pep420/$(printf '%s' "$order" | tr ' ' '-')"
rm -rf "$base"
mkdir -p "$base"

uv venv --python 3.12 "$base/checker"
purelib="$("$base/checker/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
target="${base}${purelib#*/checker}"
mkdir -p "$target"

for wheel in $order; do
  # --no-cache: the wheel file name does not change between builds, so a
  # cache keyed by that name can serve the previous build (REV-011).
  uv pip install --no-cache --python "$base/checker/bin/python" \
    --target "$target" --find-links "${DIST_DIR:-dist}" \
    "${DIST_DIR:-dist}/${wheel}-"*.whl
done

PYTHONPATH="$target" "$base/checker/bin/python" ci/namespace_check.py