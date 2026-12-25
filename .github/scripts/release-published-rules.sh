#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == --help ]]; then
  cat <<'HELP'
Usage: release-published-rules.sh PYTHON
Fail when the Standards wheel installed for PYTHON names a rule that the linter packages
installed beside it lack. A stamp that predates a merged rule pins such packages.
HELP
  exit 0
fi

python=$1
site="$("$python" -I -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
rules="$(jq --raw-output --exit-status '
  [.rules[] | select(.family | IN("iac", "python", "sql"))]
  | if (map(.family) | unique) == ["iac", "python", "sql"] then .[]
    else error("the rule inventory names no rules for some linter packages") end
  | [(.source | sub("^.*/src/"; "")), "\(.id) (\(.code))"]
  | @tsv' "$site/sarj_standards/configs/rule-inventory.v1.json")"
status=0
while IFS=$'\t' read -r module rule; do
  if [[ ! -f "$site/$module" ]]; then
    echo "::error::published ${module%%/*} has no $rule; stamp it together with Standards"
    status=1
  fi
done <<<"$rules"
exit "$status"
