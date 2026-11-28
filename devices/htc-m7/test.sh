#!/bin/sh
# HTC One M7 offline tests (no phone involved):
#  1. device tree vs. vendor kernel (voltages, supplies, GPIOs, memory map)
#  2. hboot handoff in QEMU with the real boot.img, three ATAG memory layouts
#  3. stage-1 userspace in QEMU virt (USB gadget, DHCP, telnet, serial, probe)
DEVICE=htc-m7
. "$(dirname "$0")/../../scripts/lib.sh"
S=$DEVICE_DIR/scripts
[ -s "$OUT/boot-htc-m7-stage1.img" ] || die "build first: devices/htc-m7/build.sh"
[ -s "$OUT/qemu/zImage" ] || "$S/build-qemu.sh"
python3 -I "$S/check-dts.py"
for mem in vendor full none; do
	python3 -I "$S/qemu-handoff.py" --atag-mem "$mem" --seconds 30 \
		--keep "$WORK/qemu-handoff/$mem" > "$WORK/logs/handoff-$mem.log" 2>&1 ||
		{ cat "$WORK/logs/handoff-$mem.log"; die "handoff ($mem) failed"; }
	echo "ok    hboot handoff, ATAG_MEM=$mem ($(grep -c '^ok' "$WORK/logs/handoff-$mem.log") checks)"
done
python3 -I "$S/qemu-stage1.py" --timeout 240
