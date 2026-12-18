#!/usr/bin/env bash
set -euo pipefail

log=$(mktemp)
trap 'rm -f "$log"' EXIT
uv run basedpyright >"$log" 2>&1 &
typecheck=$!
status=0
bash ../../.github/scripts/ci-python-tests.sh "$@" || status=$?
wait "$typecheck" || status=1
cat "$log"
exit "$status"
