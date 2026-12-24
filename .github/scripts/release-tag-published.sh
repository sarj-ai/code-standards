#!/usr/bin/env bash
set -euo pipefail

jobs="$(gh api --method GET \
  "repos/$GITHUB_REPOSITORY/actions/runs/$RELEASE_RUN_ID/attempts/$RELEASE_RUN_ATTEMPT/jobs" \
  -f per_page=100)"
jq -e '.total_count == (.jobs | length)' <<<"$jobs" >/dev/null
published="$(jq -r '.jobs[] | select(.conclusion == "success" and (.name | startswith("publish-"))) | .name | ltrimstr("publish-")' <<<"$jobs")"
if [[ -z "$published" ]]; then
  echo "The failed release published nothing; no tag is due."
  exit 0
fi
mapfile -t targets <<<"$published"
uv run --project packages/standards --frozen code-standards --root . \
  maintain release create-tags "${targets[@]}" --commit "$PUBLISHED_SHA"
