#!/usr/bin/env bash
set -euo pipefail

rule=${1:?usage: make test-rule RULE=<SARJ code or rule-name> [CONTRACTS=1] [TEST_JOBS=4]}
jobs=${2:-4}
contracts=${3:-}
module=${rule//-/_}
sources=()
for candidate in packages/{python,sql,iac}/src/*/rules/[!_]*.py packages/typescript/src/rules/[!_]*.ts; do
  name=$(basename "${candidate%.*}")
  if [[ "$name" == "$module" || "$name" == "$rule" ]] || grep -qE "^\s+code(: str)? = \"${rule}\"$" "$candidate"; then
    sources+=("$candidate")
  fi
done
if ((${#sources[@]} == 0)); then
  echo "test-rule: no rule module defines or is named ${rule}" >&2
  exit 2
fi

status=0
for source in "${sources[@]}"; do
  package=${source#packages/}
  package=${package%%/*}
  name=$(basename "${source%.*}")
  echo "test-rule: ${source}"
  if [[ "$package" != typescript ]]; then
    (
      cd "packages/${package}"
      targets=("tests/rules/test_${name}.py")
      selection=()
      runner=(pytest -q)
      if [[ "$package" == python && -n "$contracts" ]]; then
        declared=$(sed -nE 's/^\s+code(: str)? = "(SARJ[0-9]+)"$/\2/p' "../../${source}")
        codes=()
        [[ -z "$declared" ]] || mapfile -t codes <<<"$declared"
        for test in tests/test_*.py; do
          [[ "$test" == tests/test_perf.py ]] || targets+=("$test")
        done
        selection=(-k "not test_every_safe_fixer_preserves_unrelated_quoted_shadow_source${codes[*]/#/ or }")
        [[ "$jobs" == 1 ]] || runner=(--with pytest-xdist==3.8.0 pytest -q -n "$jobs" --dist worksteal)
      fi
      uv run --locked "${runner[@]}" "${selection[@]}" "${targets[@]}"
    ) || status=$?
    continue
  fi
  if [[ ! -d packages/typescript/node_modules ]]; then
    npm --prefix packages/typescript ci --ignore-scripts --no-audit --no-fund
  fi
  (cd packages/typescript && node_modules/.bin/vitest run "tests/rules/${name}.test.ts") || status=$?
done
exit "$status"
