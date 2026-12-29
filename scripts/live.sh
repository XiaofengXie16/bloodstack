#!/bin/sh
# Exercise only a uniquely named container created by this run.
set -eu
cd "$(dirname "$0")/.."
case "${1:-}" in
  apple|orb) backend=$1 ;;
  *) echo 'usage: scripts/live.sh apple|orb' >&2; exit 2 ;;
esac
image=${TEST_IMAGE:-alpine:3.22}
uuid=$(uuidgen)
[ -n "$uuid" ] || exit 1
name=bs-test-$(printf "%s" "$uuid" | tr '[:upper:]' '[:lower:]')
bs() { ./bloodstack "$backend" "$@"; }
cleanup() {
    bs stop "$name" >/dev/null 2>&1 || :
    bs rm "$name" >/dev/null 2>&1 || :
}
bs list >/dev/null
bs run "$image" true
[ "$(bs run "$image" printf '%s' 'two words')" = 'two words' ]
status=0
bs run "$image" sh -c 'exit 19' || status=$?
[ "$status" = 19 ] || { echo "unexpected exit status $status" >&2; exit 1; }
bs launch "$name" "$image" sh -c 'echo ready; exec sleep 180'
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
bs inspect "$name" >/dev/null
bs exec "$name" sh -c 'echo persisted >/tmp/probe'
logs=$(bs logs "$name" 2>&1)
printf "%s\n" "$logs" | grep -q ready
bs stop "$name"
listing=$(bs list --all)
printf "%s\n" "$listing" | grep -F "$name"
bs start "$name"
[ "$(bs exec "$name" cat /tmp/probe)" = persisted ]
bs stop "$name"
bs rm "$name"
trap - EXIT HUP INT TERM
if bs inspect "$name" >/dev/null 2>&1; then echo 'Container still exists' >&2; exit 1; fi
bs list >/dev/null
echo "PASS $backend live lifecycle"
