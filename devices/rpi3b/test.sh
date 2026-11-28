#!/bin/sh
# Raspberry Pi 3B offline test: boot the SD card image in QEMU raspi3b.
DEVICE=rpi3b
. "$(dirname "$0")/../../scripts/lib.sh"
[ -s "$OUT/falloutos-rpi3b.img" ] || die "build first: devices/rpi3b/build.sh"
python3 -I "$DEVICE_DIR/scripts/qemu-boot.py" --timeout 900
