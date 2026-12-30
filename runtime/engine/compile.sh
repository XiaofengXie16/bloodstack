#!/bin/sh
# compile.sh SOURCE OUTPUT: build a signed VM host together with relay.swift and address.swift.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
# Swift allows top-level code only in main.swift when there are several files.
cp "$1" "$tmp/main.swift"
xcrun swiftc -O "$here/relay.swift" "$here/../address.swift" "$tmp/main.swift" -o "$tmp/out"
codesign --force -s - --entitlements "$here/../virtualization.plist" "$tmp/out"
# Replace the file instead of rewriting it, so a running VM keeps its old binary.
mv "$tmp/out" "$2"
