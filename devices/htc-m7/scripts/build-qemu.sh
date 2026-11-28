#!/bin/sh
# Build the QEMU "virt" test kernel: the stage-1 kernel (same tree, patches,
# configs and initramfs) plus kernel/config/qemu-virt-test.config.
# Output: out/htc-m7/qemu/zImage, System.map, kernel.config
# Not for the phone; see qemu-stage1.py.
DEVICE=htc-m7
. "$(dirname "$0")/../../../scripts/lib.sh"
KERNEL_OBJ=$WORK/build/linux-qemu \
OUT=$OUT/qemu \
EXTRA_CONFIG=$DEVICE_DIR/kernel/config/qemu-virt-test.config \
	"$DEVICE_DIR/scripts/build-kernel.sh"
