#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p build/boot-src
# Only a file called main.swift may hold top-level code next to other files.
cp boot.swift build/boot-src/main.swift
xcrun swiftc -O build/boot-src/main.swift address.swift -o build/boot
codesign --force -s - --entitlements virtualization.plist build/boot
xcrun swiftc -O client.swift -o build/client
# The shared Dockerfile builder needs Go for its guest agent. Without it, every build boots its own VM.
if command -v go >/dev/null; then
    (cd engine/agent && CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath -ldflags '-s -w' -o ../../build/agent .)
    sh engine/compile.sh heavy/builder.swift build/builder
else
    echo "Go is missing. Skipping the shared Dockerfile builder." >&2
fi
