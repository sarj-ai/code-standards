#!/usr/bin/env bash
set -euo pipefail

plan="$RUNNER_TEMP/wheel-test-plan.json"
uv run --frozen python -m sarj_standards.libs.release.test_selection --root ../.. \
  --base "$WHEEL_PLAN_BASE" --head "$WHEEL_PLAN_HEAD" --event "$WHEEL_PLAN_EVENT" --report "$plan" >/dev/null
count=$(jq '.tests | length' "$plan")
reason=$(jq -r .reason "$plan")
skip=false
if [[ "$count" == 0 ]]; then skip=true; fi
rule_local=$(jq .rule_local "$plan")
{
  echo "skip=$skip"
  echo "rule-local=$rule_local"
} >>"$GITHUB_OUTPUT"
echo "Standards wheel plan: ${count} test files; ${reason}" | tee -a "$GITHUB_STEP_SUMMARY"
