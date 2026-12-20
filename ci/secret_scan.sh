#!/usr/bin/env bash
# Tracked-file secret scan. Allowlist entries are file substrings; every
# allowlisted hit is printed so a reviewer can confirm it is a dummy value.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"

patterns=(
  'AKIA[0-9A-Z]{16}'
  'ASIA[0-9A-Z]{16}'
  'ghp_[A-Za-z0-9]{36,}'
  'github_pat_[A-Za-z0-9_]{20,}'
  'gho_[A-Za-z0-9]{36,}'
  'ghs_[A-Za-z0-9]{36,}'
  'ghu_[A-Za-z0-9]{36,}'
  'glpat-[A-Za-z0-9_/-]{20,}'
  'xox[baprs]-[A-Za-z0-9-]{10,}'
  'AIza[0-9A-Za-z_-]{35}'
  '-----BEGIN ([A-Z ]+ )?PRIVATE KEY-----'
)

allow_file="ci/secret-allowlist.txt"
touch "$allow_file"
status=0
hits=0
while IFS= read -r pattern; do
  [ -z "$pattern" ] && continue
  if matches="$(git grep -n -E "$pattern" -- . ':!ci-evidence' ':!*.lock' 2>/dev/null)"; then
    while IFS= read -r line; do
      [ -z "$line" ] && continue
      file="${line%%:*}"
      if grep -Fq -- "$file" "$allow_file"; then
        echo "ALLOWLISTED: $line"
        continue
      fi
      echo "POSSIBLE SECRET: $line"
      status=1
      hits=$((hits + 1))
    done <<< "$matches"
  fi
done <<< "${patterns[@]}"

if [ "$hits" -gt 0 ]; then
  echo "secret scan FAILED: $hits unallowlisted possible secret(s)"
  exit 1
fi
echo "secret scan OK: no unallowlisted secrets"