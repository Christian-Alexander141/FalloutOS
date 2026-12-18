#!/usr/bin/env python3
"""Build or verify an m1n1 payload for an Apple iDevice netboot image.

The raw layout is the one used with PongoOS ``bootm``::

    m1n1.bin | chosen.bootargs=...\\n | dtb... | kernel.gz | initramfs.gz | 0000

The Mach-O layout used by remote_boot makes the initramfs length explicit::

    m1n1.macho | m1n1_initramfs | uint32le size | initramfs | kernel | dtb... |
    chosen.bootargs=...\\n | 0000

Only gzip and xz are accepted for the kernel and initramfs, matching
m1n1's payload parser. No device is accessed by this program.
"""

import argparse
import gzip
import hashlib
import lzma
import struct
import sys
import zlib
from pathlib import Path

FDT_MAGIC = b"\xd0\x0d\xfe\xed"
INITRAMFS_MAGIC = b"m1n1_initramfs"
KERNEL_MAGIC = b"ARM\x64"
XZ_MAGIC = b"\xfd7zXZ\x00"


def read_nonempty(path: Path) -> bytes:
    if not path.is_file():
        raise ValueError(f"missing input: {path}")
    data = path.read_bytes()
    if not data:
        raise ValueError(f"empty input: {path}")
    return data


def compression(data: bytes) -> str | None:
    if data.startswith(b"\x1f\x8b"):
        return "gzip"
    if data.startswith(XZ_MAGIC):
        return "xz"
    return None


def decompress(data: bytes, kind: str, description: str) -> bytes:
    try:
        if kind == "gzip":
            return gzip.decompress(data)
        if kind == "xz":
            return lzma.decompress(data)
    except (OSError, EOFError, lzma.LZMAError, zlib.error) as exc:
        raise ValueError(f"invalid {kind} {description}: {exc}") from exc
    raise ValueError(f"unsupported compression for {description}")


def validate_kernel(data: bytes) -> None:
    kind = compression(data)
    if kind is None:
        raise ValueError("kernel must be gzip or xz compressed (it is not the last payload)")
    raw = decompress(data, kind, "kernel")
    if len(raw) < 0x3C or raw[0x38:0x3C] != KERNEL_MAGIC:
        raise ValueError("decompressed kernel has no arm64 Image header at offset 0x38")


def validate_initramfs(data: bytes) -> None:
    kind = compression(data)
    if kind is None:
        raise ValueError("initramfs must be gzip or xz compressed for m1n1")
    raw = decompress(data, kind, "initramfs")
    if not raw.startswith((b"070701", b"070702")):
        raise ValueError("decompressed initramfs is not a newc cpio archive")


def cstring(data: bytes, offset: int, limit: int) -> tuple[str, int]:
    if offset < 0 or offset >= limit:
        raise ValueError("invalid FDT string offset")
    end = data.find(b"\0", offset, limit)
    if end < 0:
        raise ValueError("unterminated FDT string")
    return data[offset:end].decode("ascii"), end + 1


def fdt_root_compatible(data: bytes) -> list[str]:
    """Return the root compatible strings, rejecting malformed FDT data."""
    if len(data) < 40 or data[:4] != FDT_MAGIC:
        raise ValueError("DTB has no FDT header")
    fields = struct.unpack(">10I", data[:40])
    total, struct_off, strings_off = fields[1], fields[2], fields[3]
    strings_size, struct_size = fields[8], fields[9]
    if total != len(data) or struct_off + struct_size > len(data) or strings_off + strings_size > len(data):
        raise ValueError("DTB sizes are inconsistent")
    strings_limit = strings_off + strings_size
    struct_limit = struct_off + struct_size
    pos = struct_off
    depth = 0
    compatible: list[str] = []

    while pos < struct_limit:
        if pos + 4 > struct_limit:
            raise ValueError("truncated FDT token")
        token = struct.unpack(">I", data[pos:pos + 4])[0]
        pos += 4
        if token == 1:  # FDT_BEGIN_NODE
            _, pos = cstring(data, pos, struct_limit)
            pos = (pos + 3) & ~3
            depth += 1
        elif token == 2:  # FDT_END_NODE
            depth -= 1
            if depth < 0:
                raise ValueError("unbalanced FDT nodes")
        elif token == 3:  # FDT_PROP
            if pos + 8 > struct_limit:
                raise ValueError("truncated FDT property")
            length, name_off = struct.unpack(">II", data[pos:pos + 8])
            pos += 8
            if pos + length > struct_limit:
                raise ValueError("truncated FDT property value")
            value = data[pos:pos + length]
            pos = (pos + length + 3) & ~3
            name, _ = cstring(data, name_off + strings_off, strings_limit)
            if depth == 1 and name == "compatible":
                compatible = [part.decode("ascii") for part in value.rstrip(b"\0").split(b"\0") if part]
        elif token == 4:  # FDT_NOP
            continue
        elif token == 9:  # FDT_END
            break
        else:
            raise ValueError(f"unknown FDT token {token}")
    if depth != 0:
        raise ValueError("unclosed FDT node")
    if not compatible:
        raise ValueError("DTB has no root compatible property")
    return compatible


