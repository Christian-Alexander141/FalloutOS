# SPDX-License-Identifier: AGPL-3.0-or-later
"""A simulated iPhone for tests and for `falloutos-iphone --simulate`.

It replaces the USB entries in /sys, the device nodes, the four boot tools,
Apple's server and the phone's NBD client. The boot sequence itself is the
real one. The fake tools are strict about the order: a phone that gets the
wrong file does not start.

This proves that our sequence is complete and reacts to faults. It says
nothing about whether a real iPhone accepts it.
"""

import fcntl
import hashlib
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path

import boot
import nbd_server as nbd

SERIAL = "CPID:{:04X} CPRV:20 CPFM:03 SCEP:01 BDID:{:02X} ECID:000123456789ABCD IBFL:1C SRTG:[iBoot-2234.0.0.2.22]"
MiB = 1024 * 1024

# One script for all four tools; works on ../sim.json next to its bin/.
FAKE_TOOL = r'''#!%s -I
import fcntl, json, sys, time
from pathlib import Path
name, args = Path(sys.argv[0]).name, sys.argv[1:]
base = Path(sys.argv[0]).resolve().parent.parent
lock = open(base / "sim.lock", "w")
def update(fn):
    fcntl.flock(lock, fcntl.LOCK_EX)
    s = json.loads((base / "sim.json").read_text())
    r = fn(s)
    (base / "sim.json").write_text(json.dumps(s))
    usb = Path(s["sysfs"]) / "1-4"
    if usb.is_dir():
        for k in ("idProduct", "serial", "devnum"):
            (usb / k).write_text(str(s[k]) + "\n")
        node = Path(s["usbdev"]) / "001" / ("%%03d" %% s["devnum"])
        node.touch()
    fcntl.flock(lock, fcntl.LOCK_UN)
    return r
state = update(lambda s: dict(s))
fault = state["fault"]
def again(s): s["devnum"] += 1
if name == "gaster":
    if args == ["pwn"]:
        print("CPID: 0x8000")
        if fault == "pwn-hang":
            time.sleep(600)
        def pwn(s):
            again(s); s["serial"] += " PWND:[checkm8]"
        for st in ("RESET", "SETUP", "SPRAY", "PATCH"):
            print("Stage:", st); time.sleep(0.02)
        update(pwn); print("Now you can boot untrusted images.")
    elif args[0] == "decrypt":
        if "PWND" not in state["serial"]: sys.exit(1)
        Path(args[2]).write_bytes(b"dec:" + Path(args[1]).read_bytes())
    elif args == ["reset"]:
        update(again)
elif name == "hBootPatcher":
    d = Path(args[1]).read_bytes()
    if args[0] != "-airs" or not d.startswith(b"dec:"): sys.exit(255)
    Path(args[2]).write_bytes(b"patched:" + d)
elif name == "ipsw":
    a = dict(zip(args, args[1:]))
    if "extract" in args:
        Path(a["-o"]).write_bytes(Path(args[-1]).read_bytes())
    else:
        extra = Path(a["--extra"]).read_bytes() if "--extra" in a else b""
        if not Path(a["--im4m"]).is_file(): sys.exit(1)
        Path(a["--output"]).write_bytes(("IMG4" + a["--type"]).encode() + Path(a["--input"]).read_bytes() + extra)
elif name == "irecovery":                      # like the real one: always exit 0
    if "-v" not in args: sys.exit("simulation: -v missing")
    if args[-2] == "-f":
        d = Path(args[-1]).read_bytes(); what = d[4:8].decode(); d = d[8:]
    else:
        what = args[-1]
    order = ["ibss", "ibec", "rdtr", "devicetree", "rtsc", "firmware", "rkrn", "bootx"]
    print("Attempting to connect...\n[=====     ] 50.0%%\r[==========] 100.0%%")
    if fault == "send-" + what:
        print("Unable to upload data to device"); sys.exit(0)
    def receive(s):
        good = s["got"] == order[:len(s["got"])] and order[len(s["got"])] == what
        if what in ("ibss", "ibec"):
            good = good and "PWND" in s["serial"] and d.startswith(b"patched:dec:")
        if not good:
            s["got"].append("WRONG:" + what); return False
        s["got"].append(what)
        if what in ("ibss", "ibec") and fault != "stuck-" + what:
            again(s)
            if what == "ibec": s["idProduct"] = "1281"
        return True
    ok = update(receive)
    # the real tool often reports an error here although the phone started it
    print("Command completed successfully" if ok and what not in ("ibss", "bootx") else "Unable to get device status")
'''


