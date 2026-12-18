#!/usr/bin/env bash
set -euo pipefail

site=true
if [[ "$DOCS_SITE_EVENT" == pull_request ]]; then
  fork=$(git merge-base "$DOCS_SITE_BASE" "$DOCS_SITE_HEAD")
  changed=$(git diff --no-renames --name-only "$fork" "$DOCS_SITE_HEAD" --)
  site_sources=$(grep -vE '^(packages/|apps/docs/src/generated/|diagnostic-baseline\.json$|\.sarj-standards\.toml$|pyproject\.toml$|uv\.lock$)' <<<"$changed" || true)
  if [[ -n "$changed" && -z "$site_sources" ]]; then site=false; fi
fi
echo "build=$site" >>"$GITHUB_OUTPUT"
echo "Documentation site build: $site"
