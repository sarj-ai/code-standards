#!/usr/bin/env bash
set -euo pipefail

env -u GITHUB_TOKEN bash ../../.github/scripts/ci-compile-tests-once.sh uv run --no-project python -m pytest &
compile=$!
env -u GITHUB_TOKEN npm --prefix ../../apps/docs ci --ignore-scripts --no-audit --no-fund &
docs=$!
"$@"
wait "$docs"
wait "$compile"
