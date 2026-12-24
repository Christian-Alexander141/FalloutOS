#!/bin/sh
# FalloutOS core: configure the rootfs. Runs inside the target (chroot) at
# image build time, after all packages and overlays are installed. The same
# on every device; device-specific steps belong in devices/<codename>/setup.sh.
set -eu

. /usr/share/falloutos/core.conf
user=$FALLOUTOS_SESSION_USER

# Session user. Like pmbootstrap's default user (uid 10000), but without a
# password: it logs in automatically on the main console. sshd refuses empty
# passwords, and the user is not in "wheel", so there is no sudo/doas
# without setting a password first.
if ! id "$user" >/dev/null 2>&1; then
	adduser -D -u 10000 -s /bin/sh -g FalloutOS "$user"
fi
passwd -d "$user" >/dev/null
for g in audio input netdev plugdev video; do
	addgroup -S "$g" 2>/dev/null || true
	addgroup "$user" "$g" 2>/dev/null || true
done

# Consoles. The main console (tty1 unless a profile says otherwise) gets
# autologin, the device's debug console a login prompt; both wrappers read
# the profile detected at boot. tty2-tty6 keep their plain gettys.
sed -i -e '/^tty1::/d' -e '/falloutos\//d' /etc/inittab
sed -i '/^# Set up a couple of getty/a\
::respawn:/usr/libexec/falloutos/console-getty\
::respawn:/usr/libexec/falloutos/serial-getty' /etc/inittab

# Hardware detection before the gettys start
rc-update add falloutos-device boot >/dev/null

echo falloutos > /etc/hostname

# Reproducible: the "last password change" field would be today's date, also
# in the backup copy that the account tools leave behind.
if [ -n "${SOURCE_DATE_EPOCH:-}" ]; then
	days=$((SOURCE_DATE_EPOCH / 86400))
	for f in /etc/shadow /etc/shadow-; do
		[ ! -f "$f" ] || sed -i -E "s/^([^:]*:[^:]*):[0-9]*:/\\1:$days:/" "$f"
	done
fi
