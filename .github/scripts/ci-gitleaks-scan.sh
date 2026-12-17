#!/usr/bin/env bash
set -euo pipefail

"$RUNNER_TEMP/gitleaks" dir . --config .gitleaks.toml --redact --no-banner
log_opts=--all
pr_base=${GITLEAKS_PR_BASE:-}
pr_head=${GITLEAKS_PR_HEAD:-}
if [[ "$pr_base" =~ ^[0-9a-f]{40}$ && "$pr_head" =~ ^[0-9a-f]{40}$ ]] && fork=$(git merge-base "$pr_base" "$pr_head" 2>/dev/null); then
  log_opts="$fork..$pr_head"
fi
"$RUNNER_TEMP/gitleaks" git --config .gitleaks.toml --redact --no-banner --log-opts="$log_opts"
