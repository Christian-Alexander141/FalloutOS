#!/bin/sh
# Build a pmOS/Nura based FalloutOS image.
#
#   scripts/pmos-image.sh <device>          e.g. rpi3b or apple-n71
#
# Inputs, all pinned: devices/<device>/packages.lock (package files and
# their sha256), core/ (identical on every device), devices/<device>/
# (hardware configuration), the profiles of all devices (for the core's
# runtime detection).
# Output: out/<device>/falloutos-<device>.img (+ .sha256), and the boot
# files under out/<device>/boot/. pmos-sdcard produces an SD-card image;
# pmos-apple-netboot produces an NBD image and m1n1 payloads.
#
# No root needed: the rootfs is built in a user namespace (subordinate
# UIDs via newuidmap), package scripts of the target architecture run
# through a binfmt_misc instance of that namespace with a static
# qemu-<arch>. This is what pmbootstrap does with sudo, chroot and the
# host's binfmt_misc.

DEVICE=${1:?usage: scripts/pmos-image.sh <device>}
. "$(dirname "$0")/lib.sh"
case ${DEVICE_BUILD:-} in
pmos-sdcard|pmos-apple-netboot) ;;
*) die "$DEVICE is not built with pmos-image.sh (DEVICE_BUILD=${DEVICE_BUILD:-})" ;;
esac
need unshare newuidmap newgidmap mke2fs mkfs.vfat mcopy mmd sfdisk truncate dd sha256sum python3

[ -x "$APK_STATIC" ] || die "run scripts/fetch-tools.sh first"
case $DEVICE_ARCH in
aarch64) QEMU_USER=$QEMU_USER_AARCH64 ;;
*) die "no user-mode emulator configured for $DEVICE_ARCH" ;;
esac
[ -x "$QEMU_USER" ] || die "run scripts/fetch-tools.sh first"

LOCKFILE=$DEVICE_DIR/packages.lock
[ -f "$LOCKFILE" ] || die "no $LOCKFILE, run scripts/pmos-lock.py $DEVICE"
SOURCE_DATE_EPOCH=$(sed -n 's/^SOURCE_DATE_EPOCH=//p' "$LOCKFILE")
[ -n "$SOURCE_DATE_EPOCH" ] || die "$LOCKFILE has no SOURCE_DATE_EPOCH"
export SOURCE_DATE_EPOCH

# Repository snapshot (scripts/pmos-lock.py): signed indexes and package
# files, all checked against the lock. Missing package files are fetched
# again from the mirror (still checked); a missing index cannot be, since
# the mirrors only serve the current one: re-lock in that case.
snap_name=${APK_SNAP_DIR:-$DEVICE_ARCH}
case $snap_name in
''|*/*|.|..) die "invalid APK_SNAP_DIR: $snap_name" ;;
esac
SNAP=$WORK/cache/apk/$snap_name
grep '^index ' "$LOCKFILE" | while read -r _ repo sha; do
	idx=$SNAP/$repo/$DEVICE_ARCH/APKINDEX.tar.gz
	[ -f "$idx" ] || die "index snapshot $idx missing; run scripts/pmos-lock.py $DEVICE"
	check_hash sha256 "$sha" "$idx"
done
grep -vE '^(#|index |SOURCE_DATE_EPOCH=)' "$LOCKFILE" | while read -r name ver repo sha; do
	case $repo in
	pmos) url=$PMOS_MIRROR ;;
	alpine-main) url=$ALPINE_MIRROR/main ;;
	alpine-community) url=$ALPINE_MIRROR/community ;;
	*) die "unknown repository $repo for $name" ;;
	esac
	f=$SNAP/$repo/$DEVICE_ARCH/$name-$ver.apk
	fetch "$url/$DEVICE_ARCH/$name-$ver.apk" "$f"
	check_hash sha256 "$sha" "$f"
done
msg "$(grep -cvE '^(#|index |SOURCE_DATE_EPOCH=)' "$LOCKFILE") packages and $(grep -c '^index ' "$LOCKFILE") indexes verified against packages.lock"

mkdir -p "$OUT" "$WORK/rootfs"
export DEVICE SNAP QEMU_USER EXTRA_OVERLAY
exec unshare --map-root-user --map-auto --mount --pid --fork --mount-proc \
	--propagation private "$REPO/scripts/pmos-image-inner.sh"
