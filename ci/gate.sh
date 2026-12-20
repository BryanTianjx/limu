#!/usr/bin/env bash
# ci/gate.sh — record the real exit code of every command a CI job runs.
#
# Usage (source this file, then call gate and summary in the same shell):
#   source ci/gate.sh
#   gate <name> <command> [args...]
#   summary
#
# `gate` never aborts the job: it writes the exit code to
# ci-evidence/commands.tsv and prints the log on failure. `summary` exits
# non-zero if any recorded command failed, so a green job means every gate
# command really returned 0.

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
  local total pass
  mkdir -p "$EVIDENCE_DIR"
  total="$(wc -l < "$EVIDENCE_DIR/commands.tsv" | tr -d ' ')"
  pass="$(awk -F'\t' '$2==0' "$EVIDENCE_DIR/commands.tsv" | wc -l | tr -d ' ')"
  {
    echo "commit=${GITHUB_SHA:-$(git rev-parse HEAD 2>/dev/null || echo unknown)}"
    echo "runner=${RUNNER_NAME:-local}"
    echo "python=${PYTHON:-$(python3 --version 2>&1)}"
    echo "total=$total pass=$pass fail=$((total - pass))"
  } | tee "$EVIDENCE_DIR/summary.txt"
  [ "$((total - pass))" -eq 0 ]
}