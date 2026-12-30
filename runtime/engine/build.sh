#!/bin/sh
# Build the host engine, the guest agent and the small boot ramdisk.
set -eu
cd "$(dirname "$0")"
out=$PWD/../build
mkdir -p "$out"
(cd agent && CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath -ldflags '-s -w' -o "$out/agent" .) &
agent=$!
xcrun swiftc -O engine.swift -o "$out/engine"
codesign --force -s - --entitlements ../virtualization.plist "$out/engine"
wait $agent
# Later boots need only a shell and mount. The full system is already on disk.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
(cd "$tmp" && cpio -idm bin/busybox 'lib/ld-musl-*' <"$out/heavy/base.cpio" 2>/dev/null)
mkdir -p "$tmp/sbin" "$tmp/usr/bin" "$tmp/dev" "$tmp/proc" "$tmp/sys"
for t in sh mount umount mkdir cat seq sleep echo poweroff sync switch_root head tr wc; do ln -s busybox "$tmp/bin/$t"; done
cp init "$tmp/init"
(cd "$tmp" && find . | cpio -o -H newc 2>/dev/null) >"$out/engine-small.tmp"
mv "$out/engine-small.tmp" "$out/engine-small.cpio"
