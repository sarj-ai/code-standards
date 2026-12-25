#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == --help ]]; then
  cat <<'HELP'
Usage: ci-consumer-package-age.sh BASE
Fail when this change makes consumers install a package younger than the strictest consumer
allows. An upgrade exempts the managed packages of typescript.peers.json from a repository's
age limit, but not what they and the plugin depend on: one younger dependency stops every
upgrade of that repository until it is old enough. Requirements that BASE has too are not
checked again. npm decides which versions satisfy a range, including their own dependencies.
HELP
  exit 0
fi

base=$1
strictest_consumer_days=14
peers=packages/standards/src/sarj_standards/configs/typescript.peers.json
plugin=packages/typescript/package.json
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

managed_packages() {
  jq --raw-output '.peers | del(.["@sarj/eslint-plugin"]) | to_entries[]
    | if .value | startswith("npm:") then .value[4:] else "\(.key)@\(.value)" end' | LC_ALL=C sort
}

requirements() {
  jq --raw-output '.dependencies // {} | to_entries[] | "\(.key)@\(.value)"'
}

published_requirements() {
  local package
  while read -r package; do
    npm view "$package" name version dependencies --json >"$work/manifest.json"
    jq --exit-status 'type == "object" and has("name")' "$work/manifest.json" >/dev/null
    requirements <"$work/manifest.json"
  done
}

git show "$base:$peers" >"$work/base-peers.json"
git show "$base:$plugin" >"$work/base-plugin.json"
managed_packages <"$work/base-peers.json" >"$work/base-managed"
managed_packages <"$peers" >"$work/managed"
LC_ALL=C comm -23 "$work/base-managed" "$work/managed" >"$work/replaced"
LC_ALL=C comm -13 "$work/base-managed" "$work/managed" >"$work/introduced"
requirements <"$work/base-plugin.json" >"$work/before"
published_requirements <"$work/replaced" >>"$work/before"
requirements <"$plugin" >"$work/after"
published_requirements <"$work/introduced" >>"$work/after"
LC_ALL=C sort --unique --output="$work/before" "$work/before"
LC_ALL=C sort --unique --output="$work/after" "$work/after"
LC_ALL=C comm -13 "$work/before" "$work/after" >"$work/added"

cutoff=$(jq --null-input --raw-output --argjson days "$strictest_consumer_days" 'now - $days * 86400 | todate')
status=0
while read -r requirement; do
  rm -rf "$work/consumer"
  mkdir "$work/consumer"
  echo '{"private": true}' >"$work/consumer/package.json"
  if npm install --prefix "$work/consumer" --package-lock-only --ignore-scripts --no-audit --no-fund \
    --legacy-peer-deps --before="$cutoff" "$requirement" >"$work/npm.log" 2>&1 </dev/null; then
    echo "$requirement: consumers can install it"
  elif grep --quiet ETARGET "$work/npm.log"; then
    missing=$(sed -n 's/.*No matching version found for \(.*\) with a date before.*/\1/p' "$work/npm.log" | head -n 1)
    echo "::error::Consumers would need $requirement, but no version of ${missing:-one of its dependencies} is $strictest_consumer_days days old. Repositories with that age limit could not upgrade. Use an older version, or merge this once it is old enough."
    status=1
  else
    cat "$work/npm.log" >&2
    exit 1
  fi
done <"$work/added"
exit "$status"
