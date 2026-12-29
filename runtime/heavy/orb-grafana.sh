#!/bin/sh
set -eu
cd "$(dirname "$0")"
base=$PWD
export DOCKER_CONTEXT=orbstack BUILDKIT_PROGRESS=plain
test "$(docker context inspect orbstack --format '{{.Endpoints.docker.Host}}')" = "unix://$HOME/.orbstack/run/docker.sock"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp -R "$HOME/Library/Caches/bloodstack/sources/grafana" "$tmp/grafana"
cd "$tmp/grafana"
sh "$base/grafana.sh" "$@"
