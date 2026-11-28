#!/bin/sh
# HTC One M7, stage 1: fetch + verify, kernel with built-in initramfs, boot.img.
# Output: out/htc-m7/boot-htc-m7-stage1.img (RAM boot only, see docs/htc-m7).
DEVICE=htc-m7
. "$(dirname "$0")/../../scripts/lib.sh"
"$DEVICE_DIR/scripts/fetch-sources.sh" toolchain
"$DEVICE_DIR/scripts/build-kernel.sh"
"$DEVICE_DIR/scripts/build-bootimg.sh"
