#!/usr/bin/env python3
"""Boot the FalloutOS rpi3b SD card image in QEMU's raspi3b machine and check it.

    devices/rpi3b/build.sh                     # once
    devices/rpi3b/scripts/qemu-boot.py [--timeout 900]

QEMU emulates the Pi 3B's SoC (UARTs, SD host controller, mailbox, GPIO,
timers, interrupt controller), not its GPU firmware and not HDMI. So QEMU
loads kernel, device tree and initramfs itself: the very files from the
image's boot partition (out/rpi3b/boot/), with the command line from its
cmdline.txt. The SD card is a 4 GiB copy of the 2 GiB image (the image stays unchanged).

Over the serial console (ttyS1, the GPIO 14/15 mini UART on the real
board) the test logs in as the session user and checks: root file system
from the SD card, hardware detection (rpi3b from the device tree), the
autologin session on tty1, the services. Not tested: GPU firmware,
config.txt/usercfg.txt, HDMI console - that needs the board.

Exit status 0 if every check passes.
"""

import argparse
import os
import re
import select
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent.parent
OUT = REPO / "out/rpi3b"

CHECKS = [
    # (description, shell command, regex its output must match)
    ("kernel is the pmOS mainline LTS (6.18)", "uname -r", r"^6\.18\.\d+$"),
    ("device tree model", "cat /proc/device-tree/model; echo", r"Raspberry Pi 3 Model B"),
    ("root is the SD card's ext4 partition", "grep ' / ' /proc/mounts",
     r"^/dev/mmcblk0p2 / ext4 "),
    ("boot partition mounted", "grep ' /boot ' /proc/mounts", r"^/dev/mmcblk0p1 /boot vfat "),
    # the test card is 4 GiB, the image 2 GiB: pmOS' initramfs grows the root
    ("root grown to the card size (first boot)",
     "df -m / | awk 'NR==2{print ($2 > 3000) ? \"grown \" $2 \" MiB\" : \"not grown \" $2 \" MiB\"}'",
     r"^grown \d+ MiB$"),
    ("FalloutOS detected rpi3b", "cat /run/falloutos/device", r"^rpi3b$"),
    ("detected via the device tree", "grep DETECTED_BY /run/falloutos/device.env",
     r'FALLOUTOS_DETECTED_BY="dt:raspberrypi,3-model-b"'),
    ("profile loaded", "grep -E '^FALLOUTOS_(CONSOLE|INPUT|SERIAL)=' /run/falloutos/device.env",
     r"FALLOUTOS_CONSOLE=tty1\s+FALLOUTOS_INPUT=keyboard\s+FALLOUTOS_SERIAL=ttyS1:115200"),
    # the tty1 login runs in parallel to ours (PAM starts the user services)
    ("session up within 240 s",
     "i=0; while [ ! -s /run/falloutos/session/log ] && [ $i -lt 240 ]; do sleep 1; i=$((i+1)); done; echo waited $i s",
     r"^waited ([0-9]|[1-9][0-9]|1[0-9][0-9]|2[0-3][0-9]) s$"),
    ("autologin on tty1", "logread | grep -c 'LOGIN ON tty1 BY falloutos'", r"^[1-9]"),
    ("session started fallback shell on tty1", "cat /run/falloutos/session/log",
     r"no fallout-ui installed, shell on /dev/tty1, device rpi3b"),
    # busybox ps shows the terminal as major,minor: tty1 = 4,1
    ("session shell runs as falloutos on tty1", "ps -o user,tty,args | awk '$2==\"4,1\"'",
     r"^fallouto\s+4,1\s+/bin/sh"),
    ("XDG_RUNTIME_DIR for the session (pam_rundir)",
     "ls -ld /run/user/10000 2>&1", r"^d\S+\s+\d+\s+falloutos"),
    ("OpenRC user services started", "rc-service user.falloutos status 2>&1", r"started"),
    ("no USB gadget DHCP on the Pi", "pidof unudhcpd || echo none", r"^none$"),
    ("falloutos-device service started", "rc-service falloutos-device status", r"started"),
    ("no crashed OpenRC services", "rc-status -c 2>&1 | grep -cE 'crashed' || true", r"^0$"),
    ("build info", "cat /usr/share/falloutos/build-info", r"FALLOUTOS_DEVICE_BUILT_FOR=rpi3b"),
]


