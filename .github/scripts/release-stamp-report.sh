#!/usr/bin/env bash
set -euo pipefail

title='Release stamp is waiting for a manual run'
issue=$(gh issue list --repo "$GITHUB_REPOSITORY" --state open --search "\"$title\" in:title" --json number --jq '.[0].number // empty')
pending=$(git diff --name-only)
if [[ -z "$pending" ]]; then
  if [[ -n "$issue" ]]; then
    gh issue close "$issue" --repo "$GITHUB_REPOSITORY" --comment "Every release target is stamped: $RUN_URL"
  fi
  exit 0
fi
stamped=$(git diff --unified=0 -- 'packages/*/pyproject.toml' 'packages/*/package.json' | sed -n 's/^+version = "\(.*\)"$/\1/p; s/^+  "version": "\(.*\)",$/\1/p' | paste -sd, -)
body="Changes merged since the last release tags need new versions (${stamped:-see run}), but the release-stamp workflow could not mint its GitHub App token for this repository: $RUN_URL

Until the App is installed here, stamp from a current main checkout:

\`\`\`
git switch -c release/stamp origin/main
bash .github/scripts/release-stamp.sh
git commit -am 'chore(release): stamp versions'
\`\`\`

Push \`release/stamp\`, open a pull request and merge it once its complete CI passes. Release publishes the stamped versions."
if [[ -n "$issue" ]]; then
  gh issue edit "$issue" --repo "$GITHUB_REPOSITORY" --body "$body"
else
  gh issue create --repo "$GITHUB_REPOSITORY" --title "$title" --body "$body"
fi
