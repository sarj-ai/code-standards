#!/usr/bin/env bash
set -euo pipefail
releases_per_upgrade=10
releases_with_unknown_oxlint_rules='["9.874.0"]'

if [[ "${1:-}" == --help ]]; then
  cat <<'HELP'
Usage: rollout-upgrade-release.sh [[--before] VERSION]
Print the release consumers upgrade to: the newest good release of a finished group.
A group is finished once a release after it exists. A good release is published, not
yanked and not listed as broken. Publication already requires green checks on main.
VERSION counts as published even while the PyPI listing lags behind its upload.
--before leaves VERSION out, to tell whether publishing it finished a group.
HELP
  exit 0
fi

published_release="${1:-}"
omitted_release=''
if [[ "$published_release" == --before ]]; then
  published_release=''
  omitted_release="${2:?--before needs a version}"
fi

curl --fail --silent --show-error --location --retry 3 --max-time 30 https://pypi.org/pypi/code-standards/json |
  jq --raw-output --exit-status \
    --argjson size "$releases_per_upgrade" --argjson broken "$releases_with_unknown_oxlint_rules" \
    --arg published "$published_release" --arg omitted "$omitted_release" '
    def parts: split(".") | map(tonumber);
    def group: parts | [.[0], (.[1] / $size | floor)];
    .releases as $files
    | [$files | keys[], $published | select(test("^[0-9]+\\.[0-9]+\\.[0-9]+$")) | select(. != $omitted)] as $releases
    | ($releases | map(group) | max) as $unfinished
    | [$releases[]
       | select(group < $unfinished)
       | select(($files[.] // []) | any(.yanked | not))
       | select(IN($broken[]) | not)]
    | max_by(parts)'
