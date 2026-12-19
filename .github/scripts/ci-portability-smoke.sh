#!/usr/bin/env bash
set -euo pipefail

run_smoke() {
  local label=$1
  shift
  local started=$SECONDS result=0
  "$@" || result=$?
  printf '%s: %ss (exit %s)\n' "$label" "$((SECONDS - started))" "$result" >>"$GITHUB_STEP_SUMMARY"
  return "$result"
}

run_smoke 'CLI, adoption, paths, and package-manager smoke' \
  uv run pytest -q tests/test_cli_startup.py tests/test_lifecycle.py tests/test_package_managers.py tests/test_consumer_cli.py &
pytest_pid=$!
run_smoke 'Revision-local pre-commit bundle smoke' \
  bash ../../.github/scripts/ci-precommit-smoke.sh &
precommit_pid=$!

status=0
wait "$pytest_pid" || status=1
wait "$precommit_pid" || status=1
exit "$status"
