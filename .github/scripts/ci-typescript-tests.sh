#!/usr/bin/env bash
set -euo pipefail

event=${1:-}
base=${2:-}
head=${3:-}

full() {
  echo "Complete typescript plugin suite: $1"
  exec npm test
}

[[ "$event" == pull_request ]] || full "event $event"
[[ "$base" =~ ^[0-9a-f]{40}$ && "$head" =~ ^[0-9a-f]{40}$ ]] || full "missing comparison"
comparison=$(git merge-base "$base" "$head") || full "no merge base"
changed=$(mktemp)
trap 'rm -f "$changed"' EXIT
git diff --no-renames --name-only -z "$comparison" "$head" -- ":(top)packages/typescript" >"$changed" || full "diff failed"

declare -A rule_tests=()
while IFS= read -r -d '' path; do
  relative=${path#packages/typescript/}
  case "$relative" in
    src/rules/_* | src/docs/_* | src/rules/*/* | src/docs/*/* | tests/rules/_* | tests/rules/*/*) full "shared rule path $relative" ;;
    src/index.ts | src/docs/index.ts | scripts/oxlint/stage2-rule-additions.json) ;;
    src/rules/*.ts | src/docs/*.ts)
      test_file=tests/rules/$(basename "$relative" .ts).test.ts
      [[ -f "$test_file" ]] || full "no focused test for $relative"
      rule_tests[$test_file]=1
      ;;
    tests/rules/*.test.ts)
      [[ ! -e "$relative" ]] || rule_tests[$relative]=1
      ;;
    package.json | package-lock.json)
      version_diff=$(git diff --no-renames -U0 "$comparison" "$head" -- ":(top)$path") || full "diff failed for $relative"
      if awk '/^[-+]/ && !/^(\+\+\+|---) / && !/^[-+] *"version": "[0-9.]+",?$/ { shared = 1 } END { exit !shared }' <<<"$version_diff"; then
        full "dependency change in $relative"
      fi
      ;;
    *) full "shared change $relative" ;;
  esac
done <"$changed"

plugin_independent_tests=" tests/first-failure-reporter.test.ts tests/fixture-runner-lifecycle.test.ts tests/overload-return-contracts.test.ts tests/partial-predicate-contracts.test.ts tests/sum-type-producer-contracts.test.ts tests/tautological-matcher-semantics.test.ts tests/type-predicate-contracts.test.ts tests/typed-mutation-contracts.test.ts tests/vitest-worker-configuration.test.ts "
cross_cutting=()
for test in tests/*.test.ts tests/managed-config/*.test.ts; do
  [[ "$plugin_independent_tests" == *" $test "* ]] || cross_cutting+=("$test")
done
focused=("${!rule_tests[@]}")
echo "Focused typescript plugin suite: ${#focused[@]} rule test file(s) plus ${#cross_cutting[@]} cross-cutting test file(s)"
exec npm test -- "${cross_cutting[@]}" "${focused[@]}"
