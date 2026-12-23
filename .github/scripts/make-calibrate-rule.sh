#!/usr/bin/env bash
set -euo pipefail

corpus=${1:?usage: make calibrate-rule PLATFORM=<checkout> [RULE=<SARJ code or rule-name>] [BASE=origin/main] [JOBS=4]}
rule=${2:-}
base=${3:-origin/main}
jobs=${4:-4}
cache=${XDG_CACHE_HOME:-$HOME/.cache}/sarj/code-standards-calibration
repository=$PWD

linter_rules() {
  (cd "$1/packages/python" && uv run --quiet --frozen sarj-python-lint list-rules)
}

changed_rules() {
  local fork changed path
  fork=$(git merge-base "$base" HEAD)
  changed=$(git diff --name-only "$fork" -- 'packages/python/src/sarj_python_lint/rules/[!_]*.py')
  for path in $changed; do
    path=${path##*/}
    path=${path%.py}
    echo "${path//_/-}"
  done
}

run_linter() {
  local tree=$1 name=$2 output=$3
  local findings
  if ! (cd "$tree/packages/python" &&
    uv run --quiet --frozen sarj-python-lint check --rule "$name" --jobs "$jobs" "${files[@]}" >"$output.raw" 2>"$output.err") &&
    [[ -s "$output.err" || ! -s "$output.raw" ]]; then
    cat "$output.err" >&2
    return 1
  fi
  findings=$(grep -E '^/' "$output.raw" || true)
  sort <<<"$findings" | sed '/^$/d' >"$output"
  rm -f "$output.raw" "$output.err"
}

base_tree() {
  local key=$1 source="$cache/src/$1"
  if [[ ! -d "$source" ]]; then
    mkdir -p "$cache/src"
    local staging
    staging=$(mktemp -d "$cache/src/.staging.XXXX")
    git archive "$base" packages/python packages/contracts packages/sql | tar -x -C "$staging"
    mv "$staging" "$source"
  fi
  echo "$source"
}

git -C "$corpus" rev-parse --verify --quiet HEAD >/dev/null || {
  echo "calibrate-rule: ${corpus} is not a Git checkout" >&2
  exit 2
}
dirty=$(git -C "$corpus" status --porcelain --untracked-files=no)
[[ -z "$dirty" ]] || {
  echo "calibrate-rule: ${corpus} has uncommitted changes; results are cached by its HEAD" >&2
  exit 2
}
corpus=$(cd "$corpus" && pwd)
scope=$corpus/python
[[ -d "$scope" ]] || scope=$corpus
listing=$(git -C "$scope" ls-files --full-name '*.py')
[[ -n "$listing" ]] || {
  echo "calibrate-rule: ${scope} has no tracked Python files" >&2
  exit 2
}
mapfile -t files <<<"$listing"
files=("${files[@]/#/$corpus/}")
corpus_commit=$(git -C "$corpus" rev-parse HEAD)
trees=$(git rev-parse "$base:packages/python" "$base:packages/contracts" "$base:packages/sql")
key=$(sha1sum <<<"$trees")
key=${key:0:16}

current=$(linter_rules "$repository")
if [[ -n "$rule" ]]; then
  selected=$(awk -v rule="$rule" '$1 == rule || $2 == rule { print $2 }' <<<"$current")
else
  selected=$(changed_rules)
fi
names=()
[[ -z "$selected" ]] || mapfile -t names <<<"$selected"
if ((${#names[@]} == 0)); then
  echo "calibrate-rule: no Python rule matches ${rule:-the changes since ${base}}" >&2
  exit 2
fi

source=$(base_tree "$key")
previous=$(linter_rules "$source")
mkdir -p "$cache/results"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
for name in "${names[@]}"; do
  before="$cache/results/${corpus_commit}-${key}-${name}.txt"
  if [[ -f "$before" ]]; then
    echo "calibrate-rule: ${name}: reusing cached ${base} findings"
  elif awk -v name="$name" '$2 == name { found = 1 } END { exit !found }' <<<"$previous"; then
    run_linter "$source" "$name" "$before.tmp"
    mv "$before.tmp" "$before"
  else
    : >"$before"
  fi
  run_linter "$repository" "$name" "$work/after"
  added=$(comm -13 "$before" "$work/after")
  removed=$(comm -23 "$before" "$work/after")
  mapfile -t total <"$work/after"
  new_count=0
  resolved_count=0
  [[ -z "$added" ]] || new_count=$(wc -l <<<"$added")
  [[ -z "$removed" ]] || resolved_count=$(wc -l <<<"$removed")
  echo "calibrate-rule: ${name}: ${#total[@]} findings on ${#files[@]} files;" \
    "${new_count} new, ${resolved_count} resolved versus ${base}"
  [[ -z "$added" ]] || sed 's/^/  + /' <<<"$added"
  [[ -z "$removed" ]] || sed 's/^/  - /' <<<"$removed"
done
