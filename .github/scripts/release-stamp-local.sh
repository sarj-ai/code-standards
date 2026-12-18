#!/usr/bin/env bash
set -euo pipefail

root=$(git rev-parse --show-toplevel)
tree=$(mktemp -d)/stamp
git -C "$root" fetch --quiet origin refs/heads/main
git -C "$root" worktree add --quiet --detach "$tree" origin/main
trap 'git -C "$root" worktree remove --force "$tree"' EXIT
cd "$tree"
bash .github/scripts/ci-docs-toolchains.sh
bash .github/scripts/release-stamp.sh
GH_TOKEN=$(gh auth token)
GITHUB_REPOSITORY=$(gh repo view --json nameWithOwner --jq .nameWithOwner)
RELEASE_STAMP_SOURCE="a local run of .github/scripts/release-stamp-local.sh"
export GH_TOKEN GITHUB_REPOSITORY RELEASE_STAMP_SOURCE
bash .github/scripts/release-stamp-pr.sh
