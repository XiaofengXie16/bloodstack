#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p ../build/heavy
test "$(docker context inspect orbstack --format '{{.Endpoints.docker.Host}}')" = "unix://$HOME/.orbstack/run/docker.sock"
tmp=$(mktemp ../build/heavy/builder.XXXXXX)
trap 'rm -f "$tmp"' EXIT
docker --context orbstack run --rm --entrypoint sh moby/buildkit@sha256:806a47f64ca083ba5729962932a9a5221cce2caf09948e20e671161835091f0c -ec '
apk add --no-cache e2fsprogs >/dev/null
cd /
find bin etc lib root sbin usr var tmp home run opt media mnt srv -xdev ! -name "buildkit-qemu-*" -print0 >/files
printf "dev\0proc\0sys\0" >>/files
cpio -0 -o -H newc </files
' >"$tmp"
mv "$tmp" ../build/heavy/builder.cpio
