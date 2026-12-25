#!/usr/bin/env bash
# The ci-release-check job as a script: supply chain, secrets, workflow
# policy and the artifact inventory.
#
# This job runs a subset of the G0..G5 suite. Completeness is scoped to
# the five commands below, so the job fails when one of them never
# runs -- but it is not the full six-group release gate, and the
# manifest records which groups it covers and which it leaves
# uncovered. A scoped PASS is a hard gate for this job's scope, not a
# claim that the whole release was checked.
#
# The full gate is ci/release_gate.sh; making this job the full gate
# is a separate decision and a separate change.
set -u

unset PYTHONPATH VIRTUAL_ENV

# Run from the repository root so the relative ci/ paths and the
# evidence defaults are stable no matter where the job is invoked from.
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

export EVIDENCE_DIR="${EVIDENCE_DIR:-$PWD/ci-evidence/release-gate}"
export DIST_DIR="${DIST_DIR:-$PWD/dist}"
mkdir -p "$EVIDENCE_DIR" "$DIST_DIR"

source ci/gate.sh

# The supply-chain script sources ci/gate.sh itself and would truncate
# this job's commands.tsv, so it gets its own evidence directory. The
# job still records the single `supply-chain` command, with the nested
# script's real exit code, and the nested script is a hard gate for its
# own nine commands.
gate supply-chain env EVIDENCE_DIR="$EVIDENCE_DIR/supply-chain" \
  bash ci/security_supply_check.sh

gate secret-scan bash ci/secret_scan.sh
gate workflow-policy bash ci/workflow_policy_check.sh
gate artifact-count bash -c 'test "$(ls dist/*.whl | wc -l)" -eq 5 && test "$(ls dist/*.tar.gz | wc -l)" -eq 5'
gate artifact-inventory bash -c 'ls -l dist && sha256sum dist/* > dist/SHA256SUMS && cat dist/SHA256SUMS'

# Scoped completeness: held to the five commands this job runs. Without
# this, the manifest would demand all six groups and the job could never
# pass; with the full list instead, it would demand commands that do
# not belong to this job.
export GATE_EXPECT_COMPLETE=1
export GATE_EXPECT_COMMANDS="$REPO_ROOT/ci/release_check.sh"
summary