class Serial:
    def __init__(self, proc, log):
        self.p, self.log, self.buf = proc, log, b""

    def read_until(self, pattern, timeout):
        rx = re.compile(pattern.encode() if isinstance(pattern, str) else pattern)
        end = time.monotonic() + timeout
        while True:
            m = rx.search(self.buf)
            if m:
                out, self.buf = self.buf[:m.end()], self.buf[m.end():]
                return out.decode(errors="replace")
            left = end - time.monotonic()
            if left <= 0 or self.p.poll() is not None:
                raise TimeoutError("waiting for %r; last output:\n%s"
                                   % (pattern, self.buf[-800:].decode(errors="replace")))
            r, _, _ = select.select([self.p.stdout], [], [], min(left, 1))
            if r:
                chunk = os.read(self.p.stdout.fileno(), 65536)
                self.log.write(chunk)
                self.log.flush()
                self.buf += chunk

    def send(self, text):
        self.p.stdin.write(text.encode())
        self.p.stdin.flush()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--image", type=Path, default=OUT / "falloutos-rpi3b.img")
    ap.add_argument("--qemu", type=Path, default=REPO / "work/build/qemu/qemu-system-aarch64")
    ap.add_argument("--timeout", type=float, default=900, help="boot timeout (TCG is slow)")
    ap.add_argument("--card-mib", type=int, default=4096,
                    help="SD card size (power of two, larger than the image)")
    ap.add_argument("--log", type=Path, default=OUT / "qemu-console.log")
    ap.add_argument("--run", action="append", default=[],
                    help="extra shell command to run and print (debugging)")
    args = ap.parse_args()

    boot = OUT / "boot"
    # a larger card than the image, like a real SD card (sparse copy)
    card = REPO / "work/qemu-rpi3b-card.img"
    subprocess.run(["cp", "--sparse=always", str(args.image), str(card)], check=True)
    os.truncate(card, args.card_mib * 1024 * 1024)
    cmdline = (boot / "cmdline.txt").read_text().strip()
    cmd = [str(args.qemu), "-M", "raspi3b", "-display", "none", "-no-reboot",
           "-kernel", str(boot / "falloutos-Image"),
           "-dtb", str(boot / "bcm2837-rpi-3-b.dtb"),
           "-initrd", str(boot / "initramfs"),
           "-append", cmdline,
           "-drive", f"file={card},if=sd,format=raw",
           # uart0 (PL011) belongs to Bluetooth; uart1 (mini UART) = ttyS1
           "-serial", "null", "-serial", "stdio", "-monitor", "none"]
    print("==> QEMU raspi3b, image %s" % args.image)
    print("    cmdline: %s" % cmdline)
    args.log.parent.mkdir(parents=True, exist_ok=True)
    results = []
    with open(args.log, "wb") as log:
        q = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT)
        s = Serial(q, log)
        t0 = time.monotonic()
        try:
            s.read_until(r"falloutos login: ", args.timeout)
            print("    login prompt on ttyS1 after %ds" % (time.monotonic() - t0))
            s.send("falloutos\n")
            # busybox ash asks the terminal for the cursor position (ESC[6n)
            # right after the first prompt; answer like a terminal would
            prompt = s.read_until(r"falloutos:~\$ (\x1b\[6n)?", 120)
            if "\x1b[6n" in prompt:
                s.send("\x1b[24;80R")
            checks = CHECKS + [("run: " + c, c, r"") for c in args.run]
            for desc, sh, rx in checks:
                marker = "__END_%d__" % len(results)
                s.send("%s; echo %s\n" % (sh, marker))
                out = s.read_until(r"\n%s\r?\n" % marker, 120)
                # drop the echoed command line and the marker
                body = out.split("\n", 1)[1] if "\n" in out else ""
                body = body.rsplit(marker, 1)[0].replace("\r", "").strip()
                ok = re.search(rx, body, re.M) is not None
                results.append(ok)
                if desc.startswith("run: "):
                    print("---- %s\n%s" % (sh, body))
                    continue
                print("%-4s  %-40s %s" % ("ok" if ok else "FAIL", desc,
                                          body.replace("\n", " | ")[:110]))
            s.send("exit\n")
        except TimeoutError as e:
            print("FAIL  %s" % e)
            results.append(False)
        finally:
            q.kill()
            q.wait()
            card.unlink(missing_ok=True)
    print("console log: %s" % args.log)
    passed = results and all(results)
    print("PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
