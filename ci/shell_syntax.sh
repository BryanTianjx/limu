#!/usr/bin/env bash
# Shell syntax gate for every deployment helper script.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
status=0
for f in "$root"/deploy/scripts/*.sh; do
  if bash -n "$f"; then
    echo "bash -n OK: ${f#"$root"/}"
  else
    echo "bash -n FAILED: ${f#"$root"/}" >&2
    status=1
  fi
done
exit "$status"