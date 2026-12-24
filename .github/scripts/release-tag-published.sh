#!/usr/bin/env bash
set -euo pipefail

jobs="$(gh api --method GET \
  "repos/$GITHUB_REPOSITORY/actions/runs/$RELEASE_RUN_ID/attempts/$RELEASE_RUN_ATTEMPT/jobs" \
  -f per_page=100)"
jq -e '.total_count == (.jobs | length)' <<<"$jobs" >/dev/null
published="$(jq -r '.jobs[] | select(.conclusion == "success" and (.name | startswith("publish-"))) | .name | ltrimstr("publish-")' <<<"$jobs")"
failed=0
for target in $published; do
  uv run --project packages/standards --frozen code-standards --root . \
    maintain release create-tags "$target" --commit "$PUBLISHED_SHA" --attempts 40 --delay-seconds 15 || failed=1
done
exit "$failed"
