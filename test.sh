#!/bin/sh
set -eu
tmp=$(mktemp -d)
trap '/bin/rm -rf "$tmp"' EXIT
export TRACE="$tmp/trace"
export PATH="$tmp"
cat_stub='#!/bin/sh
printf "%s" "${0##*/}" >>"$TRACE"
printf " <%s>" "$@" >>"$TRACE"
printf "\n" >>"$TRACE"
case "$0" in */container) exit "${APPLE_RC:-0}";; esac'
printf '%s\n' "$cat_stub" >"$tmp/docker"
/bin/chmod +x "$tmp/docker"
check() {
    code=$1
    expected=$2
    shift 2
    : > "$TRACE"
    status=0
    ./bloodstack "$@" >"$tmp/out" 2>"$tmp/err" || status=$?
    actual=$(/bin/cat "$TRACE")
    if [ "$status" != "$code" ] || [ "$actual" != "$expected" ]; then
        printf 'Failed %s (status %s)\n%s\n' "$*" "$status" "$actual"
        /bin/cat "$tmp/err"
        exit 1
    fi
    printf 'PASS %s\n' "$*"
}
check 127 'docker <--context> <orbstack> <ps>' ps
/bin/cp "$tmp/docker" "$tmp/container"
check 0 'container <list>
docker <--context> <orbstack> <ps>' ps
check 0 'container <run> <--rm> <alpine> <echo> <two words> <$(false)> <>' apple run alpine echo 'two words' '$(false)' ''
check 0 'docker <--context> <orbstack> <run> <--rm> <alpine> <uname> <-a>' orb run alpine uname -a
check 0 'docker <--context> <orbstack> <compose> <up> <-d>' orb compose up -d
check 2 '' apple compose up
check 2 '' orb run --privileged
check 2 '' apple run
check 2 '' other list
check 2 '' orb list ignored
export APPLE_RC=42
check 42 'container <list>' apple list
unset APPLE_RC
check 0 '' --help
check 0 '' --version
[ "$(/bin/cat "$tmp/out")" = 0.3.0 ]
check 0 'container <run> <--detach> <--name> <demo> <alpine> <sleep> <30>' apple launch demo alpine sleep 30
check 0 'docker <--context> <orbstack> <run> <--detach> <--name> <demo> <nginx>' orb launch demo nginx
check 0 'container <exec> <demo> <echo> <hello world>' apple exec demo echo 'hello world'
check 0 'docker <--context> <orbstack> <exec> <demo> <sh> <-c> <echo hi>' orb exec demo sh -c 'echo hi'
check 0 'container <list> <--all>' apple list --all
check 0 'docker <--context> <orbstack> <ps> <--all>' orb list --all
for action in start stop logs; do
    check 0 "container <$action> <demo>" apple "$action" demo
    check 0 "docker <--context> <orbstack> <$action> <demo>" orb "$action" demo
done
check 0 'docker <--context> <orbstack> <container> <inspect> <demo>' orb inspect demo
check 0 'container <inspect> <demo>' apple inspect demo
check 0 'container <delete> <demo>' apple rm demo
check 0 'docker <--context> <orbstack> <rm> <demo>' orb rm demo
check 2 '' apple rm --all
check 2 '' apple stop demo other
check 2 '' apple exec demo
check 2 '' apple launch demo --privileged
check 2 '' orb launch '' alpine
check 2 '' orb exec demo -it
check 2 '' apple
check 2 ''
check 2 '' orb nonsense demo
/bin/rm "$tmp/docker"
check 0 'container <list>' apple list
check 127 'container <list>' ps
check 0 'container <exec> <--interactive> <--tty> <demo> </bin/sh>' apple shell demo
check 0 'container <exec> <--interactive> <--tty> <demo> </bin/bash>' apple shell demo /bin/bash
check 2 '' apple shell demo --all
check 127 '' orb list
check 2 '' ids --socket relative
check 2 '' ids --socket /tmp/demo --unknown
check 1 '' ids --socket "$tmp/absent"

/bin/cp "$tmp/container" "$tmp/bloodstack-vm"
check 0 'bloodstack-vm <serve>' vm serve
check 0 'bloodstack-vm <stop>' vm stop
check 0 'bloodstack-vm <run> <printf> <%s> <two words> <>' vm run printf '%s' 'two words' ''
check 2 '' vm run
check 2 '' vm stop extra
check 0 'bloodstack-vm <up>' vm up
check 0 'bloodstack-vm <down>' vm down
check 0 'bloodstack-vm <status>' vm status
check 2 '' vm up extra
check 2 '' vm run --help
check 0 'bloodstack-vm <serve> <--project> <my repo>' vm serve --project 'my repo'
check 2 '' vm serve --project
check 2 '' vm serve --project ''
check 2 '' vm serve --other dir
check 0 'bloodstack-vm <serve> <--network> <--project-rw> <my repo> <--image> <bun>' vm serve --network --project-rw 'my repo' --image bun
check 2 '' vm serve --image --network
check 2 '' vm serve --project-rw
check 2 '' vm build
check 0 'bloodstack-vm <build> <my project> <--output> <my image.tar>' vm build 'my project' --output 'my image.tar'
