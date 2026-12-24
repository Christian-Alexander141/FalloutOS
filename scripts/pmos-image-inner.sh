#!/bin/sh
# Second half of scripts/pmos-image.sh, running as root of a user namespace
# (own mount and PID namespace). Do not call directly.
#
# Steps (the same order pmbootstrap uses):
#  1. binfmt_misc instance of this namespace -> static qemu for the target
#  2. empty rootfs: usr/bin merge links, signing keys, repositories
#  3. device overlay first (deviceinfo, boot-deploy hook, kernel cmdline),
#     so the kernel's mkinitfs trigger already sees it
#  4. apk add of exactly the locked package files, offline
#  5. core overlay, all device profiles, boot files, fstab
#  6. core/setup.sh (and devices/<device>/setup.sh) inside the rootfs
#  7. mkinitfs (initramfs + boot-deploy) with the final fstab and cmdline
#  8. clean up, fixed timestamps
#  9. boot FS (FAT), root FS (ext4), MBR image; Apple netboot payloads

[ -n "${DEVICE:-}" ] || { echo "error: run scripts/pmos-image.sh" >&2; exit 1; }
. "$(dirname "$0")/lib.sh"
[ "$(id -u)" = 0 ] || die "not running as namespace root"

R=$WORK/rootfs/$DEVICE
BOOTSTAGE=$WORK/rootfs/$DEVICE.boot
LOCKFILE=$DEVICE_DIR/packages.lock
umask 022

# --- 1. binfmt_misc -------------------------------------------------------------
mount -t binfmt_misc binfmt_misc /proc/sys/fs/binfmt_misc
case $DEVICE_ARCH in
aarch64)
	magic='\x7fELF\x02\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x02\x00\xb7\x00'
	mask='\xff\xff\xff\xff\xff\xff\xff\x00\xff\xff\xff\xff\xff\xff\xff\xff\xfe\xff\xff\xff'
	;;
*) die "no binfmt pattern for $DEVICE_ARCH" ;;
esac
# F: the kernel opens the emulator now, so it need not exist in the rootfs
printf '%s' ":qemu-$DEVICE_ARCH:M::$magic:$mask:$QEMU_USER:F" > /proc/sys/fs/binfmt_misc/register

# --- 2. empty rootfs --------------------------------------------------------------
rm -rf "$R" "$BOOTSTAGE"
mkdir -p "$R/usr/bin" "$R/usr/lib" "$R/etc/apk/keys" "$R/proc" "$R/dev" "$R/sys" "$R/tmp"
ln -s usr/bin "$R/bin"
ln -s usr/lib "$R/lib"
ln -s usr/bin "$R/sbin"     # pmaports.cfg: supported_bin_merge=True
ln -s bin "$R/usr/sbin"
cp "$PMBOOTSTRAP"/pmb/data/keys/*.pub "$R/etc/apk/keys/"
printf '%s\n' "$PMOS_MIRROR" "$ALPINE_MIRROR/main" "$ALPINE_MIRROR/community" \
	> "$R/etc/apk/repositories"

# chroot environment for package scripts and setup
mount --bind "$R" "$R"           # "/" must be a mount point (boot-deploy runs df)
mount -t proc proc "$R/proc"
mount --rbind /dev "$R/dev"
mount --rbind /sys "$R/sys"
mount -t tmpfs tmpfs "$R/tmp"
in_root() {
	chroot "$R" /usr/bin/env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin HOME=/root \
		SOURCE_DATE_EPOCH="$SOURCE_DATE_EPOCH" LC_ALL=C TZ=UTC "$@"
}

# --- 3. device overlay --------------------------------------------------------------
[ -d "$DEVICE_DIR/rootfs" ] && cp -a "$DEVICE_DIR/rootfs/." "$R/"

# --- 4. packages ------------------------------------------------------------------------
world=$(grep -hv '^#' "$REPO/core/packages" "$DEVICE_DIR/packages" | sed 's/#.*//' | tr -s ' \t' '\n' | sed '/^$/d')
msg "installing $(echo "$world" | wc -l) packages and their dependencies (offline snapshot)"
set --
for repo in $(grep '^index ' "$LOCKFILE" | cut -d' ' -f2); do
	set -- "$@" --repository "$SNAP/$repo"
done
# shellcheck disable=SC2086
"$APK_STATIC" --root "$R" --arch "$DEVICE_ARCH" --no-progress --no-network \
	--no-cache --repositories-file /dev/null "$@" --initdb \
	add --no-interactive $world > "$WORK/logs/$DEVICE-apk.log" 2>&1 ||
	{ tail -n 30 "$WORK/logs/$DEVICE-apk.log" >&2; die "apk add failed"; }
grep -E '^(ERROR|WARNING)' "$WORK/logs/$DEVICE-apk.log" >&2 || true
# exactly the locked set, nothing more, nothing less
awk '/^P:/{p=substr($0,3)} /^V:/{print p, substr($0,3)}' "$R/lib/apk/db/installed" |
	LC_ALL=C sort > "$WORK/lock/$DEVICE.installed"
