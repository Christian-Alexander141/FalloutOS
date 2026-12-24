#!/bin/sh
# One-time setup, started by the iPhone tool through pkexec: install the udev
# rule next to this script. Undo:
#   sudo rm /etc/udev/rules.d/70-falloutos-iphone.rules
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
[ "$(id -u)" = 0 ] || { echo "run with: pkexec $0" >&2; exit 1; }
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
install -m 644 -o root -g root "$here/70-falloutos-iphone.rules" /etc/udev/rules.d/70-falloutos-iphone.rules
udevadm control --reload
# apply it to an iPhone that is already connected
udevadm trigger --action=add --subsystem-match=usb --attr-match=idVendor=05ac
