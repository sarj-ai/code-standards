#!/usr/bin/env bash
set -euo pipefail

log=$(mktemp)
trap 'rm -f "$log"' EXIT
(npm run lint && npm run typecheck) >"$log" 2>&1 &
static=$!
status=0
bash ../../.github/scripts/ci-typescript-tests.sh "$@" || status=$?
wait "$static" || status=1
cat "$log"
exit "$status"
