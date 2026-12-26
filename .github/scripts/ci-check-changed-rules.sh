#!/usr/bin/env bash
set -euo pipefail

root=$(git rev-parse --show-toplevel)
cd "$root"
selected=()
for engine in python sql iac; do
  changed=$(git diff --no-renames --diff-filter=d --name-only HEAD^1 HEAD -- "packages/$engine/src/*/rules/*.py")
  ids=$(xargs -r sed -nE 's/^    id\b[^"]*"([a-z0-9-]+)"$/\1/p' <<<"$changed")
  for id in $ids; do
    selected+=(--rule "$engine:$id")
  done
done
if [[ ${#selected[@]} == 0 ]]; then
  echo 'No Python, SQL or IaC rule changed.'
  exit 0
fi
uv run --project packages/standards code-standards --root . check "${selected[@]}" packages .github || {
  status=$?
  [[ $status != 1 ]] || echo '::error::A rule changed here reports the errors above in this repository. Fix the code or narrow the rule: main checks every file and fails on them after the merge.'
  exit "$status"
}
