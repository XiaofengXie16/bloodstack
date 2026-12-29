#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p ../build/heavy
docker_local() { docker --context orbstack "$@"; }
test "$(docker_local context inspect orbstack --format '{{.Endpoints.docker.Host}}')" = "unix://$HOME/.orbstack/run/docker.sock"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
id=$(docker_local create --entrypoint /bin/true tonistiigi/binfmt:latest)
trap 'docker_local rm -v "$id" >/dev/null; rm -rf "$tmp"' EXIT
docker_local cp "$id:/usr/bin/qemu-x86_64" "$tmp/qemu-x86_64"
docker_local run --rm -i --entrypoint sh -v "$tmp:/tools:ro" docker:28-dind -ec '
apk add --no-cache bash make python3 py3-requests coreutils e2fsprogs iproute2 curl sudo rsync openssh-client >/dev/null
cp /tools/qemu-x86_64 /usr/bin/
cd /
find bin etc lib root sbin usr var tmp home run opt media mnt srv -xdev -print0 >/files
printf "dev\0proc\0sys\0" >>/files
cpio -0 -o -H newc </files
' >../build/heavy/base.tmp
mv ../build/heavy/base.tmp ../build/heavy/base.cpio
