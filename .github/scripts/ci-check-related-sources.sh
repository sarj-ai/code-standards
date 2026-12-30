#!/usr/bin/env bash
set -euo pipefail

root=$(git rev-parse --show-toplevel)
cd "$root"
sources=(packages/contracts/src packages/python/src packages/sql/src packages/iac/src packages/standards/src)
changed=$(git diff --no-renames --diff-filter=d --name-only HEAD^1 HEAD -- "${sources[@]}")
related=$(uv run --project packages/standards python .github/scripts/ci_related_sources.py "${sources[@]/#/--source=}" <<<"$changed")
codes=$(grep '/rules/' <<<"$changed" | xargs -r sed -nE 's/^    code\b[^"]*"(SARJ[0-9]+)"$/\1/p' | paste -sd '|' || true)
if [[ -n "$codes" ]]; then
  suppressing=$(git grep -lE "# sarj-noqa:.*\b($codes)\b" -- packages/{contracts,python,sql,iac,standards}/{src,tests}/'*.py' || true)
  related=$(sort -u <<<"$related${suppressing:+$'\n'$suppressing}")
fi
if [[ -z "$related" ]]; then
  echo 'No Python source module changed.'
  exit 0
fi
mapfile -t paths <<<"$related"
uv run --project packages/standards code-standards --root . analyze "${paths[@]}" || {
  status=$?
  [[ $status != 1 ]] || echo '::error::Fix the errors above even in lines or files you did not change: main checks every file and fails on them after the merge. If the last CI run on main fails with the same error, wait for its fix and merge main into this branch.'
  exit "$status"
}
