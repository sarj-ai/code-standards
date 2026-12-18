#!/usr/bin/env bash
set -e

run_check() {
  label="$1"
  shift
  started=$SECONDS
  "$@" && result=0 || result=$?
  printf '%s: %ss (exit %s)\n' "$label" "$((SECONDS - started))" "$result" >>"$GITHUB_STEP_SUMMARY"
  return "$result"
}
if [[ "${STATIC_EVENT:-}" == pull_request && "${STATIC_BASE:-}" =~ ^[0-9a-f]{40}$ ]]; then
  changed=$(git diff --no-renames --name-only "$STATIC_BASE" HEAD --)
  if [[ -n "$changed" ]] && ! grep -qvE '^(packages/(python|sql|iac|typescript)/(src|tests)/.+\.(py|ts|json|md)|apps/docs/src/generated/[^/]+\.json|packages/standards/src/sarj_standards/(schemas|configs)/rule-[^/]+\.json|diagnostic-baseline\.json)$' <<<"$changed"; then
    echo 'Standards lint, type and shell checks: skipped; only rule package sources and their generated artifacts changed, which these checks do not read' >>"$GITHUB_STEP_SUMMARY"
    exit 0
  fi
fi
run_check Ruff uv run ruff check src/ tests/ &
ruff_pid=$!
run_check 'Ruff release helpers' uv run ruff check ../../.github/scripts/*.py &
ruff_helpers_pid=$!
run_check Typecheck uv run basedpyright src/ tests/ ../../.github/scripts/*.py &
types_pid=$!
run_check ShellCheck uv run python -m sarj_standards.libs.repository.shell_checks --root ../.. --tool shellcheck &
shellcheck_pid=$!
run_check ShellFormat uv run python -m sarj_standards.libs.repository.shell_checks --root ../.. --tool shfmt &
shellformat_pid=$!
result=0
wait "$ruff_pid" || result=1
wait "$ruff_helpers_pid" || result=1
wait "$types_pid" || result=1
wait "$shellcheck_pid" || result=1
wait "$shellformat_pid" || result=1
exit "$result"
