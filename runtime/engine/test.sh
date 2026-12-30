#!/bin/sh
# Live checks for a running engine. Creates and removes only bs-test-* objects.
set -eu
export DOCKER_HOST="unix://${BS_HOME:-$HOME/.bloodstack}/docker.sock"
unset DOCKER_CONTEXT
dir=$(cd "$(dirname "$0")" && pwd)
image=${TEST_IMAGE:-alpine:3.22}
tmp=$(mktemp -d "$HOME/.bs-test.XXXXXX")
cleanup() {
    docker ps -aq --filter name=bs-test- | xargs docker rm -f >/dev/null 2>&1 || true
    (cd "$tmp" && docker compose -p bs-test-compose down -v >/dev/null 2>&1) || true
    docker volume rm bs-test-vol >/dev/null 2>&1 || true
    docker image rm bs-test-image >/dev/null 2>&1 || true
    rm -rf "$tmp"
}
trap cleanup EXIT
ok() { echo "PASS $1"; }
fail() { echo "FAIL $1"; exit 1; }
same() { [ "$2" = "$3" ] || fail "$1: expected '$2', got '$3'"; ok "$1"; }
retry() { for _ in $(seq 1 50); do if "$@" 2>/dev/null; then return 0; fi; sleep 0.1; done; return 1; }

docker pull -q "$image" >/dev/null
same "stdin reaches the container and closes" hi "$(echo hi | docker run --rm -i "$image" cat)"
size=$((64 * 1024 * 1024))
same "large streams arrive intact" "$(head -c $size /dev/zero | shasum | cut -c1-40)" "$(head -c $size /dev/zero | docker run --rm -i "$image" sha1sum | cut -c1-40)"
docker run -d --name bs-test-exec "$image" sleep 300 >/dev/null
code=0; docker exec bs-test-exec sh -c 'exit 42' || code=$?
same "exec returns the exit code" 42 "$code"
docker run --rm "$image" nslookup example.com >/dev/null || fail dns
ok "containers resolve names"

mkdir "$tmp/site"
echo from-mac >"$tmp/site/index.html"
docker run --rm -v "$tmp/site:/w" "$image" sh -c 'cat /w/index.html; echo from-linux >/w/back' | grep -q from-mac || fail "bind mount read"
same "bind mounts work both ways" from-linux "$(cat "$tmp/site/back")"

cat >"$tmp/site/serve.sh" <<'S'
while true; do { printf 'HTTP/1.0 200 OK\r\n\r\n'; cat /site/index.html; } | nc -l -p 80; done
S
cat >"$tmp/compose.yaml" <<Y
services:
  web:
    image: $image
    command: ["sh", "/site/serve.sh"]
    volumes: ["./site:/site:ro"]
    ports: ["127.0.0.1::80"]
  client:
    image: $image
    command: sleep 300
Y
(cd "$tmp" && docker compose -p bs-test-compose up -d >/dev/null 2>&1) || fail "compose up"
in_net() { docker exec bs-test-compose-client-1 wget -qO- http://web/ | grep -q from-mac; }
retry in_net || fail "compose service names"
ok "compose services reach each other by name"
port=$(docker port bs-test-compose-web-1 80 | sed 's/.*://')
from_mac() { body=$(curl -fsS --max-time 3 "http://127.0.0.1:$port/") && [ "$body" = from-mac ]; }
retry from_mac || fail "published port"
ok "published ports answer on localhost"
(cd "$tmp" && docker compose -p bs-test-compose down >/dev/null 2>&1)
docker run -d --name bs-test-big -p 127.0.0.1::80 "$image" sh -c \
    'head -c 134217728 /dev/zero >/big; while true; do { printf "HTTP/1.0 200 OK\r\n\r\n"; cat /big; } | nc -l -p 80; done' >/dev/null
big=$(docker port bs-test-big 80 | sed 's/.*://')
sleep 1
whole() { [ "$(curl -fsS --max-time 10 -o /dev/null -w '%{size_download}' "http://127.0.0.1:$big/")" = 134217728 ]; }
retry whole || fail "large download"
whole || fail "large download ends cleanly"
ok "large downloads finish and close"
closed() { ! nc -z 127.0.0.1 "$port"; }
retry closed || fail "port closes"
ok "ports close with their container"

printf 'FROM %s\nRUN echo built >/built\n' "$image" >"$tmp/Dockerfile"
docker build -q -t bs-test-image "$tmp" >/dev/null
same "docker build works" built "$(docker run --rm bs-test-image cat /built)"
same "amd64 images run" x86_64 "$(docker run --rm --platform linux/amd64 "$image" uname -m)"
docker pull -q --platform linux/arm64 "$image" >/dev/null

docker run --rm -v bs-test-vol:/v "$image" sh -c 'echo kept >/v/file'
if [ "${1:-}" = --restart ]; then
    "$dir/../bloodstack-vm" down >/dev/null
    "$dir/../bloodstack-vm" up >/dev/null
fi
same "volumes persist" kept "$(docker run --rm -v bs-test-vol:/v "$image" cat /v/file)"
echo "PASS all engine checks"
