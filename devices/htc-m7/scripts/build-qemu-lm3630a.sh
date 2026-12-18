#!/bin/sh
# Build the QEMU vexpress-a15 test kernel for the LM3630A backlight driver:
# same tree and patches as the phone kernel, but vexpress_defconfig plus
# kernel/config/qemu-lm3630a-test.config (the versatile I2C controller QEMU
# emulates). Output: out/htc-m7/qemu-lm3630a/zImage, lm3630a_bl.ko,
# kernel.config
# Not for the phone; see qemu-lm3630a.py.
DEVICE=htc-m7
. "$(dirname "$0")/../../../scripts/lib.sh"
KERNEL_OBJ=$WORK/build/linux-qemu-lm3630a
. "$(dirname "$0")/env.sh"
need git make bc bison flex perl
OUT=$OUT/qemu-lm3630a

CROSS_COMPILE=$TOOLCHAIN_DIR/$TOOLCHAIN_PREFIX
[ -x "${CROSS_COMPILE}gcc" ] ||
	die "cross compiler missing, run scripts/fetch-sources.sh toolchain"

prepare_kernel_tree
mkdir -p "$KERNEL_OBJ" "$OUT"

kmake() {
	make -C "$KERNEL_SRC" O="$KERNEL_OBJ" ARCH=arm \
		CROSS_COMPILE="$CROSS_COMPILE" LOCALVERSION= -j"$(nproc)" "$@"
}

frag=$DEVICE_DIR/kernel/config/qemu-lm3630a-test.config
kmake vexpress_defconfig
ARCH=arm "$KERNEL_SRC/scripts/kconfig/merge_config.sh" -m -O "$KERNEL_OBJ" \
	"$KERNEL_OBJ/.config" "$frag"
kmake olddefconfig
grep -E '^(CONFIG_|# CONFIG_)' "$frag" |
while IFS= read -r line; do
	grep -qxF "$line" "$KERNEL_OBJ/.config" || die "config not applied: $line"
done

# The DTB target also builds scripts/dtc, which qemu-lm3630a.py uses.
kmake zImage modules arm/vexpress-v2p-ca15-tc1.dtb
cp "$KERNEL_OBJ/arch/arm/boot/zImage" \
	"$KERNEL_OBJ/drivers/video/backlight/lm3630a_bl.ko" "$OUT/"
cp "$KERNEL_OBJ/.config" "$OUT/kernel.config"
msg "test kernel: $OUT/zImage"
