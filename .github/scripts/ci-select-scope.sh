#!/usr/bin/env bash
set -e

routing_event="$EVENT_NAME"
comparison_base="$BASE_SHA"
certified_ancestors=${CERTIFIED_ANCESTOR_LIMIT:-50}

if [[ "$EVENT_NAME" == push || "$EVENT_NAME" == pull_request ]]; then
  comparison_base=""
  if bash .github/scripts/ci-base-certified.sh "$GITHUB_REPOSITORY" "$BASE_SHA"; then
    comparison_base="$BASE_SHA"
  elif [[ "$BASE_SHA" =~ ^[0-9a-f]{40}$ ]]; then
    listing=$(gh api --method GET "repos/$GITHUB_REPOSITORY/actions/workflows/ci.yml/runs" \
      -f branch=main -f event=push -f per_page=100) || listing='{"workflow_runs":[]}'
    certified=$(jq -r --arg repo "$GITHUB_REPOSITORY" '
      [.workflow_runs[] | select(.event == "push" and .head_branch == "main" and
        .head_repository.full_name == $repo and .path == ".github/workflows/ci.yml")]
      | group_by(.head_sha) | map(max_by(.id)) | .[] | select(.conclusion == "success") | .head_sha' <<<"$listing" || true)
    ancestors=$(git rev-list --first-parent --max-count="$certified_ancestors" "$BASE_SHA" 2>/dev/null || true)
    for candidate in $ancestors; do
      if grep -qx "$candidate" <<<"$certified"; then
        comparison_base=$candidate
        echo "Comparing from ${comparison_base}, the nearest certified main ancestor of ${BASE_SHA}; every change since it is validated."
        break
      fi
    done
  fi
  if [[ -z "$comparison_base" ]]; then
    routing_event=uncertified-base
    comparison_base="$BASE_SHA"
    echo "Full validation: no comparison base within ${certified_ancestors} first-parent commits has a successful exact-main CI certificate."
  fi
fi
bash .github/scripts/ci-scope.sh "$routing_event" "$comparison_base" "$HEAD_SHA" "$GITHUB_OUTPUT"
echo "test-event=$routing_event" >>"$GITHUB_OUTPUT"
echo "comparison-base=$comparison_base" >>"$GITHUB_OUTPUT"
