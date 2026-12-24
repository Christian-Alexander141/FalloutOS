#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the iPhone tool without a phone.

    python3 -I tools/iphone-tool/test_iphone.py
"""
import hashlib
import os
import random
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
import iphone_core as ic  # noqa: E402
import nbd_server as nbd  # noqa: E402

MiB = 1024 ** 2
SERIAL = "CPID:{} CPRV:20 CPFM:03 SCEP:01 BDID:{} ECID:000123456789ABCD IBFL:1C SRTG:[iBoot-2234.0.0.2.22]"


class Detection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.add("usb1", "1d6b", "0002")
        (self.root / "1-4:1.0").mkdir()             # interface: no idVendor

    def add(self, name, vid, pid, **attrs):
        d = self.root / name
        d.mkdir()
        for k, v in dict(idVendor=vid, idProduct=pid, **attrs).items():
            (d / k).write_text(v + "\n")

    def one(self):
        phones = ic.find_phones(self.root)
        self.assertEqual(len(phones), 1)
        return phones[0]

    def dfu(self, cpid, bdid, extra=""):
        self.add("1-4", "05ac", "1227", serial=SERIAL.format(cpid, bdid) + extra)
        return self.one()

    def test_nothing(self):
        self.assertEqual(ic.find_phones(self.root), [])
        self.assertEqual(ic.find_phones(self.root / "missing"), [])

    def test_supported(self):
        for cpid, bdid, device in (("8960", "00", "apple-n51"), ("8960", "02", "apple-n51"),
                                   ("8000", "04", "apple-n71"), ("8003", "04", "apple-n71")):
            p = self.dfu(cpid, bdid)
            self.assertEqual((p.mode, p.device, p.problem, p.pwned), (ic.DFU, device, None, False))
            shutil.rmtree(self.root / "1-4")

    def test_same_chip_other_model_refused(self):
        for cpid, bdid in (("8003", "02"), ("8000", "02"), ("8000", "06"), ("8960", "10")):
            p = self.dfu(cpid, bdid)
            self.assertIsNone(p.device)
            self.assertTrue(p.problem)
            shutil.rmtree(self.root / "1-4")

    def test_iphone5_refused_with_reason(self):
        p = self.dfu("8950", "02")
        self.assertIsNone(p.device)
        self.assertIn("32-Bit", p.problem)

    def test_pwned_and_no_ecid(self):
        p = self.dfu("8000", "04", " PWND:[checkm8]")
        self.assertTrue(p.pwned)
        self.assertNotIn("123456789", repr(p).upper())

    def test_modes(self):
        self.add("1-1", "05ac", "12a8", serial="secret-udid")
        self.add("1-2", "05ac", "1281", serial=SERIAL.format("8000", "04"))
        self.add("1-3", "05ac", "4141")
        self.add("1-5", "18d1", "d001", manufacturer="Apple")
        self.add("1-6", "18d1", "d001", manufacturer="Google")     # an Android phone
        self.add("1-7", "05ac", "024f")                            # an Apple keyboard
        phones = ic.find_phones(self.root)
        self.assertEqual([p.mode for p in phones], [ic.NORMAL, ic.RECOVERY, ic.PONGO, ic.LINUX])
        self.assertFalse(phones[0].known)
        self.assertIsNone(phones[0].problem)       # unknown is not unsupported
        self.assertNotIn("secret", repr(phones))


class Copy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.img = self.dir / "falloutos-apple-n71.img"
        self.write(b"one")

    def write(self, head):
        data = head.ljust(8 * MiB, b"\0")
        self.img.write_bytes(data)
        self.sha = hashlib.sha256(data).hexdigest()
        Path(f"{self.img}.sha256").write_text(f"{self.sha}  {self.img.name}\n")

    def test_states(self):
        c = ic.SystemCopy(self.img, "apple-n71", self.dir / "data")
        self.assertEqual(c.state, "missing")
        c.create()
        self.assertEqual(c.state, "current")
        self.assertLess(c.path.stat().st_blocks * 512, MiB)        # sparse
        with open(c.path, "r+b") as f:                             # the user works with it
            f.write(b"changed")
        self.assertEqual(c.state, "current")
        self.assertEqual(ic.sha256_file(self.img), self.sha)       # the build is untouched
        self.write(b"two")
        c = ic.SystemCopy(self.img, "apple-n71", self.dir / "data")
        self.assertEqual(c.state, "outdated")
        c.create()
        self.assertEqual((c.state, ic.sha256_file(c.path)), ("current", self.sha))

    def test_damaged_image_keeps_old_copy(self):
        c = ic.SystemCopy(self.img, "apple-n71", self.dir / "data")
        c.create()
        before = ic.sha256_file(c.path)
        with open(self.img, "r+b") as f:
            f.write(b"broken")
        with self.assertRaises(ValueError):
            c.create()
        self.assertEqual(ic.sha256_file(c.path), before)


class Client:
    """Minimal NBD client that behaves like busybox nbd-client."""

    def __init__(self, port):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=10)
        try:
            self._handshake()
        except BaseException:
            self.s.close()
            raise

    def _handshake(self):
        magic, opt, flags = struct.unpack(">8sQH", nbd.recv_exact(self.s, 18))
        assert (magic, opt) == (b"NBDMAGIC", nbd.IHAVEOPT)
        self.s.sendall(struct.pack(">IQII", 1, nbd.IHAVEOPT, nbd.OPT_EXPORT_NAME, 0))
        self.size, self.flags = struct.unpack(">QH", nbd.recv_exact(self.s, 10))
        assert nbd.recv_exact(self.s, 124) == bytes(124)

    def request(self, cmd, offset=0, length=0, data=b"", flags=0):
        self.s.sendall(struct.pack(">IHHQQI", nbd.REQUEST, flags, cmd, 42, offset, length) + data)
        magic, err, handle = struct.unpack(">IIQ", nbd.recv_exact(self.s, 16))
        assert (magic, handle) == (nbd.REPLY, 42)
        return err, bytes(nbd.recv_exact(self.s, length)) if cmd == nbd.CMD_READ and not err else b""

    def disconnect(self):
        self.s.sendall(struct.pack(">IHHQQI", nbd.REQUEST, 0, nbd.CMD_DISC, 0, 0, 0))
        self.s.close()


class Nbd(unittest.TestCase):
    SIZE = 16 * MiB

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "disk.img"
        self.data = random.Random(1).randbytes(self.SIZE)
        self.path.write_bytes(self.data)
        self.events = []

    def serve(self, **kw):
        kw = {"host": "127.0.0.1", "port": 0, "peer": "127.0.0.1", **kw}
        s = nbd.NbdServer(self.path, on_event=lambda n, d: self.events.append((n, d)), **kw)
        self.addCleanup(s.stop)
        self.assertTrue(s.start())
        return s

    def client(self, server):
        c = Client(server.port)
        self.addCleanup(c.s.close)
        return c

    def wait(self, event, timeout=10):
        end = time.monotonic() + timeout
        while event not in self.events:
            self.assertLess(time.monotonic(), end, f"no {event} in {self.events}")
            time.sleep(0.01)

    def test_read_write_flush(self):
        s = self.serve()
        c = self.client(s)
        self.assertEqual(c.size, self.SIZE)
        self.assertEqual(c.request(nbd.CMD_READ, 12345, 100000), (0, self.data[12345:112345]))
        self.assertEqual(c.request(nbd.CMD_WRITE, 512, 5, b"hello", nbd.CMD_FLAG_FUA)[0], 0)
        self.assertEqual(c.request(nbd.CMD_FLUSH)[0], 0)
        self.assertEqual(self.path.read_bytes()[510:519], self.data[510:512] + b"hello" + self.data[517:519])
        c.disconnect()
        self.wait(("disconnected", True))

    def test_out_of_range(self):
        c = self.client(self.serve())
        self.assertNotEqual(c.request(nbd.CMD_READ, self.SIZE - 10, 11)[0], 0)
        self.assertNotEqual(c.request(nbd.CMD_WRITE, self.SIZE - 2, 3, b"abc")[0], 0)
        self.assertNotEqual(c.request(nbd.CMD_READ, 2 ** 64 - 1, 1)[0], 0)
        self.assertNotEqual(c.request(99)[0], 0)
        self.assertEqual(c.request(nbd.CMD_READ, self.SIZE - 10, 10), (0, self.data[-10:]))
        self.assertEqual(self.path.read_bytes(), self.data)

    def test_oversized_request_disconnects(self):
        c = self.client(self.serve())
        with self.assertRaises((nbd.Disconnected, ConnectionError)):
            c.request(nbd.CMD_READ, 0, nbd.MAX_REQUEST + 1)

    def test_read_only(self):
        c = self.client(self.serve(read_only=True))
        self.assertTrue(c.flags & nbd.T_READ_ONLY)
        self.assertNotEqual(c.request(nbd.CMD_WRITE, 0, 3, b"abc")[0], 0)
        self.assertEqual(self.path.read_bytes(), self.data)

    def test_cable_pulled_and_reconnect(self):
        s = self.serve()
        c = self.client(s)
        # half a write request, then the connection dies
        c.s.sendall(struct.pack(">IHHQQI", nbd.REQUEST, 0, nbd.CMD_WRITE, 1, 0, 1000) + b"x" * 10)
        c.s.close()
        self.wait(("disconnected", False))
        self.assertEqual(self.path.read_bytes(), self.data)        # nothing half written
        old = self.client(s)                                       # stays open: phone crashed
        new = self.client(s)
        self.assertEqual(new.request(nbd.CMD_READ, 0, 10), (0, self.data[:10]))
        old.s.close()

    def test_wrong_peer_dropped(self):
        s = self.serve(peer="172.16.42.1")
        with self.assertRaises((nbd.Disconnected, ConnectionError)):
            self.client(s)
        self.assertEqual(self.events, [])

    def test_waits_for_usb_network(self):
        s = nbd.NbdServer(self.path, host="192.0.2.1")             # TEST-NET, never local
        self.addCleanup(s.stop)
        self.assertFalse(s.start())

    def test_second_server_refused(self):
        self.serve()
        with self.assertRaises(BlockingIOError):
            nbd.NbdServer(self.path)

    def test_stop_while_connected(self):
        s = self.serve()
        self.client(s)
        self.wait(("connected", None))
        t = threading.Thread(target=s.stop)
        t.start()
        t.join(10)
        self.assertFalse(t.is_alive())

    @unittest.skipUnless(shutil.which("qemu-img") and shutil.which("qemu-io"), "qemu-utils missing")
    def test_qemu_tools(self):
        url = f"nbd://127.0.0.1:{self.serve().port}/"
        out = Path(self.tmp.name) / "copy.img"
        subprocess.run(["qemu-img", "convert", "-f", "raw", "-O", "raw", url, str(out)],
                       check=True, timeout=60, capture_output=True)
        self.assertEqual(out.read_bytes(), self.data)
        r = subprocess.run(["qemu-io", "-f", "raw", "-c", "write -P 0x5a 1M 2M", "-c", "flush",
                            "-c", "read -P 0x5a 1M 2M", url],
                           check=True, timeout=60, capture_output=True, text=True)
        self.assertNotIn("fail", r.stdout.lower())
        want = self.data[:MiB] + b"\x5a" * (2 * MiB) + self.data[3 * MiB:]
        self.assertEqual(self.path.read_bytes(), want)

    def test_phone_client(self):
        """The nbd-client of our own image. Without /dev/nbd0 it can only do
        the handshake; the kernel side needs a real phone."""
        qemu = REPO / "work/build/qemu-user/qemu-aarch64"
        root = REPO / "work/rootfs/apple-n71"
        if not qemu.exists() or not (root / "usr/bin/busybox").exists():
            self.skipTest("build apple-n71 first")
        s = self.serve()
        dev = Path(self.tmp.name) / "nbd0"
        dev.touch()
        subprocess.run([str(qemu), "-L", str(root), str(root / "usr/bin/busybox"), "nbd-client",
                        "127.0.0.1", str(s.port), str(dev), "-b", "512"],
                       timeout=30, capture_output=True, env={"PATH": os.defpath})
        self.wait(("connected", None))


if __name__ == "__main__":
    unittest.main()
