# Shared offline checks for devices with DEVICE_BUILD=pmos-apple-netboot.
# Source this file after scripts/lib.sh with DEVICE set; no phone is accessed.

[ "${DEVICE_BUILD:-}" = pmos-apple-netboot ] || die "$DEVICE is not an Apple netboot device"
[ -n "${DEVICE_DTBS:-}" ] || die "$DEVICE has no DEVICE_DTBS"
[ -n "${DEVICE_DTB_COMPATIBLES:-}" ] || die "$DEVICE has no DEVICE_DTB_COMPATIBLES"

for f in \
	"$OUT/falloutos-$DEVICE.img" \
	"$OUT/falloutos-$DEVICE.img.sha256" \
	"$OUT/m1n1-linux.bin" \
	"$OUT/m1n1-linux.bin.sha256" \
	"$OUT/m1n1-linux.macho" \
	"$OUT/m1n1-linux.macho.sha256" \
	"$OUT/monitor-stub.macho" \
	"$OUT/monitor-stub.macho.sha256" \
	"$OUT/boot/vmlinuz" \
	"$OUT/boot/initramfs" \
	"$OUT/boot/cmdline.txt"; do
	[ -s "$f" ] || die "build first or missing artifact: $f"
done

grep -Fqx "FALLOUTOS_MATCH_DT=\"$DEVICE_DTB_COMPATIBLES\"" "$DEVICE_DIR/profile.conf" ||
	die "$DEVICE profile does not match $DEVICE_DTB_COMPATIBLES"
grep -Fqx "deviceinfo_dtb=\"$DEVICE_DTBS\"" "$DEVICE_DIR/rootfs/etc/deviceinfo" ||
	die "$DEVICE deviceinfo does not select $DEVICE_DTBS"
grep -Fqx 'deviceinfo_initfs_compression="gzip"' "$DEVICE_DIR/rootfs/etc/deviceinfo" ||
	die "$DEVICE must use gzip initramfs for m1n1"
grep -Eq '^device-apple-idevice-kernel-(4k|16k) ' "$DEVICE_DIR/packages.lock" ||
	die "$DEVICE has no locked Apple kernel subpackage"
grep -Fq "falloutos.device=$DEVICE" "$OUT/boot/cmdline.txt" ||
	die "$DEVICE cmdline has no FalloutOS device override"
grep -Fq 'console=ttySAC0,115200' "$OUT/boot/cmdline.txt" ||
	die "$DEVICE cmdline has no Apple serial console"

# Build repeated --dtb/--compatible arguments. Device-tree paths are
# deliberately whitespace-free, as are the compatible strings.
set --
for dtb in $DEVICE_DTBS; do
	dtb_file=${dtb##*/}.dtb
	[ -s "$OUT/boot/$dtb_file" ] || die "build first or missing artifact: $OUT/boot/$dtb_file"
	set -- "$@" --dtb "$OUT/boot/$dtb_file"
done
for compatible in $DEVICE_DTB_COMPATIBLES; do
	set -- "$@" --compatible "$compatible"
done

(cd "$OUT" && sha256sum -c "falloutos-$DEVICE.img.sha256" \
	&& sha256sum -c m1n1-linux.bin.sha256 \
	&& sha256sum -c m1n1-linux.macho.sha256 \
	&& sha256sum -c monitor-stub.macho.sha256) || die "$DEVICE artifact hash check failed"

for kind in raw macho; do
	case $kind in
	raw)
		m1n1=$WORK/rootfs/$DEVICE/usr/share/m1n1/m1n1-idevice.bin
		payload=$OUT/m1n1-linux.bin
		;;
	macho)
		m1n1=$WORK/rootfs/$DEVICE/usr/share/m1n1/m1n1-idevice.macho
		payload=$OUT/m1n1-linux.macho
		;;
	esac
	python3 -I "$REPO/scripts/m1n1-payload.py" --check --format "$kind" \
		--m1n1 "$m1n1" --kernel "$OUT/boot/vmlinuz" \
		--initramfs "$OUT/boot/initramfs" --cmdline "$OUT/boot/cmdline.txt" \
		"$@" --output "$payload" || die "$DEVICE $kind payload check failed"
done

echo "ok    $DEVICE: NBD image, hashes and both m1n1 payloads"
