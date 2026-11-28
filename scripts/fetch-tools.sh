#!/bin/sh
# Fetch, verify and build the host tools shared by all devices.
#
#   scripts/fetch-tools.sh
#
# - pmbootstrap @ PMBOOTSTRAP_COMMIT: only its key store (pmb/data/keys) is
#   used; it is the trust anchor for apk.static and every package index
# - apk.static (apk-tools-static, x86_64): sha256 pin, then the signature
#   embedded in the package, checked with openssl against that key store
#   (the same check pmbootstrap does)
# - QEMU release tarball: GPG signature of the QEMU release key and sha256;
#   built as qemu-aarch64 (static, user mode: runs the target's package
#   scripts while building a rootfs) and qemu-system-{arm,aarch64} (tests)
#
# Nothing here needs root. Downloaded code is only executed after its
# signature has been verified.

. "$(dirname "$0")/lib.sh"
need git curl gpg openssl sha256sum tar xz ninja python3 cc

git_at "$PMBOOTSTRAP" "$PMBOOTSTRAP_URL" "$PMBOOTSTRAP_COMMIT"
KEYS=$PMBOOTSTRAP/pmb/data/keys
[ -f "$KEYS/build.postmarketos.org.rsa.pub" ] || die "pmbootstrap key store missing"
msg "pmbootstrap keys ok ($(ls "$KEYS" | grep -c '\.pub$') keys)"

# --- apk.static ---------------------------------------------------------------
if [ ! -x "$APK_STATIC" ]; then
	pkg=$WORK/dl/apk-static/apk-tools-static-$APK_STATIC_VERSION.apk
	fetch "$APK_STATIC_URL" "$pkg"
	check_hash sha256 "$APK_STATIC_SHA256" "$pkg"
	tmp=$(mktemp -d)
	tar xzf "$pkg" -C "$tmp" 2>/dev/null || true
	sig=$(cd "$tmp/sbin" && ls apk.static.SIGN.RSA.sha256.* 2>/dev/null | head -n 1)
	[ -n "$sig" ] || die "apk.static: no signature in package"
	key=${sig#apk.static.SIGN.RSA.sha256.}
	case $key in */*) die "apk.static: bad key name $key" ;; esac
	[ -f "$KEYS/$key" ] || die "apk.static: signed by unknown key $key"
	openssl dgst -sha256 -verify "$KEYS/$key" -signature "$tmp/sbin/$sig" \
		"$tmp/sbin/apk.static" >/dev/null || die "apk.static: bad signature"
	mkdir -p "$(dirname "$APK_STATIC")"
	mv "$tmp/sbin/apk.static" "$APK_STATIC"
	rm -rf "$tmp"
	"$APK_STATIC" --version | grep -q "apk-tools $APK_STATIC_VERSION" ||
		die "apk.static: version is not $APK_STATIC_VERSION"
fi
msg "apk.static ok ($("$APK_STATIC" --version))"

# --- QEMU -----------------------------------------------------------------------
if [ ! -d "$QEMU_SRC" ]; then
	dl=$WORK/dl/qemu
	fetch "$QEMU_URL" "$dl/qemu-$QEMU_VERSION.tar.xz"
	fetch "$QEMU_URL.sig" "$dl/qemu-$QEMU_VERSION.tar.xz.sig"
	fetch "https://keys.openpgp.org/vks/v1/by-fingerprint/$QEMU_SIGNER_FPR" "$dl/signer.asc"
	GNUPGHOME=$dl/gnupg
	export GNUPGHOME
	mkdir -p -m 700 "$GNUPGHOME"
	gpg -q --import "$dl/signer.asc" 2>/dev/null
	gpg --status-fd 1 --verify "$dl/qemu-$QEMU_VERSION.tar.xz.sig" \
		"$dl/qemu-$QEMU_VERSION.tar.xz" 2>/dev/null |
		grep -q "VALIDSIG $QEMU_SIGNER_FPR" || die "QEMU: no valid signature from $QEMU_SIGNER_FPR"
	check_hash sha256 "$QEMU_SHA256" "$dl/qemu-$QEMU_VERSION.tar.xz"
	mkdir -p "$(dirname "$QEMU_SRC")"
	tar xJf "$dl/qemu-$QEMU_VERSION.tar.xz" -C "$(dirname "$QEMU_SRC")"
fi
msg "QEMU $QEMU_VERSION source ok"

mkdir -p "$WORK/logs"
if [ ! -x "$QEMU_USER_AARCH64" ]; then
	b=$(dirname "$QEMU_USER_AARCH64")
	mkdir -p "$b"
	(cd "$b" && "$QEMU_SRC/configure" --static --disable-system \
		--target-list=aarch64-linux-user --disable-docs --disable-tools \
		--disable-rust --disable-werror --disable-guest-agent --disable-plugins &&
		ninja qemu-aarch64) > "$WORK/logs/qemu-user-build.log" 2>&1 ||
		die "qemu-aarch64 build failed, see $WORK/logs/qemu-user-build.log"
fi
msg "qemu-aarch64 (static user mode) ok"

if [ ! -x "$QEMU_SYSTEM_DIR/qemu-system-aarch64" ] || [ ! -x "$QEMU_SYSTEM_DIR/qemu-system-arm" ]; then
	mkdir -p "$QEMU_SYSTEM_DIR"
	# No display (pixman), no network backend: the tests use serial
	# consoles and memory dumps only.
	(cd "$QEMU_SYSTEM_DIR" && "$QEMU_SRC/configure" \
		--target-list=arm-softmmu,aarch64-softmmu --disable-docs --disable-pixman \
		--disable-sdl --disable-gtk --disable-vnc --disable-opengl --disable-rust \
		--enable-fdt=internal --disable-werror --disable-tools --disable-guest-agent &&
		ninja qemu-system-arm qemu-system-aarch64) > "$WORK/logs/qemu-build.log" 2>&1 ||
		die "QEMU system build failed, see $WORK/logs/qemu-build.log"
fi
msg "qemu-system-arm/aarch64 ok"
