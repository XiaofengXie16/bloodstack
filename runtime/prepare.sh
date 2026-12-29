#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p build
tmp=$(mktemp build/root.XXXXXX)
trap 'rm -f "$tmp"' EXIT
docker --context orbstack run --rm --network none -i alpine:3.22 sh -ec '
  cat >/init
  echo "$1" | base64 -d >/serve
  chmod 755 /init
  cd /
  find bin etc lib root sbin usr var tmp home run opt media mnt srv init serve -xdev > /files
  printf "%s\n" dev proc sys >>/files
  cpio -o -H newc </files
' sh "$(base64 <serve)" <init >"$tmp"
mv "$tmp" build/root.cpio
