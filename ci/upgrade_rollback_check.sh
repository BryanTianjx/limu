#!/usr/bin/env bash
# G4 install / uninstall / upgrade / rollback drill.
#
# The five distributions ship separately, so the release gate has to
# prove what happens when one of them is not installed:
#
#   * uninstalling the MCP server leaves the other four working;
#   * uninstalling the Hindsight provider leaves the SDK and the MCP
#     server working, and the missing provider is reported with a
#     message that names the distribution to install;
#   * reinstalling the provider restores the full set (the rollback).
#
# The wheels have to exist already; the release gate builds them in
# the G3 group before this script runs.
set -euo pipefail

dist="${DIST_DIR:-dist}"
base="/tmp/memassure-upgrade-rollback"
rm -rf "$base"
mkdir -p "$base"

# The drill has to test the *current* tree, not whatever wheels happen
# to be lying around: a stale artifact would prove nothing about the
# code that is about to be shipped.
mkdir -p "$dist"
for package in core apps/cli providers/hindsight interfaces/sdk-python interfaces/mcp-server; do
  uv build "$package" --out-dir "$dist" >/dev/null
done

# ── the full set, then one distribution undone at a time ───────────────
python_bin="$base/full/bin/python"

uv venv --python 3.12 "$base/full"
uv pip install --no-cache --python "$python_bin" --find-links "$dist" "$dist"/*.whl

# The whole set is installed and usable.
"$python_bin" ci/install_matrix.py all-present

# Undo one distribution at a time.
uv pip uninstall --python "$python_bin" memassure-mcp
"$python_bin" ci/install_matrix.py mcp-removed

uv pip uninstall --python "$python_bin" memassure-provider-hindsight
"$python_bin" ci/install_matrix.py provider-removed

# Roll back: everything that was removed comes back, and so does the
# full surface.
uv pip install --no-cache --python "$python_bin" --find-links "$dist" \
  "$dist"/memassure_provider_hindsight-*.whl "$dist"/memassure_mcp-*.whl
"$python_bin" ci/install_matrix.py provider-restored

# ── the set without the provider, from the start ──────────────────────
#
# A fresh environment that never had the provider. This is the state a
# customer lands in when they install the SDK and the MCP server but
# not the provider: the MCP server must still start, and the missing
# provider must be reported as a clear message rather than as an
# unhandled traceback.
python2="$base/no-provider/bin/python"

uv venv --python 3.12 "$base/no-provider"
uv pip install --no-cache --python "$python2" --find-links "$dist" \
  "$dist"/memassure_mcp-*.whl "$dist"/memassure_cli-*.whl
"$python2" ci/install_matrix.py provider-absent
