#!/bin/sh
# Runs inside the Linux arm64 build container. Inputs in /in, result in /out.
set -eu
cd /build
mkdir linux
tar -xf /in/linux.tar.xz -C linux --strip-components=1
cd linux
for p in /in/patches/*.patch; do patch -p1 <"$p"; done
cp /in/apple.config .config
scripts/kconfig/merge_config.sh -m .config /in/tuned.config >/dev/null
make olddefconfig >/dev/null
grep -E 'TRANSPARENT_HUGEPAGE|CONTPTE|DEBUG_INFO_NONE|^CONFIG_(EXT4_FS|VIRTIO_BLK|VIRTIO_FS|OVERLAY_FS)=' .config
make -j"$(nproc)" Image >/out/make.log 2>&1 || { tail -30 /out/make.log; exit 1; }
cp arch/arm64/boot/Image /out/Image.tmp
mv /out/Image.tmp /out/Image
cp .config /out/config