def validate_dtb(data: bytes, expected: list[str]) -> set[str]:
    compatibles = fdt_root_compatible(data)
    matched = set(compatibles).intersection(expected)
    if not matched:
        raise ValueError(f"DTB has none of the expected compatibles {expected!r} (got {', '.join(compatibles)})")
    return matched


def validate_m1n1(data: bytes, kind: str) -> None:
    if kind == "macho" and data[:4] not in (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf"):
        raise ValueError("m1n1 Mach-O input has an invalid magic")


def make_payload(args: argparse.Namespace) -> bytes:
    m1n1 = read_nonempty(Path(args.m1n1))
    kernel = read_nonempty(Path(args.kernel))
    initramfs = read_nonempty(Path(args.initramfs))
    validate_m1n1(m1n1, args.kind)
    validate_kernel(kernel)
    validate_initramfs(initramfs)

    # A model family can have several board variants (for example N51/N53
    # or N71/N71m). Append all of them; m1n1 selects the matching FDT.
    dtb_blobs = []
    seen_compatibles = set()
    for path in args.dtb:
        data = read_nonempty(Path(path))
        seen_compatibles.update(validate_dtb(data, args.compatible))
        dtb_blobs.append(data)
    missing = set(args.compatible) - seen_compatibles
    if missing:
        raise ValueError(f"no DTB supplied for compatibles: {', '.join(sorted(missing))}")
    dtb = b"".join(dtb_blobs)

    cmdline_path = Path(args.cmdline)
    cmdline = read_nonempty(cmdline_path).decode("utf-8").strip()
    if not cmdline or any(char in cmdline for char in "\r\n\0"):
        raise ValueError("cmdline must be one non-empty line without NUL bytes")
    variable = f"chosen.bootargs={cmdline}\n".encode("utf-8")
    if len(variable) > 1024:
        raise ValueError("chosen.bootargs exceeds m1n1's 1024-byte variable limit")

    end = b"\0\0\0\0"
    if args.kind == "raw":
        # Match HoolockLinux' PongoOS recipe: variable, DTBs, kernel, initramfs.
        return m1n1 + variable + dtb + kernel + initramfs + end
    if len(initramfs) > 0xFFFFFFFF:
        raise ValueError("initramfs is too large for the m1n1 length header")
    return (m1n1 + INITRAMFS_MAGIC + struct.pack("<I", len(initramfs)) +
            initramfs + kernel + dtb + variable + end)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--format", dest="kind", choices=("raw", "macho"), required=True)
    parser.add_argument("--m1n1", required=True, help="m1n1-idevice.bin or m1n1-idevice.macho")
    parser.add_argument("--kernel", required=True)
    parser.add_argument("--dtb", action="append", required=True,
                        help="DTB to append; repeat for every model variant")
    parser.add_argument("--initramfs", required=True)
    parser.add_argument("--cmdline", required=True)
    parser.add_argument("--compatible", action="append", required=True,
                        help="expected root compatible; repeat for every model variant")
    parser.add_argument("--output", required=True)
    parser.add_argument("--check", action="store_true", help="compare OUTPUT with the reconstructed payload")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        expected = make_payload(args)
        output = Path(args.output)
        if args.check:
            actual = read_nonempty(output)
            if actual != expected:
                raise ValueError(f"payload mismatch: {output}")
        else:
            output.parent.mkdir(parents=True, exist_ok=True)
            temporary = output.with_name(output.name + ".tmp")
            temporary.write_bytes(expected)
            temporary.replace(output)
        digest = hashlib.sha256(expected).hexdigest()
        print(f"ok    {output} ({args.kind}, {len(expected)} bytes, sha256 {digest})")
        return 0
    except (ValueError, UnicodeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
