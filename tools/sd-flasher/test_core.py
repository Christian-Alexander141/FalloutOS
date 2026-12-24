#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for flasher_core without udisks and without any real drive.

    python3 -I tools/sd-flasher/test_core.py
"""
import hashlib
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import flasher_core as fc  # noqa: E402

GiB = 1024 ** 3
U = "/org/freedesktop/UDisks2"


def drive(removable, bus="usb", media=True, size=0, vendor="Generic", model="SD Reader"):
    return {fc.I_DRIVE: {"Removable": removable, "MediaRemovable": removable,
                         "MediaAvailable": media, "ConnectionBus": bus, "Size": size,
                         "Vendor": vendor, "Model": model}}


def block(dev, drv, size, system=False, mounts=(), swap=False, table=None):
    ifs = {fc.I_BLOCK: {"Device": list(dev.encode()) + [0], "Drive": drv, "Size": size,
                        "HintSystem": system}}
    if mounts:
        ifs[fc.I_FS] = {"MountPoints": [list(m.encode()) + [0] for m in mounts]}
    if swap:
        ifs[fc.I_SWAP] = {"Active": True}
    if table:
        ifs[fc.I_PART] = {"Table": table}
    return ifs


def machine():
    """Like the build host: two internal disks, card readers, one card in."""
    o = {
        f"{U}/drives/nvme": drive(False, bus="", size=512 * 10 ** 9, vendor="", model="PM961"),
        f"{U}/block_devices/nvme0n1": block("/dev/nvme0n1", f"{U}/drives/nvme", 512 * 10 ** 9, system=True),
        f"{U}/block_devices/nvme0n1p2": block("/dev/nvme0n1p2", f"{U}/drives/nvme", 500 * 10 ** 9,
                                              mounts=["/"], table=f"{U}/block_devices/nvme0n1"),
        f"{U}/drives/ssd": drive(False, bus="", size=2 * 10 ** 12, model="SSD PLUS"),
        f"{U}/block_devices/sda": block("/dev/sda", f"{U}/drives/ssd", 2 * 10 ** 12, system=True),
        f"{U}/drives/empty_reader": drive(True, media=False),
        f"{U}/block_devices/sdc": block("/dev/sdc", f"{U}/drives/empty_reader", 0),
        f"{U}/drives/card": drive(True, size=32 * GiB),
        f"{U}/block_devices/sdb": block("/dev/sdb", f"{U}/drives/card", 32 * GiB),
        f"{U}/block_devices/sdb1": block("/dev/sdb1", f"{U}/drives/card", 256 * 1024 ** 2,
                                         mounts=["/media/alex/boot"], table=f"{U}/block_devices/sdb"),
    }
    return o


class Targets(unittest.TestCase):
    def test_internal_disks_never_listed(self):
        devs = [t.device for t in fc.targets_from_objects(machine())]
        self.assertEqual(devs, ["/dev/sdb"])

    def test_card_usable_with_unmount_warning(self):
        (t,) = fc.targets_from_objects(machine(), 2 * GiB)
        self.assertTrue(t.usable, t.problems)
        self.assertEqual(t.mounted[0][1:], ("/dev/sdb1", "/media/alex/boot"))
        self.assertTrue(any("ausgehängt" in w for w in t.warnings))

    def test_too_small(self):
        (t,) = fc.targets_from_objects(machine(), 64 * GiB)
        self.assertFalse(t.usable)
        self.assertIn("zu klein", t.problems[0])

    def test_removable_but_running_system_is_refused(self):
        o = machine()
        o[f"{U}/block_devices/sdb1"][fc.I_FS]["MountPoints"] = [list(b"/\0")]
        (t,) = fc.targets_from_objects(o, GiB)
        self.assertFalse(t.usable)
        self.assertIn("laufendes System", t.problems[0])

    def test_swap_and_system_hint_refused(self):
        o = machine()
        o[f"{U}/block_devices/sdb1"].update({fc.I_SWAP: {"Active": True}})
        o[f"{U}/block_devices/sdb"][fc.I_BLOCK]["HintSystem"] = True
        (t,) = fc.targets_from_objects(o, GiB)
        self.assertEqual(len(t.problems), 2)

    def test_large_drive_warns(self):
        o = machine()
        o[f"{U}/block_devices/sdb"][fc.I_BLOCK]["Size"] = 1000 * GiB
        (t,) = fc.targets_from_objects(o, GiB)
        self.assertTrue(t.usable)
        self.assertTrue(any("wirklich eine SD-Karte" in w for w in t.warnings))


class FakeUDisks:
    def __init__(self, card):
        self.card, self.calls = card, []

    def unmount(self, p):
        self.calls.append(("unmount", p))

    def open(self, target, write):
        self.calls.append(("open", write))
        return os.open(self.card, os.O_RDWR if write else os.O_RDONLY)

    def eject(self, target):
        self.calls.append(("eject",))


class Flash(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.img = d / "falloutos-rpi3b.img"
        data = os.urandom(3 * fc.CHUNK + 4096)
        self.img.write_bytes(data)
        self.sha = hashlib.sha256(data).hexdigest()
        (d / "falloutos-rpi3b.img.sha256").write_text(f"{self.sha}  falloutos-rpi3b.img\n")
        self.card = d / "card"
        self.card.write_bytes(b"\xff" * (8 * fc.CHUNK))     # old content, larger than the image
        self.target = fc.Target("/b", "/d", "/dev/sdx", 8 * fc.CHUNK,
                                mounted=[("/fs1", "/dev/sdx1", "/media/x")])

    def tearDown(self):
        self.tmp.cleanup()

    def test_image_info(self):
        im = fc.read_image(self.img)
        self.assertEqual((im.size, im.expected_sha256, im.device), (self.img.stat().st_size, self.sha, "rpi3b"))

    def test_newest_image_skips_netboot_images(self):
        with tempfile.TemporaryDirectory() as d:
            for n, (dev, build) in enumerate((("rpi3b", "pmos-sdcard"),
                                              ("apple-n71", "pmos-apple-netboot"))):
                (Path(d) / "devices" / dev).mkdir(parents=True)
                (Path(d) / "devices" / dev / "device.conf").write_text(f"DEVICE_BUILD={build}\n")
                (Path(d) / "out" / dev).mkdir(parents=True)
                img = Path(d) / "out" / dev / f"falloutos-{dev}.img"
                img.touch()
                os.utime(img, (n, n))       # the iPhone image is the newer one
            self.assertEqual(fc.newest_image(d).name, "falloutos-rpi3b.img")

    def test_flash_writes_verifies_ejects(self):
        ud = FakeUDisks(self.card)
        seen = []
        res = fc.flash(ud, fc.read_image(self.img), self.target, progress=lambda d, t, r: seen.append(d))
        self.assertEqual(res, f"{fc.human(self.img.stat().st_size)} geschrieben, geprüft, ausgeworfen")
        on_card = self.card.read_bytes()
        self.assertEqual(on_card[:self.img.stat().st_size], self.img.read_bytes())
        self.assertEqual(ud.calls, [("unmount", "/fs1"), ("open", True), ("open", False), ("eject",)])
        self.assertEqual(seen[-1], self.img.stat().st_size)

    def test_wrong_checksum_writes_nothing(self):
        (Path(self.tmp.name) / "falloutos-rpi3b.img.sha256").write_text("0" * 64 + "  x\n")
        ud = FakeUDisks(self.card)
        with self.assertRaises(ValueError):
            fc.flash(ud, fc.read_image(self.img), self.target)
        self.assertEqual(ud.calls, [])
        self.assertEqual(set(self.card.read_bytes()), {0xff})

    def test_verify_detects_corruption(self):
        ud = FakeUDisks(self.card)
        orig_open = ud.open

        def corrupting_open(target, write):
            fd = orig_open(target, write)
            if not write:          # flip one byte on the "card" before reading back
                bad = os.open(self.card, os.O_RDWR)
                os.pwrite(bad, b"\x00", 12345)
                os.close(bad)
            return fd
        ud.open = corrupting_open
        with self.assertRaises(IOError):
            fc.flash(ud, fc.read_image(self.img), self.target, eject=False)

    def test_cancel(self):
        ev = threading.Event()
        ev.set()
        with self.assertRaises(fc.Cancelled):
            fc.flash(FakeUDisks(self.card), fc.read_image(self.img), self.target, cancel=ev)


if __name__ == "__main__":
    unittest.main(verbosity=2)
