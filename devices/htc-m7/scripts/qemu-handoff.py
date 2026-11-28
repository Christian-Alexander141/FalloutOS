#!/usr/bin/env python3
"""Emulate the HTC hboot -> kernel handoff in QEMU and check the memory map.

    devices/htc-m7/scripts/qemu-handoff.py [--bootimg out/htc-m7/boot-htc-m7-stage1.img]
                            [--atag-mem vendor|full|none] [--seconds 40]

What it does, like hboot would:
  * loads kernel and ramdisk from the boot image to the addresses in its
    header, builds an ATAG list (CORE, MEM, INITRD2, CMDLINE, an HTC panel
    tag) at tags_addr and enters the kernel with r0=0, r1=4308 (MACH_M7_UL),
    r2=tags_addr, MMU off, SVC mode
  * fills every region the kernel must not write to with a canary pattern:
    0x80000000-0x805fffff (SMEM, boot loader, TZ) and the holes between the
    vendor RAM banks
  * lets the guest run, then dumps memory through QMP

What it checks:
  * canaries intact (nothing written outside the usable RAM)
  * ATAG list and ramdisk intact (hboot data the kernel or m7-probe needs)
  * the kernel log from guest RAM: model, command line, memory layout,
    reserved regions, and where the CPU ended up (PC -> symbol)

What it does not emulate: any APQ8064 peripheral. QEMU's "virt" board has
RAM at the right addresses and a Cortex-A15 (ARMv7 like Krait), nothing else;
the kernel stops once it touches the first device (GIC, timer). Everything
before that, i.e. decompressor, ATAG merge, memory setup, runs exactly as on
the phone.

Exit status 1 if a canary, the ATAGs or the ramdisk were overwritten, or the
kernel did not get as far as printing its banner.
"""

import argparse
import json
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
MACH_M7_UL = 4308
PAGE_OFFSET = 0xC0000000
HTC_PANEL_TAG = 0x4D534D74
PANEL_SHARP_RENESAS = 0x00940067

# Must never be written by the kernel (vendor memory map, see check-dts.py)
FORBIDDEN = [
    ("smem/bootloader/tz", 0x80000000, 0x00600000),
    ("hole0", 0x88C00000, 0x00400000),
    ("hole1", 0x8CF00000, 0x02200000),
    ("hole2", 0x8F1E0000, 0x00E20000),
]
RAM_CONSOLE = ("ramoops", 0x8F100000, 0x000E0000)  # written by ramoops only

ATAG_MEM_VARIANTS = {
    # what hboot reports is not known yet (open question 3 in 04-kernelstrategie)
    "vendor": [(0x80600000, 0x08600000), (0x89000000, 0x03F00000),
               (0x90000000, 0x70000000)],
    "full": [(0x80000000, 0x80000000)],  # worst case: all of RAM from 0x80000000
    "none": [],
}

# hboot appends its own arguments; the exact set is unknown, these stand in.
HBOOT_EXTRA = "androidboot.mode=normal androidboot.bootloader=x.xx.0000 androidboot.serialno=SH0000000000"


PAGE = 4096


