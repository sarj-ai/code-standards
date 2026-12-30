#!/usr/bin/env bash
set -euo pipefail

folder="$HOME/.local/share/mise/installs/aqua-stackrox-kube-linter/0.8.3"
if [[ -e "$folder" ]] && ! echo "618d299a3e2839c8ca9d86fce0db617be0fba41f0fecbbbfb7fbf1c04299fae1  $folder/kube-linter" | sha256sum --check --strict; then
  echo '::warning::The cached kube-linter does not match its pinned digest; mise installs it again.'
  rm -rf "$folder"
fi
