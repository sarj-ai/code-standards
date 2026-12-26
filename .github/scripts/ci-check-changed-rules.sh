#!/usr/bin/env bash
set -euo pipefail

root=$(git rev-parse --show-toplevel)
cd "$root"
selected=()
paths=(packages/{contracts,python,sql,iac,standards}/{src,tests})
for engine in python sql iac text; do
  folder="packages/$engine/src/*/rules"
  [[ $engine != text ]] || folder=packages/standards/src/sarj_standards/libs/linting/text_rules
  changed=$(git diff --no-renames --diff-filter=d --name-only HEAD^1 HEAD -- "$folder/*.py")
  ids=$(xargs -r sed -nE 's/^    id\b[^"]*"([a-z0-9-]+)"$/\1/p' <<<"$changed")
  for id in $ids; do
    selected+=(--rule "$engine:$id")
    [[ $engine != text ]] || paths=(.)
  done
done
if [[ ${#selected[@]} == 0 ]]; then
  echo 'No Python, SQL, IaC or text rule changed.'
  exit 0
fi
uv run --project packages/standards code-standards --root . check "${selected[@]}" "${paths[@]}" || {
  status=$?
  [[ $status != 1 ]] || echo '::error::A rule changed here reports the errors above in this repository. Fix the code or narrow the rule: main checks every file and fails on them after the merge.'
  exit "$status"
}