grep -vE '^(#|index |SOURCE_DATE_EPOCH=)' "$LOCKFILE" | cut -d' ' -f1,2 | LC_ALL=C sort |
	diff -u - "$WORK/lock/$DEVICE.installed" >&2 || die "installed packages differ from packages.lock"

# --- 5. core, profiles, boot files, fstab -------------------------------------------------
cp -a "$REPO/core/rootfs/." "$R/"
mkdir -p "$R/usr/share/falloutos/devices"
for p in "$REPO"/core/profiles/*/profile.conf "$REPO"/devices/*/profile.conf; do
	name=$(basename "$(dirname "$p")")
	install -D -m 0644 "$p" "$R/usr/share/falloutos/devices/$name/profile.conf"
done
[ -d "$DEVICE_DIR/boot" ] && cp -a "$DEVICE_DIR/boot/." "$R/boot/"
volid=$(echo "$IMAGE_BOOT_VOLID" | tr '[:lower:]' '[:upper:]' | sed 's/^\(....\)/\1-/')
cat > "$R/etc/fstab" <<EOF
# FalloutOS $DEVICE (scripts/pmos-image.sh). More information:
# https://postmarketos.org/fstab
UUID=$IMAGE_ROOT_UUID	/	ext4	defaults	0 0
UUID=$volid	/boot	vfat	defaults	0 0
EOF
{
	echo "FALLOUTOS_DEVICE_BUILT_FOR=$DEVICE"
	echo "FALLOUTOS_PACKAGES_SHA256=$(sha256sum "$LOCKFILE" | cut -d' ' -f1)"
	echo "FALLOUTOS_SOURCE_DATE_EPOCH=$SOURCE_DATE_EPOCH"
} > "$R/usr/share/falloutos/build-info"

# Optional extra overlay, e.g. a demo fallout-ui for a hardware test. Unset in
# a normal build, so the default image stays bit-reproducible. A build that
# uses it is deliberately not identical to the standard image.
if [ -n "${EXTRA_OVERLAY:-}" ]; then
	[ -d "$EXTRA_OVERLAY" ] || die "EXTRA_OVERLAY is not a directory: $EXTRA_OVERLAY"
	msg "extra overlay: $EXTRA_OVERLAY"
	cp -a "$EXTRA_OVERLAY/." "$R/"
fi

# --- 6. setup ------------------------------------------------------------------------------
cp "$REPO/core/setup.sh" "$R/tmp/falloutos-core-setup.sh"
in_root /bin/sh /tmp/falloutos-core-setup.sh
if [ -f "$DEVICE_DIR/setup.sh" ]; then
	cp "$DEVICE_DIR/setup.sh" "$R/tmp/falloutos-device-setup.sh"
	in_root /bin/sh /tmp/falloutos-device-setup.sh
fi

# --- 7. initramfs + boot files ------------------------------------------------------------
msg "mkinitfs"
in_root mkinitfs > "$WORK/logs/$DEVICE-mkinitfs.log" 2>&1 ||
	{ tail -n 30 "$WORK/logs/$DEVICE-mkinitfs.log" >&2; die "mkinitfs failed"; }
grep -E 'falloutos|cmdline' "$WORK/logs/$DEVICE-mkinitfs.log" >&2 || true

