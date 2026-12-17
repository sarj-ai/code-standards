#!/usr/bin/env bash
set -euo pipefail

event=${1:-}
base=${2:-}
head=${3:-}

full() {
  echo "Complete python package suite: $1"
  exec uv run --with pytest-xdist==3.8.0 pytest -q -n auto --dist worksteal
}

[[ "$event" == pull_request ]] || full "event $event"
[[ "$base" =~ ^[0-9a-f]{40}$ && "$head" =~ ^[0-9a-f]{40}$ ]] || full "missing comparison"
comparison=$(git merge-base "$base" "$head") || full "no merge base"
changed=$(mktemp)
trap 'rm -f "$changed"' EXIT
git diff --no-renames --name-only -z "$comparison" "$head" -- ":(top)packages/python" >"$changed" || full "diff failed"

declare -A rule_tests=() rule_codes=()
while IFS= read -r -d '' path; do
  relative=${path#packages/python/}
  case "$relative" in
    src/sarj_python_lint/rules/_*.py) full "shared rule helper $relative" ;;
    src/sarj_python_lint/rules/*/*) full "nested rule path $relative" ;;
    src/sarj_python_lint/rules/*.py)
      test_file=tests/rules/test_${relative##*/}
      [[ -f "$test_file" ]] || full "no focused test for $relative"
      rule_tests[$test_file]=1
      declared=$(sed -nE 's/^\s+code = "(SARJ[0-9]+)"$/\1/p' "$relative")
      for code in $declared; do
        rule_codes[$code]=1
      done
      ;;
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
matrix="not test_every_safe_fixer_preserves_unrelated_quoted_shadow_source"
for code in "${!rule_codes[@]}"; do
  matrix+=" or $code"
done
exec uv run --with pytest-xdist==3.8.0 pytest -q -n auto --dist worksteal -k "$matrix" "${cross_cutting[@]}" "${focused[@]}"
