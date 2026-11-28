#!/bin/sh
# Raspberry Pi 3 Model B: pmOS/Nura based SD card image.
# Output: out/rpi3b/falloutos-rpi3b.img
exec "$(dirname "$0")/../../scripts/pmos-image.sh" rpi3b "$@"