class SimPhone:
    """fault: "" or one of the names used in FAKE_TOOL and _phone_side."""

    def __init__(self, cpid=0x8000, bdid=0x04, fault="", speed=20.0):
        self.tmp = tempfile.TemporaryDirectory(prefix="falloutos-sim-")
        self.base = b = Path(self.tmp.name)
        self.cpid, self.bdid, self.fault = cpid, bdid, fault
        self.stop_event = threading.Event()
        self.thread = None
        self.client = None
        for d in ("sysfs", "usbdev/001", "tools/bin", "tools/share/im4m", "data", "cache"):
            (b / d).mkdir(parents=True)
        for t in boot.TOOLS:
            p = b / "tools/bin" / t
            p.write_text(FAKE_TOOL % sys.executable)
            p.chmod(0o755)
        for c in ("0x8000", "0x8003"):
            (b / "tools/share/im4m" / f"{c}.im4m").write_bytes(b"im4m" + c.encode())
        (b / "tools/share/empty_trustcache.bin").write_bytes(b"trust")
        dev = b / "out/apple-n71"
        dev.mkdir(parents=True)
        for name, data in (("falloutos-apple-n71.img", bytes(range(256)) * (4 * MiB // 256) + bytes(4 * MiB)),
                           ("m1n1-linux.macho", b"kernel" * 1000), ("monitor-stub.macho", b"stub")):
            (dev / name).write_bytes(data)
            (dev / f"{name}.sha256").write_text(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
        firmware = {}
        for model in ("n71ap", "n71map"):       # already "downloaded"
            d = b / "cache/apple" / model
            d.mkdir(parents=True)
            files = {}
            for n in ("iBSS", "iBEC", "DeviceTree"):
                data = f"{model}-{n}".encode()
                (d / f"{n}.im4p").write_bytes(data)
                files[n] = [n, hashlib.sha256(data).hexdigest()]
            firmware[model] = {"url": "http://127.0.0.1:9/unused", "files": files}
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.env = boot.Env(tools=b / "tools", out=b / "out", data=b / "data", cache=b / "cache",
                            sysfs=b / "sysfs", usbdev=b / "usbdev", firmware=firmware,
                            nbd=("127.0.0.1", port, "127.0.0.1"), speed=speed, simulated=True)
        self.state = {"sysfs": str(b / "sysfs"), "usbdev": str(b / "usbdev"), "fault": fault,
                      "idProduct": "12a8", "serial": "0" * 40, "devnum": 10, "got": []}
        self._save(self.state)

    # --- USB bus --------------------------------------------------------------------

    def _save(self, s):
        (self.base / "tools/sim.json").write_text(json.dumps(s))

    def _locked(self, fn):
        with open(self.base / "tools/sim.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            s = json.loads((self.base / "tools/sim.json").read_text())
            fn(s)
            self._save(s)
            return s

    def _plug(self, vid, pid, serial, manufacturer="Apple Inc."):
        self.unplug()

        def upd(s):
            s["devnum"] += 1
            s["idProduct"], s["serial"] = pid, serial
        s = self._locked(upd)
        node = self.base / "usbdev/001" / f"{s['devnum']:03d}"
        node.touch()
        if self.fault == "no-access":
            node.chmod(0o444)
        # like the kernel: the entry appears complete, not file by file
        new = self.base / "sysfs-new"
        new.mkdir()
        for k, v in dict(idVendor=vid, idProduct=pid, serial=serial, manufacturer=manufacturer,
                         busnum=1, devnum=s["devnum"]).items():
            (new / k).write_text(f"{v}\n")
        new.rename(self.base / "sysfs/1-4")

    def unplug(self):
        d = self.base / "sysfs/1-4"
        if d.is_dir():
            old = self.base / "sysfs-old"
            d.rename(old)
            for f in old.iterdir():
                f.unlink()
            old.rmdir()

    def normal(self):
        self._plug("05ac", "12a8", "0" * 40)

    def dfu(self):
        self._locked(lambda s: s.update(got=[]))
        self._plug("05ac", "1227", SERIAL.format(self.cpid, self.bdid))
        if not self.thread:
            self.thread = threading.Thread(target=self._phone_side, daemon=True)
            self.thread.start()

    @property
    def got(self):
        return self._locked(lambda s: None)["got"]

    # --- what the phone does by itself ----------------------------------------------

    def _pause(self, seconds):
        return self.stop_event.wait(seconds / self.env.speed)

    def _phone_side(self):
        while "bootx" not in self.got:
            if self.stop_event.wait(0.02):
                return
        self.unplug()
        self._pause(2)
        if self.fault == "ios":
            return self.normal()
        if self.fault == "no-linux":
            return
        self._plug("18d1", "d001", "postmarketOS", "Apple")
        if self.fault == "no-connect":
            return
        host, port, _ = self.env.nbd
        while not self.stop_event.is_set():
            try:
                s = socket.create_connection((host, port), timeout=5)
                break
            except OSError:
                time.sleep(0.02)
        else:
            return
        self.client = s
        try:
            nbd.recv_exact(s, 18)
            s.sendall(struct.pack(">IQII", 1, nbd.IHAVEOPT, nbd.OPT_EXPORT_NAME, 0))
            nbd.recv_exact(s, 134)
            if self.fault == "drop":
                s.close()
                return
            for i in range(4):
                s.sendall(struct.pack(">IHHQQI", nbd.REQUEST, 0, nbd.CMD_READ, i, i * MiB, MiB))
                nbd.recv_exact(s, 16 + MiB)
                self._pause(1)
            s.sendall(struct.pack(">IHHQQI", nbd.REQUEST, 0, nbd.CMD_WRITE, 9, 5 * MiB, 4) + b"boot")
            nbd.recv_exact(s, 16)
        except (OSError, nbd.Disconnected):
            pass

    def power_off(self):
        self.unplug()
        if self.client:
            self.client.close()

    def close(self):
        self.stop_event.set()
        if self.client:
            self.client.close()
        if self.thread:
            self.thread.join(10)
        self.tmp.cleanup()
