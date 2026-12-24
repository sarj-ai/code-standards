#!/usr/bin/env bash
set -euo pipefail
version="$REQUESTED_VERSION"
if [[ -z "$version" && "$EVENT_NAME" == schedule ]]; then
  version="$(bash "${BASH_SOURCE[0]%/*}/rollout-upgrade-release.sh")"
fi
if [[ -z "$version" ]]; then
  echo "::error::an exact published Standards version is required"
  exit 2
fi
if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+([a-zA-Z0-9.-]+)?$ ]]; then
  echo "::error::invalid Standards bundle version: $version"
  exit 2
fi
echo "version=$version" >>"$GITHUB_OUTPUT"
