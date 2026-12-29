#!/bin/sh
# Run a private, disposable two-service Compose project against the orbstack context.
set -eu
cd "$(dirname "$0")/.."
cli=$PWD/bloodstack
root=$(mktemp -d)
uuid=$(uuidgen)
[ -n "$uuid" ] || exit 1
project=bstest$(printf '%s' "$uuid" | tr -d '-' | tr '[:upper:]' '[:lower:]')
cd "$root"
compose() { "$cli" orb compose -p "$project" -f compose.yaml "$@"; }
cleanup() {
    compose down --timeout 3 --volumes || echo "Cleanup failed for $project" >&2
    rm -f compose.yaml index.html
    rmdir "$root" || :
}
printf '%s' "$project" >index.html
cat >compose.yaml <<'YAML'
services:
  web:
    image: busybox:1.37.0
    command: ["httpd", "-f", "-h", "/www"]
    volumes:
      - ./index.html:/www/index.html:ro
    ports:
      - "127.0.0.1::80"
  client:
    image: alpine:3.22
    command: ["sleep", "120"]
YAML
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
compose up -d
compose exec -T client wget -q -T 5 -O - http://web/ | grep -Fx "$project"
endpoint=$(compose port web 80)
case "$endpoint" in 127.0.0.1:*) ;; *) exit 1 ;; esac
[ "$(curl --noproxy '*' --max-time 10 --retry 3 --retry-connrefused -fsS "http://$endpoint/")" = "$project" ]
compose down --timeout 3 --volumes
trap - EXIT HUP INT TERM
rm -f compose.yaml index.html
rmdir "$root"
echo 'PASS Compose DNS, bind mount, loopback port and teardown'
