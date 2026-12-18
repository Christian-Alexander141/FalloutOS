#!/bin/sh
# Host-side tests of the FalloutOS core scripts (POSIX sh, no device).
#   core/tests/run.sh
# Uses the real profiles of all devices and fake /proc data.
set -u
CORE=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
REPO=$(dirname "$CORE")
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
fails=0
check() {
	if [ "$2" = "$3" ]; then
		echo "ok    $1"
	else
		echo "FAIL  $1: expected '$3', got '$2'"
		fails=$((fails + 1))
	fi
}

# profiles as installed on an image
P=$T/profiles
for p in "$CORE"/profiles/*/profile.conf "$REPO"/devices/*/profile.conf; do
	mkdir -p "$P/$(basename "$(dirname "$p")")"
	cp "$p" "$P/$(basename "$(dirname "$p")")/"
done

detect() { # detect <compatible...> -- <cmdline>
	mkdir -p "$T/dt"
	: > "$T/dt/compatible"
	while [ $# -gt 0 ] && [ "$1" != -- ]; do
		printf '%s\0' "$1" >> "$T/dt/compatible"
		shift
	done
	[ "${1:-}" = -- ] && shift
	echo "${1:-}" > "$T/cmdline"
	FALLOUTOS_PROFILES=$P FALLOUTOS_DT=$T/dt FALLOUTOS_CMDLINE=$T/cmdline \
		FALLOUTOS_RUN=$T/run sh "$CORE/rootfs/usr/libexec/falloutos/detect-device" --write 2>/dev/null
}

check "Pi 3B device tree -> rpi3b" "$(detect raspberrypi,3-model-b brcm,bcm2837)" rpi3b
check "M7 device tree -> htc-m7" "$(detect htc,m7 qcom,apq8064)" htc-m7
check "iPhone 6s device tree -> apple-n71" "$(detect apple,n71 apple,s8000)" apple-n71
check "iPhone 6s TSMC device tree -> apple-n71" "$(detect apple,n71m apple,s8003)" apple-n71
check "iPhone 5s device tree -> apple-n51" "$(detect apple,n51 apple,s5l8960x)" apple-n51
check "iPhone 5s LTE device tree -> apple-n51" "$(detect apple,n53 apple,s5l8960x)" apple-n51
check "unknown board -> generic" "$(detect acme,board acme,soc)" generic
check "most specific compatible wins" "$(detect raspberrypi,3-model-b htc,m7)" rpi3b
check "cmdline override" "$(detect raspberrypi,3-model-b -- 'quiet falloutos.device=htc-m7')" htc-m7
check "unknown override is ignored" "$(detect raspberrypi,3-model-b -- 'falloutos.device=nope')" rpi3b
detect raspberrypi,3-model-b >/dev/null
check "device.env: reason" "$(sed -n 's/^FALLOUTOS_DETECTED_BY=//p' "$T/run/device.env")" '"dt:raspberrypi,3-model-b"'
check "device.env: profile values" "$(sed -n 's/^FALLOUTOS_SERIAL=//p' "$T/run/device.env")" ttyS1:115200
check "device file" "$(cat "$T/run/device")" rpi3b

# session: starts fallout-ui with the device environment, else a shell
mkdir -p "$T/run/session" "$T/bin"
cat > "$T/bin/fallout-ui" <<EOS
#!/bin/sh
env | grep '^FALLOUTOS_' | sort > "$T/ui-env"
exit 3
EOS
chmod +x "$T/bin/fallout-ui"
PATH=$T/bin:$PATH FALLOUTOS_CORE_CONF=$CORE/rootfs/usr/share/falloutos/core.conf \
	FALLOUTOS_RUN=$T/run sh "$CORE/rootfs/usr/libexec/falloutos/session" < /dev/null > "$T/out" 2>&1
check "session runs fallout-ui" "$(grep -c '^FALLOUTOS_DEVICE=rpi3b$' "$T/ui-env" 2>/dev/null)" 1
check "fallout-ui gets the input type" "$(sed -n 's/^FALLOUTOS_INPUT=//p' "$T/ui-env")" keyboard
check "fallout-ui sees FALLOUTOS_SESSION=1" "$(sed -n 's/^FALLOUTOS_SESSION=//p' "$T/ui-env")" 1
check "exit code is logged" "$(grep -c 'fallout-ui exited with 3' "$T/run/session/log")" 1
rm -f "$T/bin/fallout-ui"
PATH=$T/bin:/usr/bin:/bin FALLOUTOS_CORE_CONF=$CORE/rootfs/usr/share/falloutos/core.conf \
	FALLOUTOS_RUN=$T/run sh "$CORE/rootfs/usr/libexec/falloutos/session" < /dev/null > "$T/out" 2>&1
check "without fallout-ui: shell fallback" "$(grep -c 'no fallout-ui installed' "$T/run/session/log")" 1

echo
[ $fails -eq 0 ] && echo "core: PASS" || echo "core: FAIL ($fails)"
[ $fails -eq 0 ]
