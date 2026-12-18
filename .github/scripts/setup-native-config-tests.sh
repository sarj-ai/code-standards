#!/usr/bin/env bash
set -euo pipefail

directory="$1"
mkdir -p "$directory"
cd "$directory"
directory="$PWD"
staging="$(mktemp -d "$directory/.native-packages.XXXXXXXX")"
trap 'rm -rf -- "$staging"' EXIT
pins=(
  c125a2ad6bfd25b6fdf92e3534a3facbf35180e05a054dcb84f68b63fc38227e:nginx_1.24.0-2ubuntu7.21_amd64.deb
  98434761695c81dfeaa12a14e91aa0c6f163d5852f7bdf85f35a954e8b6cf8a9:kamailio_5.7.4-1build7_amd64.deb
  299dda2866a1efa3a085ac19938528eb918a66c74ccc8025ffc59a753f78d8d3:prometheus_2.45.3+ds-2ubuntu0.3_amd64.deb
)
for pin in "${pins[@]}"; do
  checksum="${pin%%:*}"
  archive="${pin#*:}"
  if [[ ! "$checksum" =~ ^[[:xdigit:]]{64}$ || ! "$archive" =~ ^[[:alnum:]][[:alnum:].+~_-]*\.deb$ ]]; then
    printf '%s\n' 'Unexpected native package pin' >&2
    exit 1
  fi
  if [[ -f "$archive" && ! -L "$archive" ]] && sha256sum --check --status <<<"$checksum  $archive"; then
    continue
  fi
  curl --fail --silent --show-error --location --retry 3 --retry-all-errors --connect-timeout 15 --max-time 300 \
    --output "$staging/$archive" "https://launchpad.net/ubuntu/+archive/primary/+files/$archive"
  sha256sum --check --quiet --strict <<<"$checksum  $staging/$archive"
  mv -fT -- "$staging/$archive" "$archive"
done
for pin in "${pins[@]}"; do
  dpkg-deb --extract "${pin#*:}" root
done
printf '%s\n' "$directory/root/usr/sbin" "$directory/root/usr/bin" >>"$GITHUB_PATH"
