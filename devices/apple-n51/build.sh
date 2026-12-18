#!/bin/sh
# Apple iPhone 5s: rootless pmOS/Nura NBD image and m1n1 netboot payloads.
exec "$(dirname "$0")/../../scripts/pmos-image.sh" apple-n51 "$@"
