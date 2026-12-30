#!/bin/sh
# Offline, project-independent engine workload. Prints BS_T <name> <seconds>.
set -eu
export HOME=/tmp GOROOT="$PWD/go" GOCACHE="$PWD/cache" GOTMPDIR="$PWD/tmp" CGO_ENABLED=0 GOTOOLCHAIN=local GOFLAGS=-mod=mod GOPROXY=off
mkdir -p tmp
now() { cut -d' ' -f1 /proc/uptime; }
timed() {
    name=$1; shift
    a=$(now); "$@" >/dev/null; b=$(now)
    echo "BS_T $name $(awk "BEGIN{print $b-$a}")"
}
spawn() { i=0; while [ $i -lt 4000 ]; do /bin/busybox true; i=$((i+1)); done; }
files() { mkdir f; for n in 1 2 3; do mkdir "f/$n"; tar -xf /sources/go.tar -C "f/$n"; done; find f -type f -print0 | xargs -0 cat | wc -c; rm -rf f; }
echo "BS_CPUS $(nproc)"
timed extract tar -xf /sources/go.tar
[ -f /sources/quick ] || timed compile go/bin/go build -a -o tmp/ std cmd/compile cmd/link cmd/go
[ ! -f /sources/compile ] || exit 0
timed memory /sources/touch 6144
timed memory_again /sources/touch 6144
timed spawn spawn
timed files files
