# shellcheck shell=sh
# FalloutOS build helpers. Sourced by the other scripts.
#
# Generic scripts live in scripts/, device-specific ones in
# devices/<codename>/. A device script sets DEVICE before sourcing this file;
# lib.sh then also sources devices/$DEVICE/sources.lock and sets OUT to
# out/$DEVICE.

set -eu

msg() { printf '==> %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

# Repository root: walk up from the calling script.
if [ -z "${REPO:-}" ]; then
	REPO=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
	while [ ! -f "$REPO/scripts/lib.sh" ] || [ ! -f "$REPO/sources.lock" ]; do
		[ "$REPO" != / ] || die "repository root not found from $0"
		REPO=$(dirname "$REPO")
	done
fi
WORK=${WORK:-$REPO/work}

# shellcheck source=../sources.lock
. "$REPO/sources.lock"

if [ -n "${DEVICE:-}" ]; then
	DEVICE_DIR=$REPO/devices/$DEVICE
	[ -f "$DEVICE_DIR/device.conf" ] || die "unknown device: $DEVICE"
	# shellcheck disable=SC1091
	. "$DEVICE_DIR/device.conf"
	if [ -f "$DEVICE_DIR/sources.lock" ]; then
		# shellcheck disable=SC1091
		. "$DEVICE_DIR/sources.lock"
	fi
	OUT=${OUT:-$REPO/out/$DEVICE}
else
	OUT=${OUT:-$REPO/out}
fi

if [ -n "${SOURCE_DATE_EPOCH:-}" ]; then
	export SOURCE_DATE_EPOCH
	KBUILD_BUILD_TIMESTAMP=$(LC_ALL=C date -u -d "@$SOURCE_DATE_EPOCH")
	export KBUILD_BUILD_TIMESTAMP
fi
for v in KBUILD_BUILD_USER KBUILD_BUILD_HOST KBUILD_BUILD_VERSION; do
	eval "[ -n \"\${$v:-}\" ]" && export "${v?}"
done
export LC_ALL=C TZ=UTC

need() {
	for t in "$@"; do
		command -v "$t" >/dev/null 2>&1 || die "missing host tool: $t"
	done
}

# check_hash ALGO EXPECTED FILE
check_hash() {
	got=$("${1}sum" "$3" | cut -d' ' -f1)
	[ "$got" = "$2" ] || die "$1 mismatch for $3: expected $2, got $got"
}

# fetch URL DEST [FALLBACK_URL]
fetch() {
	[ -s "$2" ] && return 0
	mkdir -p "$(dirname "$2")"
	curl -fsSL --retry 3 -o "$2.part" "$1" ||
		{ [ -n "${3:-}" ] && curl -fsSL --retry 3 -o "$2.part" "$3"; } ||
		die "download failed: $1"
	mv "$2.part" "$2"
}

# git_at DIR URL COMMIT [SPARSE_PATH...]: checkout of exactly COMMIT
git_at() {
	dir=$1 url=$2 commit=$3
	shift 3
	if [ ! -d "$dir/.git" ]; then
		git init -q "$dir"
		git -C "$dir" remote add origin "$url"
	fi
	if [ $# -gt 0 ]; then
		git -C "$dir" sparse-checkout set --no-cone "$@"
	fi
	if ! git -C "$dir" cat-file -e "$commit^{commit}" 2>/dev/null; then
		msg "fetching $url @ $commit"
		git -C "$dir" fetch -q --depth 1 --filter=blob:none origin "$commit"
	fi
	git -C "$dir" checkout -q --detach "$commit"
	[ "$(git -C "$dir" rev-parse HEAD)" = "$commit" ] || die "$dir not at $commit"
}

PMAPORTS=$WORK/src/pmaports
PMBOOTSTRAP=$WORK/src/pmbootstrap
APK_STATIC=$WORK/tools/apk.static
QEMU_SRC=$WORK/src/qemu/qemu-$QEMU_VERSION
QEMU_USER_AARCH64=$WORK/build/qemu-user/qemu-aarch64
QEMU_SYSTEM_DIR=$WORK/build/qemu
