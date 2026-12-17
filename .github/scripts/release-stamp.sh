#!/usr/bin/env bash
set -euo pipefail

standards=(uv run --project packages/standards --frozen)
make --no-print-directory typescript-build
"${standards[@]}" python .github/scripts/release_stamp.py versions --root .
stamped=$(git status --porcelain --untracked-files=no)
if [[ -z "$stamped" ]]; then
  exit 0
fi
"${standards[@]}" code-standards --root . maintain catalog sync
"${standards[@]}" python -m sarj_standards.libs.repository.third_party_catalog_artifact --root . --sync --typescript-built
"${standards[@]}" code-standards --root . maintain cli-reference sync
"${standards[@]}" python .github/scripts/release_stamp.py provenance --root .
npm --prefix apps/docs run code-examples:sync
make --no-print-directory check-versions-synced
