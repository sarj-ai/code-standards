#!/usr/bin/env bash
set -euo pipefail

title='Nightly complete CI audit is failing'
issue=$(gh issue list --repo "$GITHUB_REPOSITORY" --state open --search "\"$title\" in:title" --json number --jq '.[0].number // empty')
if [[ "$RESULT" == success ]]; then
  if [[ -n "$issue" ]]; then
    gh issue close "$issue" --repo "$GITHUB_REPOSITORY" --comment "The nightly complete audit passed: $RUN_URL"
  fi
  exit 0
fi
body="The nightly complete audit ended with \`$RESULT\` on \`$GITHUB_SHA\`: $RUN_URL

Pull requests and pushes run change-scoped checks, so this run is the first to
see failures in untouched packages and lanes. Fix forward on main."
if [[ -n "$issue" ]]; then
  gh issue comment "$issue" --repo "$GITHUB_REPOSITORY" --body "$body"
else
  gh issue create --repo "$GITHUB_REPOSITORY" --title "$title" --body "$body"
fi
