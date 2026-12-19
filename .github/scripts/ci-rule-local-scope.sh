#!/usr/bin/env bash
set -euo pipefail

rule_local=false
if [[ "${RULE_LOCAL_EVENT:-}" == pull_request && "${RULE_LOCAL_BASE:-}" =~ ^[0-9a-f]{40}$ && "${RULE_LOCAL_HEAD:-}" =~ ^[0-9a-f]{40}$ ]]; then
  fork=$(git merge-base "$RULE_LOCAL_BASE" "$RULE_LOCAL_HEAD")
  changed=$(git diff --no-renames --name-only "$fork" "$RULE_LOCAL_HEAD" --)
  if [[ -n "$changed" ]] && ! grep -qvE '^(packages/(python|sql|iac|typescript)/(src|tests)/.+\.(py|ts|json|md)|apps/docs/src/generated/[^/]+\.json|packages/standards/src/sarj_standards/(schemas|configs)/rule-[^/]+\.json|diagnostic-baseline\.json)$' <<<"$changed"; then
    rule_local=true
  fi
fi
echo "rule-local=$rule_local" >>"$GITHUB_OUTPUT"
echo "Rule-local smoke skip: $rule_local"
