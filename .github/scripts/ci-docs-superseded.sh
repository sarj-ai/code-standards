#!/usr/bin/env bash
set -euo pipefail

live=$(curl --fail --silent --show-error --location --max-time 10 "$DOCS_BASE_URL/health.json?commit=$GITHUB_SHA" | jq -r '.commit') || live=''
relation=unknown
if [[ "$live" =~ ^[0-9a-f]{40}$ ]]; then
  relation=$(gh api "repos/$GITHUB_REPOSITORY/compare/$GITHUB_SHA...$live" --jq .status) || relation=unknown
fi
superseded=false
if [[ "$relation" == ahead ]]; then
  superseded=true
  echo "::notice::Not deployed: the site already shows the newer commit $live, which contains $GITHUB_SHA."
fi
echo "superseded=$superseded" >>"$GITHUB_OUTPUT"
