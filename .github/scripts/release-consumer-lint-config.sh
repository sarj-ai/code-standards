#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == --help ]]; then
  cat <<'HELP'
Usage: release-consumer-lint-config.sh CLI
Lint one file as a new consumer of the Standards wheel that CLI belongs to, with the
packages it pins taken from the public registry. Oxlint refuses a whole configuration
that names a rule the published plugin lacks.
HELP
  exit 0
fi

cli=$1
temporary="$(mktemp -d)"
repo="$(cd "$temporary" && pwd -P)"
printf '{ "name": "consumer", "private": true }\n' >"$repo/package.json"
"$cli" --root "$repo" setup --no-install
mkdir "$repo/src"
printf '{ "compilerOptions": { "strict": true, "noEmit": true, "module": "nodenext" }, "include": ["src"] }\n' \
  >"$repo/tsconfig.json"
printf 'export const greeting = "hello";\n' >"$repo/src/greeting.ts"
cd "$repo"
npm install --ignore-scripts --prefer-online --no-audit --no-fund
node_modules/.bin/oxlint src
