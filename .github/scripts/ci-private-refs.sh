#!/usr/bin/env bash
set -euo pipefail

test -n "$PRIVATE_REFS_TOML"
policy_file="$RUNNER_TEMP/private-refs.toml"
pr_message_file=""
cleanup() {
  rm -f "$policy_file"
  if [[ -n "$pr_message_file" ]]; then
    rm -f "$pr_message_file"
  fi
}
trap cleanup EXIT
install -m 600 /dev/null "$policy_file"
printf '%s' "$PRIVATE_REFS_TOML" >"$policy_file"
unset PRIVATE_REFS_TOML
extra_args=()
case "${GITHUB_EVENT_NAME:-}" in
  pull_request | pull_request_target)
    test -n "${GITHUB_EVENT_PATH:-}"
    test -f "$GITHUB_EVENT_PATH"
    test -r "$GITHUB_EVENT_PATH"
    pr_message_file="$RUNNER_TEMP/pull-request-message.txt"
    install -m 600 /dev/null "$pr_message_file"
    jq --slurp --raw-output '
      if length != 1 or (.[0] | type) != "object" then
        error("invalid pull_request event payload")
      else
        .[0].pull_request
        | if type != "object" or (.title | type) != "string" or (.body != null and (.body | type) != "string") then
            error("invalid pull_request event payload")
          else
            "\(.title)\n\n\(.body // "")"
          end
      end
    ' "$GITHUB_EVENT_PATH" >"$pr_message_file"
    extra_args=(--text-file "$pr_message_file")
    ;;
esac
trusted/packages/standards/.venv/bin/code-standards --root candidate maintain check \
  --policy-root trusted \
  --private-refs-file "$policy_file" \
  --only private-refs \
  --commits "$BASE_SHA..$HEAD_SHA" \
  ${extra_args[@]+"${extra_args[@]}"}
