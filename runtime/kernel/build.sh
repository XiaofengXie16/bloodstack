#!/bin/sh
# Build the tuned guest kernel. Needs OrbStack and an installed Apple Container kernel.
set -eu
cd "$(dirname "$0")"
version=6.18.56
sum=4633bbda2ab95eaf2a7af4041236451d6759c72e6946265531af4b3aacefbf89
base=${BS_BASE_KERNEL:-$HOME/Library/Application Support/com.apple.container/kernels/default.kernel-arm64}
out=$PWD/../build/kernel
mkdir -p "$out/src"
if ! echo "$sum  $out/src/linux.tar.xz" | shasum -a 256 -c - >/dev/null 2>&1; then
    curl -fL -o "$out/src/linux.tar.xz" "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-$version.tar.xz"
    echo "$sum  $out/src/linux.tar.xz" | shasum -a 256 -c -
fi
# The base kernel embeds its own configuration.
python3 - "$base" "$out/src/apple.config" <<'PY'
import sys, zlib
data = open(sys.argv[1], "rb").read()
start = data.find(b"IKCFG_ST")
if start < 0:
    raise SystemExit("Base kernel has no embedded config")
open(sys.argv[2], "wb").write(zlib.decompressobj(31).decompress(data[start + 8:]))
PY
cp -R tuned.config compile.sh patches "$out/src/"
docker --context orbstack run --rm -v "$out/src:/in:ro" -v "$out:/out" -v /build alpine:3.22 sh -ec '
apk add --no-cache build-base bash bc bison flex elfutils-dev openssl-dev linux-headers perl python3 xz findutils diffutils patch >/dev/null
sh /in/compile.sh'
echo "Built $out/Image"
