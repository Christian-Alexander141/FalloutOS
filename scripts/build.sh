#!/bin/sh
# Build FalloutOS for one, several or all devices.
#
#   scripts/build.sh                 every device in devices/
#   scripts/build.sh rpi3b htc-m7    the given devices
#
# Each device builds with its own backend (devices/<codename>/build.sh,
# DEVICE_BUILD in device.conf); the core is the same for all of them.
. "$(dirname "$0")/lib.sh"
[ $# -gt 0 ] || set -- $(cd "$REPO/devices" && for d in */device.conf; do echo "${d%/device.conf}"; done)
for d in "$@"; do
	[ -x "$REPO/devices/$d/build.sh" ] || die "unknown device: $d"
	msg "=== $d"
	"$REPO/devices/$d/build.sh"
done
