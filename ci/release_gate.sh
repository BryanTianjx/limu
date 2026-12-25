#!/usr/bin/env bash
# G0..G5 release gate: one real check per gate group, and the
# machine-readable release manifest that says what the gate decided.
#
# The audit's rules for this gate:
#
#   * a P0 security failure fails the whole release gate;
#   * a check that did not run is not a pass -- a group with no
#     recorded command is NOT_CHECKED;
#   * partially passing distributions do not aggregate into a whole
#     pass;
#   * a group that already failed stays failed -- a later passing
#     command in the same group does not overwrite that failure;
#   * malformed, truncated or non-integer exit-code records are parse
#     errors, and a parse error fails the manifest instead of being
#     silently skipped;
#   * in complete mode (the full release gate) every command in this
#     file must be recorded, or the gate is INCOMPLETE and the job
#     fails -- a skipped command must not look like a passed one.
#
# The manifest is the authority for the job's exit status: `summary`
# returns non-zero when the manifest is a FAIL, and -- in complete
# mode, which this script requests -- when it is INCOMPLETE. A subset
# job that sources `ci/gate.sh` directly does not request completeness,
# so it may leave groups unrecorded and still exit 0.
#
# Every command below runs through ci/gate.sh, so its real exit code
# is recorded in commands.tsv and the manifest is built from those
# records rather than from an assumption.
#
# The groups are the ones the audit defined:
#
#   G0  security          -- the negative suite, the secret scan, bandit
#   G1  architecture      -- the layer rules, ruff, mypy
#   G2  provider_contract -- adapter contracts, entrypoints, SDK smoke
#   G3  package_matrix   -- the five distributions, installed on their own
#   G4  backup_restore    -- install/uninstall and upgrade/rollback
#   G5  release_packaging -- twine, licenses, artifact contents
set -u

unset PYTHONPATH VIRTUAL_ENV
export EVIDENCE_DIR="${EVIDENCE_DIR:-ci-evidence/release-gate}"
# A full-gate run is a fresh evidence set: stale commands from an
# earlier run must not satisfy completeness or mask a missing command.
mkdir -p "$EVIDENCE_DIR"
rm -f "$EVIDENCE_DIR/commands.tsv" "$EVIDENCE_DIR/gate-manifest.json" "$EVIDENCE_DIR/summary.txt"
source ci/gate.sh
export DIST_DIR="${DIST_DIR:-dist}"
mkdir -p "$DIST_DIR"

# ── G0: security (P0 -- a failure here fails the release gate) ────────
gate security-negative-suite uv run pytest tests/negative -q
gate security-secret-scan bash ci/secret_scan.sh
gate security-bandit uv run --with bandit bandit -r core apps providers interfaces \
  --severity-level high -f json -o "$EVIDENCE_DIR/bandit-high.json"

# ── G1: architecture, types and code quality ──────────────────────────
gate architecture-layer-rules uv run pytest tests/architecture -q
gate architecture-ruff uv run ruff check .
gate architecture-mypy uv run --with mypy mypy core apps providers interfaces \
  --ignore-missing-imports

# ── G2: provider / CLI / SDK / MCP contracts ──────────────────────────
gate provider-adapter-contracts uv run pytest tests/test_adapter_contracts.py \
  tests/negative/test_p0_contract.py -q
gate provider-entrypoint-consistency uv run pytest tests/test_entrypoint_consistency.py -q
gate provider-sdk-smoke uv run python ci/sdk_smoke.py

# ── G3: the five distributions, each installed on its own ─────────────
gate package-build-core uv build core --out-dir "$DIST_DIR"
gate package-build-cli uv build apps/cli --out-dir "$DIST_DIR"
gate package-build-provider uv build providers/hindsight --out-dir "$DIST_DIR"
gate package-build-sdk uv build interfaces/sdk-python --out-dir "$DIST_DIR"
gate package-build-mcp uv build interfaces/mcp-server --out-dir "$DIST_DIR"
gate package-install-core bash ci/install_one.sh limu-core limu_core
gate package-install-cli bash ci/install_one.sh limu-cli limu_cli
gate package-install-provider bash ci/install_one.sh limu-provider-hindsight \
  limu_provider_hindsight
gate package-install-sdk bash ci/install_one.sh limu limu
gate package-install-mcp bash ci/install_one.sh limu-mcp limu_mcp
gate package-pep420-order-core-cli-provider-sdk-mcp bash ci/pep420_check.sh \
  "limu_core limu_cli limu_provider_hindsight limu limu_mcp"
gate package-pep420-order-mcp-sdk-provider-cli-core bash ci/pep420_check.sh \
  "limu_mcp limu limu_provider_hindsight limu_cli limu_core"

# ── G4: backup / restore / upgrade ────────────────────────────────────
# The install/uninstall and upgrade/rollback drill. It is a separate
# script because it creates and destroys virtual environments.
gate backup-restore-upgrade bash ci/upgrade_rollback_check.sh

# ── G5: release packaging ─────────────────────────────────────────────
gate release-twine-check bash -c 'set -euo pipefail; uv run --with twine twine check "$DIST_DIR"/*'
gate release-licenses uv run --with pip-licenses python ci/check_licenses.py
gate release-artifact-contents bash ci/check_artifact_contents.sh "$DIST_DIR"

# The full release gate must be complete, not just have its recorded
# commands pass: a skipped command is NOT_CHECKED and blocks the gate.
export GATE_EXPECT_COMPLETE=1
summary