def canary(addr, size):
    """Per 4 KiB page a word derived from the page address, repeated."""
    return b"".join(struct.pack("<I", (a ^ 0x5AA5C33C) & 0xFFFFFFFF) * (PAGE // 4)
                    for a in range(addr, addr + size, PAGE))


def touched_pages(want, got):
    return [i for i in range(0, len(want), PAGE) if want[i:i + PAGE] != got[i:i + PAGE]]


def parse_bootimg(data):
    if data[:8] != b"ANDROID!":
        sys.exit("not an Android boot image")
    (ksz, kaddr, rsz, raddr, ssz, saddr, taddr, page) = struct.unpack_from("<8I", data, 8)
    cmdline = data[64:64 + 512].split(b"\0")[0] + data[608 + 32:608 + 32 + 1024].split(b"\0")[0]
    pages = lambda n: (n + page - 1) // page * page
    koff = page
    roff = koff + pages(ksz)
    return {
        "kernel": data[koff:koff + ksz], "kernel_addr": kaddr,
        "ramdisk": data[roff:roff + rsz], "ramdisk_addr": raddr,
        "tags_addr": taddr, "cmdline": cmdline.decode(),
    }


def atag(tag, *words):
    return struct.pack("<II", 2 + len(words), tag) + struct.pack("<%dI" % len(words), *words)


def build_atags(mem, initrd, cmdline):
    out = atag(0x54410001, 1, 4096, 0)  # ATAG_CORE
    for start, size in mem:
        out += atag(0x54410002, size, start)  # ATAG_MEM
    out += atag(0x54420005, *initrd)  # ATAG_INITRD2 (start, size)
    out += atag(HTC_PANEL_TAG, PANEL_SHARP_RENESAS)  # unknown to Linux, must be ignored
    c = cmdline.encode() + b"\0"
    c += b"\0" * (-len(c) % 4)
    out += struct.pack("<II", 2 + len(c) // 4, 0x54410009) + c  # ATAG_CMDLINE
    out += struct.pack("<II", 0, 0)  # ATAG_NONE
    return out


def entry_stub(r1, r2, entry):
    # mov r0, #0 ; ldr r1, [pc, #4] ; ldr r2, [pc, #4] ; ldr pc, [pc, #4]
    return struct.pack("<7I", 0xE3A00000, 0xE59F1004, 0xE59F2004, 0xE59FF004,
                       r1, r2, entry)


class QMP:
    def __init__(self, path):
        for _ in range(100):
            try:
                self.s = socket.socket(socket.AF_UNIX)
                self.s.connect(str(path))
                break
            except OSError:
                time.sleep(0.1)
        else:
            sys.exit("QMP socket did not appear")
        self.f = self.s.makefile("rw")
        self.f.readline()
        self.cmd("qmp_capabilities")

    def cmd(self, name, **args):
        self.f.write(json.dumps({"execute": name, "arguments": args}) + "\n")
        self.f.flush()
        while True:
            r = json.loads(self.f.readline())
            if "return" in r:
                return r["return"]
            if "error" in r:
                raise RuntimeError(r["error"])

    def hmp(self, line):
        return self.cmd("human-monitor-command", **{"command-line": line})


def symbolize(system_map, addr):
    best = None
    for line in system_map.read_text().splitlines():
        a, t, name = line.split()[:3]
        a = int(a, 16)
        if t.lower() in "tw" and a <= addr and (best is None or a > best[0]):
            best = (a, name)
    return "%s+%#x" % (best[1], addr - best[0]) if best else "?"


LOG_BUF_SHIFT = 17          # CONFIG_LOG_BUF_SHIFT of the M7 config
PRB_AVGBITS = 5             # kernel/printk/printk.c
PRINTK_INFO_SIZE = 88       # struct printk_info on 32-bit ARM, no EXECUTION_CTX
PRB_DESC_SIZE = 12          # struct prb_desc on 32-bit ARM


def log_lines(text_ring, descs, infos):
    """Records of the static printk ring buffer as "[  ts] text", in order."""
    size = len(text_ring)
    out = []
    for i in range(len(descs) // PRB_DESC_SIZE):
        sv, begin, nxt = struct.unpack_from("<3I", descs, i * PRB_DESC_SIZE)
        if (sv >> 30) not in (1, 2) or begin & 1:  # committed/finalized, has data
            continue
        seq, ts, text_len = struct.unpack_from("<QQH", infos, i * PRINTK_INFO_SIZE)
        off = begin % size
        if begin // size != nxt // size and nxt % size:  # wrapped: data starts at 0
            off = 0
        text = text_ring[off + 4:off + 4 + text_len].decode(errors="replace")
        out.append((seq, "[%5d.%06d] %s" % (ts // 10**9, ts % 10**9 // 1000, text)))
    return [t for _, t in sorted(out)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bootimg", type=Path, default=REPO / "out/htc-m7/boot-htc-m7-stage1.img")
    ap.add_argument("--system-map", type=Path, default=REPO / "out/htc-m7/System.map")
    ap.add_argument("--qemu", type=Path, default=REPO / "work/build/qemu/qemu-system-arm")
    ap.add_argument("--atag-mem", choices=ATAG_MEM_VARIANTS, default="vendor")
    ap.add_argument("--seconds", type=float, default=40)
    ap.add_argument("--keep", type=Path, help="keep the memory dumps in this directory")
    args = ap.parse_args()

    img = parse_bootimg(args.bootimg.read_bytes())
    cmdline = (img["cmdline"] + " " + HBOOT_EXTRA).strip()
    atags = build_atags(ATAG_MEM_VARIANTS[args.atag_mem],
                        (img["ramdisk_addr"], len(img["ramdisk"])), cmdline)
    stub_addr = img["tags_addr"] & ~0xFFF  # base; lies in the reserved hboot_atags page
    assert stub_addr + 28 <= img["tags_addr"]

    tmp = Path(args.keep) if args.keep else Path(tempfile.mkdtemp(prefix="m7-handoff-"))
    tmp.mkdir(parents=True, exist_ok=True)
    loads = []

    def load(name, addr, data, cpu=False):
        p = tmp / name
        p.write_bytes(data)
        loads.append((p, addr, cpu))

    for name, addr, size in FORBIDDEN + [RAM_CONSOLE]:
        load("canary-%s.bin" % name.replace("/", "-"), addr, canary(addr, size))
    load("kernel.bin", img["kernel_addr"], img["kernel"])
    load("ramdisk.bin", img["ramdisk_addr"], img["ramdisk"])
    load("atags.bin", img["tags_addr"], atags)
    load("stub.bin", stub_addr, entry_stub(MACH_M7_UL, img["tags_addr"], img["kernel_addr"]),
         cpu=True)

    qmp_path = tmp / "qmp.sock"
    cmd = [str(args.qemu), "-M", "virt,highmem=off", "-cpu", "cortex-a15", "-smp", "1",
           "-m", "3G", "-nodefaults", "-display", "none", "-no-reboot",
           "-qmp", "unix:%s,server=on,wait=off" % qmp_path]
    for p, addr, cpu in loads:
        dev = "loader,file=%s,addr=%#x,force-raw=on" % (p, addr)
        cmd += ["-device", dev + (",cpu-num=0" if cpu else "")]
    print("==> QEMU virt/cortex-a15, 3 GiB at 0x40000000, ATAG_MEM=%s, %gs"
          % (args.atag_mem, args.seconds))
    print("    kernel @ %#x (%d bytes), ramdisk @ %#x, atags @ %#x"
          % (img["kernel_addr"], len(img["kernel"]), img["ramdisk_addr"], img["tags_addr"]))
    print("    cmdline: %s" % cmdline)
    q = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT)
    try:
        qmp = QMP(qmp_path)
        time.sleep(args.seconds)
        qmp.cmd("stop")
        regs = qmp.hmp("info registers")

        def dump(name, addr, size):
            p = tmp / ("dump-%s.bin" % name)
            qmp.cmd("pmemsave", val=addr, size=size, filename=str(p))
            return p.read_bytes()

        dumps = {n: dump(n.replace("/", "-"), a, s) for n, a, s in FORBIDDEN + [RAM_CONSOLE]}
        after_atags = dump("atags", img["tags_addr"], len(atags))
        after_rd = dump("ramdisk", img["ramdisk_addr"], len(img["ramdisk"]))
        sym = {}
        for line in args.system_map.read_text().splitlines():
            a, _, name = line.split()[:3]
            sym[name] = int(a, 16)
        logs, rings = {}, {}
        for phys_off in (0x80000000, 0x80600000):
            pa = lambda name: sym[name] - PAGE_OFFSET + phys_off
            logs[phys_off] = dump("log-%x" % phys_off, pa("__log_buf"), 1 << LOG_BUF_SHIFT)
            n = 1 << (LOG_BUF_SHIFT - PRB_AVGBITS)
            rings[phys_off] = (
                dump("descs-%x" % phys_off, pa("_printk_rb_static_descs"), n * PRB_DESC_SIZE),
                dump("infos-%x" % phys_off, pa("_printk_rb_static_infos"), n * PRINTK_INFO_SIZE))
        qmp.cmd("quit")
    finally:
        try:
            q.wait(timeout=10)
        except subprocess.TimeoutExpired:
            q.kill()
    qemu_out = q.stdout.read().decode(errors="replace").strip()

    failed = False
    print("\n--- memory that must stay untouched")
    for name, addr, size in FORBIDDEN:
        diff = touched_pages(canary(addr, size), dumps[name])
        if diff:
            failed = True
            print("FAIL  %-20s %#x-%#x: %d of %d pages written (%#x-%#x)"
                  % (name, addr, addr + size - 1, len(diff), size // PAGE,
                     addr + diff[0], addr + diff[-1] + PAGE - 1))
        else:
            print("ok    %-20s %#x-%#x intact" % (name, addr, addr + size - 1))
    name, addr, size = RAM_CONSOLE
    changed = touched_pages(canary(addr, size), dumps[name])
    print("info  %-20s %#x-%#x: %d pages written (expected only once ramoops probes)"
          % (name, addr, addr + size - 1, len(changed)))
    for what, before, after in (("ATAG list", atags, after_atags),
                                ("ramdisk", img["ramdisk"], after_rd)):
        ok = before == after
        failed |= not ok
        print("%-4s  %-20s %s" % ("ok" if ok else "FAIL", what, "intact" if ok else "overwritten"))

    print("\n--- kernel")
    pc = int(re.search(r"R15=([0-9a-f]{8})", regs).group(1), 16)
    cpsr = re.search(r"PSR=([0-9a-f]{8})", regs)
    where = symbolize(args.system_map, pc) if pc >= PAGE_OFFSET else "physical address"
    print("PC    %#010x  %s  (CPSR %s)" % (pc, where, cpsr.group(1) if cpsr else "?"))
    phys = [p for p, b in logs.items() if b"Linux version" in b]
    if not phys:
        failed = True
        print("FAIL  no kernel log found in RAM (kernel did not start or lives elsewhere)")
    else:
        p = phys[0]
        print("PHYS_OFFSET %#x (kernel log found at __log_buf for this offset)" % p)
        if p != 0x80600000:
            failed = True
            print("FAIL  kernel runs from %#x, expected 0x80600000" % p)
        lines = log_lines(logs[p], *rings[p])
        print("--- kernel log (%d records)" % len(lines))
        for line in lines:
            print("      " + line)
        (tmp / "kernel-log.txt").write_text("\n".join(lines) + "\n")
        print("full log: %s" % (tmp / "kernel-log.txt"))
    if qemu_out:
        print("\nQEMU: " + qemu_out)
    print("\n%s" % ("FAIL" if failed else "PASS"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
