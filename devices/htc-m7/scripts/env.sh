# shellcheck shell=sh
# HTC One M7 build paths, sourced after scripts/lib.sh by the M7 scripts.
KERNEL_SRC=$WORK/src/linux
KERNEL_OBJ=${KERNEL_OBJ:-$WORK/build/linux}
TOOLCHAIN_DIR=$WORK/toolchain
BUSYBOX=$WORK/busybox/bin/busybox
