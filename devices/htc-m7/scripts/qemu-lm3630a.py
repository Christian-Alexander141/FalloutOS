#!/usr/bin/env python3
"""Run the patched LM3630A backlight driver against an emulated register file.

    devices/htc-m7/scripts/build-qemu-lm3630a.sh   # once: test kernel
    devices/htc-m7/scripts/qemu-lm3630a.py [--timeout 90]

QEMU's vexpress-a15 has an I2C controller Linux drives (i2c-versatile). An
at24c-eeprom at 0x36 on that bus behaves like an 8-bit register file: the
driver's register writes land in it, reads return what was written. The
guest first writes a chip state into it (datasheet reset values, or the
state the vendor init sequence leaves), then loads the driver as a module
and prints every register after probe and after two brightness changes.

The EEPROM has 256 bytes and no backing file on purpose: QEMU's block layer
only takes multiples of 512 bytes, and with rom-size=512 the at24c model
keeps the high bit of its address pointer across transfers (cur = (cur << 8)
| byte), so every second register access lands in the upper half.

The device tree node is the one from the phone's DTB
(out/htc-m7/qcom-apq8064-htc-m7.dtb), minus enable-gpios and pinctrl, which
have no counterpart on vexpress, and with status "okay". Variants change one
property each. The expected values come from the vendor kernel and the TI
datasheet (SNVS974B), not from the driver.

Tested: what the driver writes to the chip for the M7 node, that it never
programs more than the vendor's 20 mA full scale, that invalid currents or
OVP values stop the probe before any register is written, and the old
behaviour without the new properties. Not tested: the real chip (timing,
HWEN, the LED string), the GSBI2/QUP controller, and whether the part on the
phone really is an LM3630A - that needs the register read-out on the phone.

Exit status 0 if every check passes.
"""

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent
DEV = REPO / "devices/htc-m7"
WORK = REPO / "work"

# Datasheet SNVS974B 7.6.1, default reset values
RESET = {0x00: 0xC0, 0x01: 0x18, 0x02: 0x38, 0x05: 0x1F, 0x06: 0x1F, 0x1F: 0x02}
# What the vendor kernel's init sequence (board-m7-display.c, PWM IC >= A2)
# leaves: 0x50=0x02 0x01=0x09 0x02=0x78 0x05=0x14 0x00=0x04, then 0x03=0xff
VENDOR = {**RESET, 0x50: 0x02, 0x01: 0x09, 0x02: 0x78, 0x05: 0x14,
          0x00: 0x04, 0x03: 0xFF}

CTRL, CONFIG, BOOST, BRT_A, I_A, FILTER = 0x00, 0x01, 0x02, 0x03, 0x05, 0x50


def fs_current_ua(i_a):
    return 5000 + (i_a & 0x1F) * 750          # datasheet equation 1


def m7_expect(r):
    """Registers after probe for the M7 node: the vendor values except
    PWM (mainline sets brightness over I2C) and the filter strength (the
    datasheet's recommended 0x03 instead of the vendor's 0x02)."""
    return [
        ("Configuration = 0x08 (feedback ILED1 only, PWM off)", r[CONFIG] == 0x08),
        ("Boost Control = 0x78 (OVP 40 V, OCP 1.2 A, 500 kHz) as vendor", r[BOOST] == 0x78),
        ("Current A = 0x14 (20 mA full scale) as vendor", r[I_A] & 0x1F == 0x14),
        ("Control: bank A on, bank B off, LED2 not on A, exponential",
         r[CTRL] & 0x1F == 0x04),
        ("Filter Strength = 0x03 (datasheet 8.3.1)", r[FILTER] == 0x03),
        ("Brightness A = 208 (default-brightness)", r[BRT_A] == 208),
    ]


def runtime_expect(phases):
    phases = {k: v for k, v in phases.items() if k != "preload"}
    out = []
    s1, s2 = phases.get("set100"), phases.get("set2")
    if s1 is None or s2 is None:
        return [("brightness changes ran", False)]
    out.append(("brightness 100: Brightness A = 100", s1[BRT_A] == 100))
    out.append(("brightness 100: sleep bit cleared, bank A on",
                s1[CTRL] & 0x80 == 0 and s1[CTRL] & 0x04))
    out.append(("brightness 2 (< 4): bank A off", s2[CTRL] & 0x04 == 0))
    worst = max(fs_current_ua(p[I_A]) for p in phases.values())
    out.append(("full scale never above 20 mA (max seen %.2f mA)" % (worst / 1000),
                worst <= 20000))
    out.append(("OVP stays 40 V in every phase",
                all(p[BOOST] & 0x60 == 0x60 for p in phases.values())))
    return out


