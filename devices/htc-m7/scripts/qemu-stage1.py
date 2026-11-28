#!/usr/bin/env python3
"""Run the stage-1 userspace in QEMU "virt" and test the USB debug channel.

    devices/htc-m7/scripts/build-qemu.sh   # once: test kernel, same initramfs
    devices/htc-m7/scripts/qemu-stage1.py [--timeout 240]

The test kernel is the stage-1 kernel plus kernel/config/qemu-virt-test.config
(PL011 console, dummy_hcd, USB host drivers), with the unmodified stage-1
initramfs built in. A small overlay (external initrd, test/qemu/) hooks a
self-test in after the probe: /init stays PID 1 and runs exactly as on the
phone. The ATAG list the handoff test uses is placed at 0x80600100, where
m7-probe looks for it; mem=1G keeps the kernel away from that address.

Tested: USB gadget setup, DHCP, telnet shell over CDC-NCM, serial shell over
CDC-ACM, m7-probe (ATAG parser, MMIO guard). Not tested: anything specific
to the APQ8064 (ChipIdea UDC, PHY, regulators, display) - that needs the phone.

Exit status 0 if the self-test reports PASS.
"""

import argparse
import importlib.util
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent
DEV = REPO / "devices/htc-m7"

spec = importlib.util.spec_from_file_location("handoff", HERE / "qemu-handoff.py")
handoff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--kernel", type=Path, default=REPO / "out/htc-m7/qemu/zImage")
    ap.add_argument("--bootimg", type=Path, default=REPO / "out/htc-m7/boot-htc-m7-stage1.img",
                    help="stage-1 boot image (for the command line)")
    ap.add_argument("--qemu", type=Path, default=REPO / "work/build/qemu/qemu-system-arm")
    ap.add_argument("--timeout", type=float, default=240)
    ap.add_argument("--log", type=Path, default=REPO / "out/htc-m7/qemu/console.log")
    args = ap.parse_args()

    img = handoff.parse_bootimg(args.bootimg.read_bytes())
    hboot_cmdline = (img["cmdline"] + " " + handoff.HBOOT_EXTRA).strip()
    # The kernel gets the stage-1 command line plus what QEMU needs; the
    # ATAG list carries what hboot would pass.
    cmdline = img["cmdline"] + " console=ttyAMA0 mem=1G"
    atags = handoff.build_atags(handoff.ATAG_MEM_VARIANTS["vendor"],
                                (img["ramdisk_addr"], len(img["ramdisk"])), hboot_cmdline)

    tmp = Path(tempfile.mkdtemp(prefix="m7-stage1-"))
    (tmp / "atags.bin").write_bytes(atags)
    t = DEV / "test/qemu"
    i = DEV / "initramfs"
    spec_file = tmp / "overlay.spec"
    spec_file.write_text(f"""\
dir   /usr                                   0755 0 0
dir   /usr/share                             0755 0 0
dir   /usr/share/falloutos                   0755 0 0
file  /usr/share/falloutos/m7-probe       {t}/m7-probe-hook  0755 0 0
file  /usr/share/falloutos/m7-probe.real  {i}/m7-probe       0755 0 0
file  /usr/share/falloutos/qemu-selftest  {t}/qemu-selftest  0755 0 0
file  /usr/share/falloutos/qemu-udhcpc.script {t}/udhcpc.script 0755 0 0
""")
    overlay = tmp / "overlay.cpio"
    subprocess.run([sys.executable, "-I", str(REPO / "scripts/mkcpio.py"),
                    str(spec_file), str(overlay),
                    "--mtime", os.environ.get("SOURCE_DATE_EPOCH", "0")], check=True)

    cmd = [str(args.qemu), "-M", "virt,highmem=off", "-cpu", "cortex-a15", "-smp", "4",
           "-m", "2G", "-nodefaults", "-display", "none", "-no-reboot",
           "-serial", "stdio", "-monitor", "none",
           "-kernel", str(args.kernel), "-initrd", str(overlay), "-append", cmdline,
           "-device", "loader,file=%s,addr=%#x,force-raw=on" % (tmp / "atags.bin",
                                                                 img["tags_addr"])]
    print("==> QEMU virt, 4x cortex-a15, kernel %s" % args.kernel)
    print("    cmdline: %s" % cmdline)
    args.log.parent.mkdir(parents=True, exist_ok=True)
    result = None
    with open(args.log, "w") as log:
        q = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, errors="replace")
        watchdog = threading.Timer(args.timeout, q.kill)
        watchdog.start()
        try:
            for line in q.stdout:
                log.write(line)
                if line.startswith("SELFTEST") or "falloutos:" in line or \
                        "Kernel panic" in line:
                    print("    " + line.rstrip())
                if line.startswith("SELFTEST RESULT:"):
                    result = line.split(":", 1)[1].strip()
        finally:
            if not watchdog.is_alive():
                print("    timeout after %ds, QEMU killed" % args.timeout)
            watchdog.cancel()
            try:
                q.wait(timeout=20)
            except subprocess.TimeoutExpired:
                q.kill()
    print("console log: %s" % args.log)
    print(result or "FAIL (no result)")
    return 0 if result == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
