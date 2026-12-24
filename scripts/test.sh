#!/bin/sh
# Run the offline tests: nothing here talks to or writes to a device.
#
#   scripts/test.sh                       core, tools + every device with tests
#   scripts/test.sh core tools rpi3b      selected parts
#
# Device tests expect a build (scripts/build.sh); see devices/<codename>/test.sh.
. "$(dirname "$0")/lib.sh"
[ $# -gt 0 ] || set -- core tools $(cd "$REPO/devices" && for d in */test.sh; do echo "${d%/test.sh}"; done)
failed=
for t in "$@"; do
	msg "=== test: $t"
	if [ "$t" = core ]; then
		"$REPO/core/tests/run.sh" || failed="$failed $t"
	elif [ "$t" = tools ]; then
		python3 -I "$REPO/tools/sd-flasher/test_core.py" || failed="$failed $t"
		python3 -I "$REPO/tools/iphone-tool/test_iphone.py" || failed="$failed $t"
		python3 -I "$REPO/tools/iphone-tool/test_boot.py" || failed="$failed $t"
	elif [ -x "$REPO/devices/$t/test.sh" ]; then
		"$REPO/devices/$t/test.sh" || failed="$failed $t"
	else
		die "no tests for $t"
	fi
done
if [ -n "$failed" ]; then
	msg "FAILED:$failed"
	exit 1
fi
msg "all tests passed: $*"