def untouched(phases, preload):
    p = phases.get("probe")
    if p is None:
        return [("registers dumped", False)]
    return [("probe refused, no register written",
             all(p[k] == preload.get(k, 0) for k in p))]


VARIANTS = [
    # name, node edit, preload, expected probe result, checks(phases)
    ("m7", None, RESET, True,
     lambda ph: m7_expect(ph["probe"]) + runtime_expect(ph)),
    ("m7-after-vendor-init", None, VENDOR, True,
     lambda ph: m7_expect(ph["probe"])),
    ("no-new-properties", ("drop", ["led-max-microamp", "ti,ovp-microvolt"]), RESET, True,
     lambda ph: [
         ("Boost Control = 0x38 (driver default, unchanged)", ph["probe"][BOOST] == 0x38),
         ("Current A = 0x1f (driver default, unchanged)", ph["probe"][I_A] & 0x1F == 0x1F),
         ("Configuration = 0x08 (feedback ILED1 only)", ph["probe"][CONFIG] == 0x08)]),
    ("two-strings", ("set", "led-sources", "<0x00 0x01>"), RESET, True,
     lambda ph: [
         ("Configuration = 0x18 (feedback both, as before)", ph["probe"][CONFIG] == 0x18),
         ("Control: LED2 on bank A", ph["probe"][CTRL] & 0x01 == 0x01),
         ("Current A = 0x14", ph["probe"][I_A] & 0x1F == 0x14)]),
    ("current-too-high", ("set", "led-max-microamp", "<30000>"), RESET, False,
     lambda ph: untouched(ph, RESET)),
    ("ovp-invalid", ("set", "ti,ovp-microvolt", "<41000000>"), RESET, False,
     lambda ph: untouched(ph, RESET)),
]


def extract_node(dtc, m7_dtb):
    """The LM3630A node of the phone DTB as DTS text, ready for vexpress."""
    dts = subprocess.run([str(dtc), "-q", "-I", "dtb", "-O", "dts", str(m7_dtb)],
                         check=True, capture_output=True, text=True).stdout
    start = dts.index("led-controller@36 {")
    depth, i = 0, start
    while True:
        if dts[i] == "{":
            depth += 1
        elif dts[i] == "}":
            depth -= 1
            if depth == 0:
                break
        i += 1
    block = dts[start:i + 2]
    keep = [ln for ln in block.splitlines()
            if not re.match(r"\s*(enable-gpios|pinctrl-|status|phandle)\b", ln)]
    disabled = 'status = "disabled"' in block
    return "\n".join(keep), disabled


def edit_node(node, edit):
    if edit is None:
        return node
    if edit[0] == "drop":
        return "\n".join(ln for ln in node.splitlines()
                         if not any(re.match(r"\s*%s\b" % re.escape(p), ln) for p in edit[1]))
    _, prop, value = edit
    new, n = re.subn(r"(\s*%s = )[^;]*;" % re.escape(prop), r"\g<1>%s;" % value, node)
    assert n == 1, prop
    return new


def build_dtb(ksrc, dtc, node, out):
    src = out.with_suffix(".dts")
    src.write_text('#include "vexpress-v2p-ca15-tc1.dts"\n\n&v2m_i2c_dvi {\n%s\n};\n' % node)
    pre = out.with_suffix(".pre.dts")
    subprocess.run(["cpp", "-nostdinc", "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
                    "-I", str(ksrc / "arch/arm/boot/dts/arm"),
                    "-I", str(ksrc / "scripts/dtc/include-prefixes"),
                    "-o", str(pre), str(src)], check=True)
    subprocess.run([str(dtc), "-q", "-I", "dts", "-O", "dtb", "-o", str(out), str(pre)],
                   check=True)


def build_initramfs(busybox, module, out):
    spec = out.with_suffix(".spec")
    spec.write_text(f"""\
dir   /bin      0755 0 0
dir   /dev      0755 0 0
dir   /proc     0755 0 0
dir   /sys      0755 0 0
nod   /dev/console 0600 0 0 c 5 1
file  /bin/busybox {busybox} 0755 0 0
file  /init     {DEV}/test/qemu-lm3630a/init 0755 0 0
file  /lm3630a_bl.ko {module} 0644 0 0
""")
    subprocess.run([sys.executable, "-I", str(REPO / "scripts/mkcpio.py"), str(spec), str(out),
                    "--mtime", os.environ.get("SOURCE_DATE_EPOCH", "0")], check=True)


