#!/usr/bin/env bash
set -euo pipefail

docs_entrypoints() {
  awk '/^  docs-build:$/ { docs = 1; next } /^  [a-z-]+:$/ { docs = 0 } docs' .github/workflows/ci.yml
  awk '/^docs-[a-z-]*:/ { docs = 1 } /^[a-z][a-z-]*:/ && !/^docs-/ { docs = 0 } docs' Makefile
  cat apps/docs/package.json
}

site=true
artifacts=true
if [[ "$DOCS_SITE_EVENT" == pull_request ]]; then
  fork=$(git merge-base "$DOCS_SITE_BASE" "$DOCS_SITE_HEAD")
  changed=$(git diff --no-renames --name-only "$fork" "$DOCS_SITE_HEAD" --)
  site_sources=$(grep -vE '^(packages/|apps/docs/src/generated/|\.github/|diagnostic-baseline\.json$|\.sarj-standards\.toml$|pyproject\.toml$|uv\.lock$|README\.md$|AGENTS\.md$|LICENSE$)' <<<"$changed" || true)
  entrypoints=$(docs_entrypoints)
  while IFS= read -r path; do
    if [[ "$path" == .github/workflows/ci.yml ]] || grep -qF -- "${path##*/}" <<<"$entrypoints"; then
      site_sources+=$'\n'"$path"
    fi
  done < <(grep -E '^\.github/' <<<"$changed" || true)
  site_sources=$(sed '/^$/d' <<<"$site_sources")
  artifact_sources=$(grep -vE '^(README\.md|AGENTS\.md|LICENSE)$' <<<"$changed" || true)
  if [[ -n "$changed" && -z "$site_sources" ]]; then site=false; fi
  if [[ -n "$changed" && -z "$artifact_sources" ]]; then artifacts=false; fi
fi
{
  echo "build=$site"
  echo "artifacts=$artifacts"
} >>"$GITHUB_OUTPUT"
echo "Documentation site build: $site; source artifacts: $artifacts"
