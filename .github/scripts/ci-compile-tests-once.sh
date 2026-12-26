#!/usr/bin/env bash
set -euo pipefail

collect_only=("$@" --collect-only -q)
find tests -name 'test_*.py' -print0 | xargs -0 -n 80 -P 4 "${collect_only[@]}" >/dev/null 2>&1 ||
  echo "Some test modules did not compile; the test step reports them."