def run_variant(args, name, dtb, initrd, preload):
    log = args.logdir / ("%s.log" % name)
    log.unlink(missing_ok=True)
    pre = ",".join("%02x%02x" % kv for kv in sorted(preload.items()))
    # Serial output goes to a file: the console stayed silent with
    # "-serial stdio" on a pipe.
    cmd = [str(args.qemu), "-M", "vexpress-a15,audiodev=snd0", "-audiodev", "none,id=snd0",
           "-m", "256M", "-display", "none", "-no-reboot", "-monitor", "none",
           "-chardev", "file,id=con,path=%s" % log, "-serial", "chardev:con",
           "-kernel", str(args.kernel), "-dtb", str(dtb), "-initrd", str(initrd),
           "-append", "console=ttyAMA0 rdinit=/init panic=-1 lm3630a.preload=%s" % pre,
           "-device", "at24c-eeprom,bus=i2c,address=0x36,rom-size=256"]
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           errors="replace", timeout=args.timeout)
        qemu_msg = (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        qemu_msg = "timeout after %ds" % args.timeout
    phases, probe, sysfs, done = {}, None, None, False
    text = log.read_text(errors="replace") if log.exists() else ""
    for line in text.splitlines():
        line = line.strip("\r")
        m = re.match(r"REG (\w+) (0x[0-9a-f]+) (0x[0-9a-f]+)", line)
        if m:
            phases.setdefault(m.group(1), {})[int(m.group(2), 16)] = int(m.group(3), 16)
        elif line.startswith("PROBE "):
            probe = line.split()[1] == "bound"
        elif line.startswith("SYSFS "):
            sysfs = line.split(None, 1)[1].strip()
        elif line.startswith("LM3630A-SELFTEST-DONE"):
            done = True
    if qemu_msg:
        with open(log, "a") as f:
            f.write("\n[qemu] %s\n" % qemu_msg)
    return phases, probe, sysfs, done, log


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--kernel", type=Path, default=REPO / "out/htc-m7/qemu-lm3630a/zImage")
    ap.add_argument("--module", type=Path,
                    default=REPO / "out/htc-m7/qemu-lm3630a/lm3630a_bl.ko")
    ap.add_argument("--m7-dtb", type=Path, default=REPO / "out/htc-m7/qcom-apq8064-htc-m7.dtb")
    ap.add_argument("--ksrc", type=Path, default=WORK / "src/linux")
    ap.add_argument("--dtc", type=Path, default=WORK / "build/linux-qemu-lm3630a/scripts/dtc/dtc")
    ap.add_argument("--busybox", type=Path, default=WORK / "busybox/bin/busybox")
    ap.add_argument("--qemu", type=Path, default=WORK / "build/qemu/qemu-system-arm")
    ap.add_argument("--timeout", type=float, default=90)
    ap.add_argument("--logdir", type=Path, default=REPO / "out/htc-m7/qemu-lm3630a")
    args = ap.parse_args()
    args.logdir.mkdir(parents=True, exist_ok=True)

    tmp = Path(tempfile.mkdtemp(prefix="m7-lm3630a-"))
    node, disabled = extract_node(args.dtc, args.m7_dtb)
    print("==> LM3630A node from %s (%s on the phone)" % (args.m7_dtb.name,
          "disabled" if disabled else "ENABLED"))
    initrd = tmp / "init.cpio"
    build_initramfs(args.busybox, args.module, initrd)

    failed = 0
    for name, edit, preload, want_bound, checks in VARIANTS:
        dtb = tmp / ("%s.dtb" % name)
        build_dtb(args.ksrc, args.dtc, edit_node(node, edit), dtb)
        phases, probe, sysfs, done, log = run_variant(args, name, dtb, initrd, preload)
        loaded = phases.get("preload")
        res = [("self-test completed", done),
               ("chip state preloaded", loaded is not None and
                all(loaded[k] == preload.get(k, 0) for k in loaded)),
               ("driver %s" % ("bound" if want_bound else "refused the node"),
                probe is want_bound)]
        if want_bound:
            res.append(("sysfs: %s" % sysfs, sysfs is not None and
                        sysfs.endswith("max=255 brightness=208") if name.startswith("m7")
                        else sysfs not in (None, "none")))
        if done and "probe" in phases:
            res += checks(phases)
        print("--- %s (preload: %s)" % (name, "vendor init" if preload is VENDOR else "reset"))
        if "probe" in phases:
            print("    after probe: " + " ".join("%02x=%02x" % kv
                                                  for kv in sorted(phases["probe"].items())))
        for what, ok in res:
            print("    %-4s %s" % ("ok" if ok else "FAIL", what))
        bad = sum(not ok for _, ok in res)
        if bad:
            print("    console log: %s" % log)
        failed += bad
    print("\n%s (%d failed)" % ("PASS" if not failed else "FAIL", failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
