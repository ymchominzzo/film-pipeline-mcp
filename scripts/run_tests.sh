#!/usr/bin/env sh
# Full unit test suite for film-pipeline-mcp.
#
# Discovers every tests/test_*.py (so a new test file can never be left out of
# CI again), runs each with the current python3, sums the "ALL PASS (N tests)"
# counts and exits non-zero when any file fails.
#
#   sh scripts/run_tests.sh            # from the repo root (or anywhere)
#   PYTHON=python3.12 sh scripts/run_tests.sh
set -u

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PY=${PYTHON:-python3}
cd "$ROOT" || exit 2

fail=0
total=0
files=0
for t in tests/test_*.py; do
  [ -f "$t" ] || continue
  files=$((files + 1))
  echo "=== $t"
  out=$("$PY" "$t" 2>&1)
  code=$?
  printf '%s\n' "$out" | tail -n 3
  if [ $code -ne 0 ]; then
    echo "FAIL $t (exit $code)"
    printf '%s\n' "$out" | tail -n 40
    fail=1
    continue
  fi
  n=$(printf '%s\n' "$out" | sed -n 's/.*ALL PASS (\([0-9][0-9]*\) tests).*/\1/p' | tail -n 1)
  total=$((total + ${n:-0}))
done

echo "---"
echo "files: $files  tests: $total  failed: $fail"
[ $fail -eq 0 ]
