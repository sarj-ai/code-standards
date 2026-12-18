#!/usr/bin/env bash
set -euo pipefail

site=true
artifacts=true
if [[ "$DOCS_SITE_EVENT" == pull_request ]]; then
  fork=$(git merge-base "$DOCS_SITE_BASE" "$DOCS_SITE_HEAD")
  changed=$(git diff --no-renames --name-only "$fork" "$DOCS_SITE_HEAD" --)
  site_sources=$(grep -vE '^(packages/|apps/docs/src/generated/|diagnostic-baseline\.json$|\.sarj-standards\.toml$|pyproject\.toml$|uv\.lock$|README\.md$|AGENTS\.md$|LICENSE$)' <<<"$changed" || true)
  artifact_sources=$(grep -vE '^(README\.md|AGENTS\.md|LICENSE)$' <<<"$changed" || true)
  if [[ -n "$changed" && -z "$site_sources" ]]; then site=false; fi
  if [[ -n "$changed" && -z "$artifact_sources" ]]; then artifacts=false; fi
fi
{
  echo "build=$site"
  echo "artifacts=$artifacts"
} >>"$GITHUB_OUTPUT"
echo "Documentation site build: $site; source artifacts: $artifacts"
