#!/usr/bin/env bash
# ci/gate.sh — record the real exit code of every command a CI job runs.
#
# Usage (source this file, then call gate and summary in the same shell):
#   source ci/gate.sh
#   gate <name> <command> [args...]
#   summary
#
# `gate` never aborts the job: it writes the exit code to
# ci-evidence/commands.tsv and prints the log on failure. `summary`
# exits non-zero if any recorded command failed, and when the manifest
# is a FAIL -- so a green job means every gate command really returned
# 0. A subset job is allowed to leave groups unrecorded; the full
# release gate passes completeness explicitly and must then have every
# command recorded, or it is INCOMPLETE and the job fails.

set -u

# An inherited PYTHONPATH can shadow the distribution under test; CI must
# run against the artifacts it just built, not the developer's environment.
unset PYTHONPATH VIRTUAL_ENV

EVIDENCE_DIR="${EVIDENCE_DIR:-ci-evidence}"
mkdir -p "$EVIDENCE_DIR"
: > "$EVIDENCE_DIR/commands.tsv"

gate() {
  local name="$1"
  shift
  local safe="${name//\//-}"
  mkdir -p "$EVIDENCE_DIR"
  local log="$EVIDENCE_DIR/$safe.log"
  local start end rc cmddisplay
  start="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  "$@" >"$log" 2>&1
  rc=$?
  end="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  cmddisplay="${*//$'\n'/ }"
  cmddisplay="${cmddisplay//$'\t'/ }"
  printf '%s\t%d\t%s\t%s\t%s\n' "$safe" "$rc" "$start" "$end" "$cmddisplay" \
    >> "$EVIDENCE_DIR/commands.tsv"
  if [ "$rc" -ne 0 ]; then
    echo "### FAIL $name (exit $rc)"
    cat "$log"
  else
    echo "### PASS $name (exit 0)"
  fi
}

summary() {
  local total pass manifest_rc
  mkdir -p "$EVIDENCE_DIR"
  total="$(wc -l < "$EVIDENCE_DIR/commands.tsv" | tr -d ' ')"
  pass="$(awk -F'\t' '$2==0' "$EVIDENCE_DIR/commands.tsv" | wc -l | tr -d ' ')"
  {
    echo "commit=${GITHUB_SHA:-$(git rev-parse HEAD 2>/dev/null || echo unknown)}"
    echo "runner=${RUNNER_NAME:-local}"
    echo "python=${PYTHON:-$(python3 --version 2>&1)}"
    echo "total=$total pass=$pass fail=$((total - pass))"
  } | tee "$EVIDENCE_DIR/summary.txt"

  # The machine-readable release gate manifest (REV-011). The summary
  # above says which commands ran; the manifest says what the gate
  # groups decided, and it keeps "did not run" apart from "passed" --
  # a group with no recorded command is NOT_CHECKED, never PASS.
  #
  # The manifest is a deliverable of the job, so a failure to produce
  # it fails the job: an unwritten manifest is not a passing gate.
  manifest_rc=0
  if command -v python3 >/dev/null 2>&1; then
    manifest_args=(--evidence-dir "$EVIDENCE_DIR")
    if [ "${GATE_EXPECT_COMPLETE:-0}" = "1" ]; then
      if [ -n "${GATE_EXPECT_COMMANDS:-}" ]; then
        # Scoped completeness: a job that runs a subset is held to its
        # own command list, not to the full six-group release gate.
        manifest_args+=(--expect-complete-from "$GATE_EXPECT_COMMANDS")
      else
        manifest_args+=(--expect-complete)
      fi
    fi
    python3 "$(dirname "${BASH_SOURCE[0]}")/gate_manifest.py" \
      "${manifest_args[@]}" >/dev/null || manifest_rc=$?
  else
    echo "### FAIL gate-manifest (python3 is not available)" >&2
    manifest_rc=1
  fi
  if [ "$manifest_rc" -ne 0 ]; then
    echo "### FAIL gate-manifest (exit $manifest_rc)" >&2
  fi

  if [ "$((total - pass))" -ne 0 ]; then
    return 1
  fi
  if [ "$manifest_rc" -ne 0 ]; then
    return "$manifest_rc"
  fi
  return 0
}