# --- 8. clean up --------------------------------------------------------------------------------
# submounts inherited from the parent namespace are locked: detach the trees
umount "$R/tmp"
umount -l "$R/sys"
umount -l "$R/dev"
umount "$R/proc"
umount -l "$R"
# apk.log holds the install times; the package list is in lib/apk/db
rm -rf "$R/var/cache/apk"/* "$R/root/.ash_history" "$R/var/log/apk.log"
find "$R" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +

# --- 9. file systems and image -------------------------------------------------------------
MiB=1048576
boot_bytes=$((IMAGE_BOOT_SIZE_MIB * MiB))
root_start_mib=$((IMAGE_BOOT_START_MIB + IMAGE_BOOT_SIZE_MIB))
root_bytes=$(((IMAGE_SIZE_MIB - root_start_mib) * MiB))
img=$OUT/falloutos-$DEVICE.img
rm -f "$img" "$OUT/boot.vfat" "$OUT/root.ext4"

# The boot partition gets /boot; the ext4 root keeps an empty /boot.
mv "$R/boot" "$BOOTSTAGE"
mkdir "$R/boot"
touch -h -d "@$SOURCE_DATE_EPOCH" "$R/boot" "$R"

case $IMAGE_BOOT_FS in
fat32) fatbits=32 ;;
fat16) fatbits=16 ;;
*) die "unsupported IMAGE_BOOT_FS=$IMAGE_BOOT_FS" ;;
esac
truncate -s "$boot_bytes" "$OUT/boot.vfat"
# --invariant sets a fixed volume ID itself; -i after it sets ours
mkfs.vfat --invariant -F "$fatbits" -n pmOS_boot -i "$IMAGE_BOOT_VOLID" "$OUT/boot.vfat" 2>&1 |
	grep -v "lowercase labels" >&2 || true
# fixed order and timestamps (mtools takes them from SOURCE_DATE_EPOCH / -m)
(cd "$BOOTSTAGE" && find . -mindepth 1 -type d | LC_ALL=C sort) | while read -r d; do
	mmd -i "$OUT/boot.vfat" "::${d#.}"
done
(cd "$BOOTSTAGE" && find . -type f | LC_ALL=C sort) | while read -r f; do
	mcopy -m -i "$OUT/boot.vfat" "$BOOTSTAGE/${f#./}" "::${f#.}"
done

E2FSPROGS_FAKE_TIME=$SOURCE_DATE_EPOCH mke2fs -q -t ext4 -L pmOS_root \
	-U "$IMAGE_ROOT_UUID" -E "hash_seed=$IMAGE_ROOT_HASH_SEED,root_owner=0:0" \
	-d "$R" "$OUT/root.ext4" "$((root_bytes / 1024))k"
# mke2fs -d takes atime/ctime from the build tree, i.e. the build time
python3 -I "$REPO/scripts/ext4-fix-times.py" "$OUT/root.ext4" "$SOURCE_DATE_EPOCH"

truncate -s "$((IMAGE_SIZE_MIB * MiB))" "$img"
sfdisk -q "$img" <<EOF
label: dos
label-id: $IMAGE_DISK_ID
unit: sectors

start=$((IMAGE_BOOT_START_MIB * 2048)), size=$((IMAGE_BOOT_SIZE_MIB * 2048)), type=c, bootable
start=$((root_start_mib * 2048)), type=83
EOF
dd if="$OUT/boot.vfat" of="$img" bs=1M seek="$IMAGE_BOOT_START_MIB" conv=notrunc,sparse status=none
dd if="$OUT/root.ext4" of="$img" bs=1M seek="$root_start_mib" conv=notrunc,sparse status=none
rm -f "$OUT/boot.vfat" "$OUT/root.ext4"

# Boot files for the QEMU test or for the Apple payload writer.
rm -rf "$OUT/boot"
mkdir -p "$OUT/boot"
if [ "$DEVICE_BUILD" = pmos-apple-netboot ]; then
	[ -n "${DEVICE_DTBS:-}" ] || die "$DEVICE has no DEVICE_DTBS"
	[ -n "${DEVICE_DTB_COMPATIBLES:-}" ] || die "$DEVICE has no DEVICE_DTB_COMPATIBLES"
	for f in vmlinuz initramfs cmdline.txt; do
		[ -f "$BOOTSTAGE/$f" ] || die "Apple boot file missing: $BOOTSTAGE/$f"
		cp "$BOOTSTAGE/$f" "$OUT/boot/"
	done
	# Build repeated --dtb/--compatible arguments. Device-tree paths are
	# deliberately whitespace-free, as are the compatible strings.
	set --
	for dtb in $DEVICE_DTBS; do
		dtb_file=${dtb##*/}.dtb
		[ -f "$BOOTSTAGE/$dtb_file" ] || die "Apple boot file missing: $BOOTSTAGE/$dtb_file"
		cp "$BOOTSTAGE/$dtb_file" "$OUT/boot/"
		set -- "$@" --dtb "$OUT/boot/$dtb_file"
	done
	for compatible in $DEVICE_DTB_COMPATIBLES; do
		set -- "$@" --compatible "$compatible"
	done
	for kind in raw macho; do
		case $kind in
		raw)
			m1n1=$R/usr/share/m1n1/m1n1-idevice.bin
			payload=$OUT/m1n1-linux.bin
			;;
		macho)
			m1n1=$R/usr/share/m1n1/m1n1-idevice.macho
			payload=$OUT/m1n1-linux.macho
			;;
		esac
		python3 -I "$REPO/scripts/m1n1-payload.py" --format "$kind" \
			--m1n1 "$m1n1" --kernel "$OUT/boot/vmlinuz" \
			--initramfs "$OUT/boot/initramfs" --cmdline "$OUT/boot/cmdline.txt" \
			"$@" --output "$payload"
	done
	# second file of the iBoot method (remote_boot), see docs/iphone-tool.md
	cp "$R/usr/share/m1n1/idevice-monitor-stub.macho" "$OUT/monitor-stub.macho"
	(cd "$OUT" && for f in m1n1-linux.bin m1n1-linux.macho monitor-stub.macho; do
		sha256sum "$f" > "$f.sha256"
	done)
else
	# QEMU loads the Pi kernel, DTB and initramfs itself.
	for f in falloutos-Image initramfs cmdline.txt config.txt usercfg.txt bcm2837-rpi-3-b.dtb; do
		[ -f "$BOOTSTAGE/$f" ] && cp "$BOOTSTAGE/$f" "$OUT/boot/"
	done
fi

(cd "$OUT" && sha256sum "$(basename "$img")" > "$(basename "$img").sha256" && cat "$(basename "$img").sha256")
msg "image: $img"
if [ "$DEVICE_BUILD" = pmos-apple-netboot ]; then
	msg "m1n1 payloads: $OUT/m1n1-linux.bin and $OUT/m1n1-linux.macho"
fi
