#!/usr/bin/env bash
set -euo pipefail

workflow="repos/$GITHUB_REPOSITORY/actions/workflows/release.yml/runs"
runs="$(gh api --method GET "$workflow" -f "branch=$GITHUB_REF_NAME" -f status=completed -f per_page=20 \
  --jq '[.workflow_runs[] | select(.conclusion == "success" or .conclusion == "failure")][:4][] | "\(.id) \(.head_sha)"')" || {
    echo "::warning::GitHub did not list the last releases; relying on the package indexes alone"
    runs=""
  }
published_before_the_index_lists_it=()
while read -r run commit; do
  [[ -n "$run" ]] || continue
  targets="$(gh api --method GET "repos/$GITHUB_REPOSITORY/actions/runs/$run/jobs" -f per_page=100 \
    --jq '.jobs[] | select(.conclusion == "success" and (.name | startswith("publish-"))) | .name | ltrimstr("publish-")')" || {
      echo "::warning::GitHub did not list the jobs of release run $run; relying on the package indexes for it"
      targets=""
    }
  for target in $targets; do
    published_before_the_index_lists_it+=(--published "$target=$commit")
  done
done <<<"$runs"
bash .github/scripts/release-python.sh -m sarj_standards.libs.release.release_detect \
  --root . --before "$BEFORE" --after "$AFTER" --github-output "$GITHUB_OUTPUT" \
  "${published_before_the_index_lists_it[@]}"
