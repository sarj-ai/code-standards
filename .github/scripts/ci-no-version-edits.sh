#!/usr/bin/env bash
set -euo pipefail

files=$(git diff --name-only -G '^(version = |  "version": |bundle = |    "bundleVersion": )' "${VERSION_GUARD_BASE:?}...HEAD" -- \
  pyproject.toml 'packages/*/pyproject.toml' 'packages/*/package.json' .sarj-standards.toml diagnostic-baseline.json)
if [[ -n "$files" ]]; then
  echo "error: this pull request edits release versions in:" >&2
  echo "$files" >&2
  echo "Revert those version edits (and the lockfile versions that follow them) to main's values." >&2
  echo "Feature pull requests never bump versions; the release stamp on main assigns them (see AGENTS.md)." >&2
  exit 1
fi
echo "No release version edits; the release stamp on main assigns versions."
