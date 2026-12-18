# shellcheck shell=sh
# HTC One M7 build paths, sourced after scripts/lib.sh by the M7 scripts.
KERNEL_SRC=$WORK/src/linux
KERNEL_OBJ=${KERNEL_OBJ:-$WORK/build/linux}
TOOLCHAIN_DIR=$WORK/toolchain
BUSYBOX=$WORK/busybox/bin/busybox

# Pristine tree at the pinned commit plus kernel/patches/*, on the branch
# falloutos-build. Refuses to touch a tree with local changes.
prepare_kernel_tree() {
	[ -z "$(git -C "$KERNEL_SRC" status --porcelain)" ] ||
		die "$KERNEL_SRC has local changes"
	git -C "$KERNEL_SRC" checkout -q -B falloutos-build "$KERNEL_COMMIT"
	for p in "$DEVICE_DIR"/kernel/patches/*.patch; do
		msg "applying $(basename "$p")"
		git -C "$KERNEL_SRC" -c user.name=falloutos -c user.email=build@falloutos \
			-c commit.gpgsign=false am -q --committer-date-is-author-date "$p"
	done
}
