#!/bin/sh
# FalloutOS rpi3b: device-specific rootfs setup. Runs inside the rootfs at
# image build time, after core/setup.sh.
set -eu

# The Pi 3B has no USB device (gadget) port: pmOS' DHCP server for USB
# networking (enabled on every pmOS device) has nothing to serve here.
rc-update del unudhcpd.usb0 boot >/dev/null 2>&1 || true
