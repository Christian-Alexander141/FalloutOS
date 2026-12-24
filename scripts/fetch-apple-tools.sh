#!/bin/sh
# Fetch, verify and build the host tools that boot FalloutOS on an iPhone.
#
#   scripts/fetch-apple-tools.sh
#
# Result: work/tools/apple/bin/ (gaster, hBootPatcher, irecovery, ipsw,
# palera1n) and work/tools/apple/share/ (im4m signature files). Everything is
# pinned in sources.lock. No root, nothing is installed system-wide, no phone
# is accessed and no Apple firmware is downloaded here.

. "$(dirname "$0")/lib.sh"
need git curl sha256sum tar bzip2 make cc ar ranlib xxd pkg-config
[ "$(uname -m)" = x86_64 ] || die "the pinned ipsw and palera1n files are for x86_64"
pkg-config --exists libusb-1.0 libcrypto readline ||
	die "missing headers: install libusb-1.0-0-dev, libssl-dev and libreadline-dev"

A=${WORK:?}/tools/apple
SRC=${WORK:?}/src/apple
DL=${WORK:?}/dl/apple-tools
LOG=$WORK/logs/apple-tools.log
mkdir -p "$A/bin" "$A/share/im4m" "$SRC" "$DL" "$WORK/logs"
: > "$LOG"
GH=https://github.com

# done_is NAME PIN: NAME was already built from exactly this pin
done_is() { [ "$(cat "$A/$1.pin" 2>/dev/null)" = "$2" ]; }
mark() { printf '%s\n' "$2" > "$A/$1.pin"; }
run() { "$@" >> "$LOG" 2>&1 || die "$1 failed, see $LOG"; }

# --- remote_boot: data files only ------------------------------------------------
git_at "$SRC/remote_boot" "$REMOTE_BOOT_URL" "$REMOTE_BOOT_COMMIT"
cp "$SRC"/remote_boot/im4m/*.im4m "$A/share/im4m/"
cp "$SRC/remote_boot/empty_trustcache.bin" "$A/share/"
msg "remote_boot data ok"

# --- gaster (the exploit payloads are prebuilt files in its repository) -----------
if ! done_is gaster "$GASTER_COMMIT"; then
	git_at "$SRC/gaster" "$GASTER_URL" "$GASTER_COMMIT"
	run make -C "$SRC/gaster" clean
	run make -C "$SRC/gaster" CC=cc libusb_dyn
	install -m 755 "$SRC/gaster/gaster" "$A/bin/gaster"
	mark gaster "$GASTER_COMMIT"
fi
msg "gaster ok"

# --- hBootPatcher -------------------------------------------------------------------
if ! done_is hBootPatcher "$HBOOTPATCHER_COMMIT-$PLOOSHFINDER_COMMIT"; then
	git_at "$SRC/hBootPatcher" "$HBOOTPATCHER_URL" "$HBOOTPATCHER_COMMIT"
	git_at "$SRC/hBootPatcher/plooshfinder" "$PLOOSHFINDER_URL" "$PLOOSHFINDER_COMMIT"
	# explicit targets: "all" would run git submodule update
	run make -C "$SRC/hBootPatcher" CC=cc dirs
	run make -C "$SRC/hBootPatcher" CC=cc hBootPatcher
	install -m 755 "$SRC/hBootPatcher/hBootPatcher" "$A/bin/hBootPatcher"
	mark hBootPatcher "$HBOOTPATCHER_COMMIT-$PLOOSHFINDER_COMMIT"
fi
msg "hBootPatcher ok"

# --- irecovery, with its two libraries linked statically ------------------------------
# Built in a new directory each time, so no old tree has to be cleaned up.
limd() { # NAME VERSION SHA256 [configure options]
	name=$1 ver=$2 sha=$3
	shift 3
	f=$DL/$name-$ver.tar.bz2
	fetch "$GH/libimobiledevice/$name/releases/download/$ver/$name-$ver.tar.bz2" "$f"
	check_hash sha256 "$sha" "$f"
	tar xjf "$f" -C "$B"
	(
		cd "$B/$name-$ver"
		PKG_CONFIG_PATH=$B/prefix/lib/pkgconfig
		export PKG_CONFIG_PATH
		run ./configure --prefix="$B/prefix" --disable-shared --enable-static "$@"
		run make -j"$(nproc)"
		run make install
	)
}
pin=$LIBPLIST_VERSION-$LIMD_GLUE_VERSION-$LIBIRECOVERY_VERSION
if ! done_is irecovery "$pin"; then
	B=$(mktemp -d "$SRC/irecovery.XXXXXX")
	limd libplist "$LIBPLIST_VERSION" "$LIBPLIST_SHA256" --without-cython
	limd libimobiledevice-glue "$LIMD_GLUE_VERSION" "$LIMD_GLUE_SHA256"
	limd libirecovery "$LIBIRECOVERY_VERSION" "$LIBIRECOVERY_SHA256" --without-udev
	install -m 755 "$B/prefix/bin/irecovery" "$A/bin/irecovery"
	mark irecovery "$pin"
fi
msg "irecovery ok ($("$A/bin/irecovery" --version))"

# --- release binaries ---------------------------------------------------------------------
unpack() { # NAME URL SHA256 MEMBER
	done_is "$1" "$3" && return 0
	f=$DL/${2##*/}
	fetch "$2" "$f"
	check_hash sha256 "$3" "$f"
	tar xzf "$f" -O "$4" > "$A/bin/$1.part"
	chmod 755 "$A/bin/$1.part"
	mv "$A/bin/$1.part" "$A/bin/$1"
	mark "$1" "$3"
}
unpack ipsw "$GH/blacktop/ipsw/releases/download/v$IPSW_VERSION/ipsw_${IPSW_VERSION}_linux_x86_64.tar.gz" \
	"$IPSW_SHA256" ipsw
unpack palera1n "$GH/palera1n/palera1n/releases/download/v$PALERA1N_VERSION/palera1n-linux-x86_64.tar.gz" \
	"$PALERA1N_SHA256" bin/palera1n
msg "ipsw $IPSW_VERSION and palera1n $PALERA1N_VERSION ok"
msg "tools: $A/bin"
