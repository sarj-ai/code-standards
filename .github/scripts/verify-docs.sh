#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../../apps/docs"

run_check() {
  label="$1"
  shift
  started=$SECONDS
  "$@" && result=0 || result=$?
  printf 'Docs %s: %ss (exit %s)\n' "$label" "$((SECONDS - started))" "$result"
  return "$result"
}

# The source artifacts have already passed docs-artifacts-check. Validate the
# shared projections once; standalone npm commands retain their pre/post hooks.
run_check Examples npm run code-examples:check
run_check Catalog npm run third-party-catalog:check
run_check Routing npm run test:routing
if [[ "${DOCS_SITE_BUILD:-true}" == false ]]; then
  echo 'Docs site: skipped; no site source changed, so main pushes type-check and build it'
  exit 0
fi
# Both checks read the prepared source. Oxlint ignores Astro's generated
# .astro directory; neither check depends on the other's output.
run_check Lint npm --ignore-scripts run lint &
lint_pid=$!
run_check Types npm --ignore-scripts run check &
types_pid=$!
result=0
wait "$lint_pid" || result=1
wait "$types_pid" || result=1
if [[ "$result" != 0 ]]; then exit "$result"; fi
run_check Build npm --ignore-scripts run build
run_check Distribution node scripts/verify-third-party-catalog.ts --dist
