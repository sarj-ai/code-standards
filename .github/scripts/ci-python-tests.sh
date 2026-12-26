#!/usr/bin/env bash
set -euo pipefail

event=${1:-}
base=${2:-}
head=${3:-}

typecheck=(uv run basedpyright)
matrix="not test_every_safe_fixer_preserves_unrelated_quoted_shadow_source"

run_tests_beside_typecheck() {
  local log status=0 typing
  log=$(mktemp)
  "${typecheck[@]}" >"$log" 2>&1 &
  typing=$!
  uv run --with pytest-xdist==3.9.0 pytest -q -n auto --dist worksteal "$@" || status=$?
  wait "$typing" || status=1
  cat "$log"
  rm -f "$log"
  exit "$status"
}

compile_tests_once() {
  bash ../../.github/scripts/ci-compile-tests-once.sh uv run pytest
}

full() {
  echo "Python package suite without the separator matrix and perf budget, which main runs: $1"
  compile_tests_once
  typecheck=(uv run basedpyright)
  run_tests_beside_typecheck -k "$matrix" --ignore=tests/test_perf.py
}

if [[ "$event" != pull_request ]]; then
  echo "Complete python package suite: event $event"
  compile_tests_once
  run_tests_beside_typecheck
fi
[[ "$base" =~ ^[0-9a-f]{40}$ && "$head" =~ ^[0-9a-f]{40}$ ]] || full "missing comparison"
comparison=$(git merge-base "$base" "$head") || full "no merge base"
changed=$(mktemp)
trap 'rm -f "$changed"' EXIT
git diff --no-renames --name-only -z "$comparison" "$head" -- ":(top)packages/python" >"$changed" || full "diff failed"

declare -A rule_tests=() rule_codes=() selected=()

select_tests_of_rules_importing() {
  local queue=("$1") path module importer test_file
  while ((${#queue[@]})); do
    path=${queue[-1]}
    unset 'queue[-1]'
    [[ -z "${selected[$path]:-}" ]] || continue
    selected[$path]=1
    case "$path" in
      src/sarj_python_lint/rules/_*.py) ;;
      src/sarj_python_lint/rules/*.py)
        test_file=tests/rules/test_${path##*/}
        [[ -f "$test_file" ]] || full "no focused test for $path"
        rule_tests[$test_file]=1
        while IFS= read -r code; do
          rule_codes[$code]=1
        done < <(sed -nE 's/^\s+code(: str)? = "(SARJ[0-9]+)"$/\2/p' "$path" || true)
        ;;
      "$1") ;;
      *) full "engine imports $1 through $path" ;;
    esac
    [[ -f "$path" ]] || continue
    module=${path#src/}
    module=${module%.py}
    while IFS= read -r importer; do
      case "$importer" in
        src/sarj_python_lint/rules/__init__.py | src/sarj_python_lint/rules/_registry.py | src/sarj_python_lint/rules/_runtime_registry.py) ;;
        tests/*) rule_tests[$importer]=1 ;;
        *) queue+=("$importer") ;;
      esac
    done < <(grep -rlE --include='*.py' "^[[:space:]]*from ${module//\//\\.} import " src tests/rules || true)
  done
}

while IFS= read -r -d '' path; do
  relative=${path#packages/python/}
  case "$relative" in
    src/sarj_python_lint/_rule_descriptors.py) ;;
    src/sarj_python_lint/__init__.py | src/sarj_python_lint/rules/__init__.py | src/sarj_python_lint/rules/_registry.py | src/sarj_python_lint/rules/_runtime_registry.py)
      full "registry change $relative"
      ;;
    src/sarj_python_lint/rules/*/*) full "nested rule path $relative" ;;
    src/sarj_python_lint/*.py) select_tests_of_rules_importing "$relative" ;;
    tests/rules/test_*.py)
      [[ ! -e "$relative" ]] || rule_tests[$relative]=1
      ;;
    pyproject.toml | uv.lock)
      version_diff=$(git diff --no-renames -U0 "$comparison" "$head" -- ":(top)$path") || full "diff failed for $relative"
      if awk '/^[-+]/ && !/^(\+\+\+|---) / && !/^[-+]version = "[0-9.]+"$/ { shared = 1 } END { exit !shared }' <<<"$version_diff"; then
        full "dependency change in $relative"
      fi
      ;;
    *) full "shared change $relative" ;;
  esac
done <"$changed"

focused=("${!rule_tests[@]}")
echo "Focused python package suite: ${#focused[@]} rule test file(s) plus cross-cutting tests"
shopt -s nullglob
cross_cutting=()
for test in tests/test_*.py; do
  [[ "$test" == tests/test_perf.py ]] || cross_cutting+=("$test")
done
for code in "${!rule_codes[@]}"; do
  matrix+=" or $code"
done
while IFS= read -r -d '' path; do
  selected[${path#packages/python/}]=1
done <"$changed"
typed=()
for path in "${!selected[@]}" "${focused[@]}"; do
  [[ "$path" != *.py || ! -f "$path" ]] || typed+=("$path")
done
if git diff --quiet "$comparison" "$head" -- ":(top)" ":(top,exclude)packages/python" ":(top,exclude).github"; then
  typecheck=(uv run basedpyright "${typed[@]}")
  ((${#typed[@]})) || typecheck=(echo "No python file to type-check")
fi
run_tests_beside_typecheck -k "$matrix" "${cross_cutting[@]}" "${focused[@]}"
