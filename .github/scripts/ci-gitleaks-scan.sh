#!/usr/bin/env bash
set -euo pipefail

"$RUNNER_TEMP/gitleaks" dir . --config .gitleaks.toml --redact --no-banner
log_opts=--all
if [[ "${EVENT_NAME:-}" == pull_request && "${BASE_SHA:-}" =~ ^[0-9a-f]{40}$ && "${HEAD_SHA:-}" =~ ^[0-9a-f]{40}$ ]]; then
  log_opts="$(git merge-base "$BASE_SHA" "$HEAD_SHA")..$HEAD_SHA"
fi
"$RUNNER_TEMP/gitleaks" git --config .gitleaks.toml --redact --no-banner --log-opts="$log_opts"
