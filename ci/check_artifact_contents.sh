#!/usr/bin/env bash
# Fail if a distribution artifact contains personal/runtime or key material.
set -euo pipefail

dist="${1:-dist}"
status=0
for artifact in "$dist"/*; do
  case "$artifact" in
    *.whl) listing="$(unzip -l "$artifact")" ;;
    *.tar.gz) listing="$(tar -tzf "$artifact")" ;;
    *) continue ;;
  esac
  if printf '%s\n' "$listing" | grep -E '(^|/)(\.env|id_rsa|id_ed25519|personal-bryan|\.hermes|.*\.pem|.*\.key)$' >/tmp/forbidden-paths.txt; then
    echo "forbidden path in $artifact:"
    cat /tmp/forbidden-paths.txt
    status=1
  fi
done
if [ "$status" -ne 0 ]; then
  exit 1
fi
echo "artifact contents OK"