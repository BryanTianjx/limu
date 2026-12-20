#!/usr/bin/env bash
# Workflow policy: no continue-on-error on critical gates, no pull_request_target.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
status=0
if grep -RnE 'continue-on-error:[[:space:]]*true' "$root/.forgejo/workflows"; then
  echo "policy FAILED: continue-on-error found in Forgejo workflows" >&2
  status=1
fi
if grep -RnE 'pull_request_target' "$root/.forgejo/workflows"; then
  echo "policy FAILED: pull_request_target found in Forgejo workflows" >&2
  status=1
fi
if [ "$status" -ne 0 ]; then
  exit 1
fi
echo "workflow policy OK"