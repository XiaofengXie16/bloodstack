#!/bin/sh
# Create a source archive from a clean commit. Optionally add a macOS preview binary.
set -eu
cd "$(dirname "$0")/.."
[ -z "$(git status --porcelain)" ] || { echo "Commit changes before packaging" >&2; exit 1; }
version=$(sed -n 's/^ *version: "\([0-9.]*\)"/\1/p' package.blood)
[ -n "$version" ]
target=${1:?provide an absolute output directory}
case "$target" in /*) ;; *) exit 2 ;; esac
mkdir -p "$target"
base="bloodstack-$version"
git archive --prefix=bloodstack/ -o "$target/$base.zip" HEAD
if [ -n "${2:-}" ]; then
    file "$2" | grep -q 'Mach-O 64-bit arm64 executable'
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    unzip -q "$target/$base.zip" -d "$tmp"
    cp "$2" "$tmp/bloodstack/bloodstack"
    (
        cd "$tmp/bloodstack"
        shasum -a 256 bloodstack > SHA256SUMS
        cd ..
        zip -qr preview.zip bloodstack
    )
    mv "$tmp/preview.zip" "$target/$base-macos-arm64-preview.zip"
fi
