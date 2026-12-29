#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p build
xcrun swiftc -O boot.swift -o build/boot
codesign --force -s - --entitlements virtualization.plist build/boot
xcrun swiftc -O client.swift -o build/client
