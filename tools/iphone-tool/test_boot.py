#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the boot sequence with a simulated iPhone (simphone.py).

    python3 -I tools/iphone-tool/test_boot.py                      all, in parallel
    python3 -I tools/iphone-tool/test_boot.py Boot.test_firewall   one, in this process
"""
import concurrent.futures
import http.server
import io
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import iphone_core as ic  # noqa: E402  (also adds sd-flasher to the path)
import boot  # noqa: E402
from simphone import MiB, SimPhone  # noqa: E402

END = ("ended", "failed", "cancelled")
ORDER = ["ibss", "ibec", "rdtr", "devicetree", "rtsc", "firmware", "rkrn", "bootx"]


class Boot(unittest.TestCase):
    def phone(self, **kw):
        # 40 times faster than real time: a wait of 60 s takes 1.5 s
        sim = SimPhone(**{"speed": 40.0, **kw})
        self.addCleanup(sim.close)
        return sim

    def start(self, sim):
        self.events = []
        self.session = boot.BootSession(sim.env, lambda *e: self.events.append(e))
        t = threading.Thread(target=self.session.run, daemon=True)
        t.start()
        self.addCleanup(t.join, 20)
        self.addCleanup(self.session.cancel)
        return t

    def until(self, test, timeout=20):
        end = time.monotonic() + timeout
        while True:
            for e in list(self.events):
                if test(e):
                    return e
            self.assertLess(time.monotonic(), end, f"events: {self.events[-15:]}")
            time.sleep(0.01)

    def ending(self):
        return self.until(lambda e: e[0] in END)

    def failure(self, sim, step):
        self.start(sim)
        sim.dfu()
        e = self.ending()
        self.assertEqual(e[0], "failed", e)
        self.assertIn(("step", step, "failed"), self.events)
        self.assertNotIn(("running",), self.events)
        self.assertNotIn("Unerwartet", e[1])
        return e[1]

    # --- success --------------------------------------------------------------------

    def test_complete_boot(self):
        for cpid in (0x8000, 0x8003):
            sim = self.phone(cpid=cpid)
            image = sim.env.image("apple-n71").read_bytes()
            self.start(sim)
            sim.normal()
            self.until(lambda e: e == ("step", "dfu", "active"))
            sim.dfu()
            self.until(lambda e: e == ("running",))
            self.assertEqual(sim.got, ORDER)
            for name, _ in boot.STEPS:
                self.assertIn(("step", name, "done"), self.events)
            sim.power_off()
            self.assertEqual(self.ending()[0], "ended")
            copy = (sim.env.data / "apple-n71/system.img").read_bytes()
            self.assertEqual(copy, image[:5 * MiB] + b"boot" + image[5 * MiB + 4:])
            self.assertEqual(sim.env.image("apple-n71").read_bytes(), image)   # untouched

    def test_second_boot_reuses_files_and_keeps_data(self):
        sim = self.phone()
        t = self.start(sim)
        sim.dfu()
        self.until(lambda e: e == ("running",))
        sim.power_off()
        self.ending()
        t.join(10)
        first = [e[1] for e in self.events if e[0] == "log"]
        self.assertTrue(any("gaster decrypt " in x for x in first))
        sim.thread = None
        t = self.start(sim)
        sim.dfu()
        self.until(lambda e: e == ("running",))
        self.assertFalse(any(e[0] == "log" and "gaster decrypt " in e[1] for e in self.events))
        self.assertEqual(sim.got, ORDER)

    def test_log_does_not_identify_the_phone(self):
        s = boot.BootSession(self.phone().env, lambda *e: logged.append(e))
        logged = []
        s.log("opened CPID:8000 BDID:04 ECID:000123456789ABCD SRNM:[F2LXX] IMEI:[3512]")
        s.log("ECID: 0x000123456789abcd")
        text = str(logged)
        self.assertIn("CPID:8000", text)
        self.assertIsNone(re.search("123456789|F2LXX|3512", text))

    # --- faults ----------------------------------------------------------------------

    def test_wrong_models(self):
        for cpid, bdid, words in ((0x8950, 0x00, "32-Bit"), (0x8003, 0x02, "iPhone SE"),
                                  (0x8960, 0x00, "noch nicht eingebaut")):
            sim = self.phone(cpid=cpid, bdid=bdid)
            self.assertIn(words, self.failure(sim, "dfu"))
            self.assertEqual(sim.got, [])
            self.assertFalse(any(e[0] == "log" and "gaster" in e[1] for e in self.events))

    def test_no_usb_access(self):
        if os.getuid() == 0:
            self.skipTest("root may access everything")
        self.failure(self.phone(fault="no-access"), "dfu")
        self.assertEqual(self.ending()[2], "access")

    def test_exploit_hangs(self):
        self.failure(self.phone(fault="pwn-hang"), "exploit")

    def test_phone_does_not_come_back(self):
        for f in ("stuck-ibss", "stuck-ibec"):
            self.failure(self.phone(fault=f), "loader")
            self.assertTrue(any(e[0] == "hint" and "Kabel" in e[1] for e in self.events))

    def test_replugging_helps(self):
        sim = self.phone(fault="stuck-ibss")
        self.start(sim)
        sim.dfu()
        self.until(lambda e: e[0] == "hint" and "Kabel" in e[1])
        serial = sim._locked(lambda s: None)["serial"]
        sim._plug("05ac", "1227", serial)              # the user replugs the cable
        self.until(lambda e: e == ("running",))

    def test_upload_errors_are_noticed(self):
        # irecovery exits with 0 in all these cases
        for what in ("rdtr", "devicetree", "rtsc", "firmware", "rkrn"):
            self.failure(self.phone(fault="send-" + what), "kernel")

    def test_phone_boots_ios(self):
        self.assertIn("iOS", self.failure(self.phone(fault="ios"), "connect"))

    def test_linux_silent(self):
        self.assertIn("meldet sich nicht", self.failure(self.phone(fault="no-linux"), "connect"))

    def test_firewall(self):
        self.assertIn("ufw", self.failure(self.phone(fault="no-connect"), "connect"))

    def test_no_address(self):
        sim = self.phone()
        sim.env.nbd = ("192.0.2.1", 9999, "192.0.2.2")  # TEST-NET, never on this PC
        self.assertIn("DHCP", self.failure(sim, "connect"))

    def test_connection_lost_while_loading(self):
        self.assertIn("abgerissen", self.failure(self.phone(fault="drop"), "system"))

    def test_missing_tool_and_image(self):
        sim = self.phone()
        (sim.env.tools / "bin/gaster").unlink()
        self.assertIn("gaster", self.failure(sim, "prepare"))
        sim = self.phone()
        sim.env.image("apple-n71").unlink()
        self.assertIn("scripts/build.sh", self.failure(sim, "files"))

    def test_damaged_payload(self):
        sim = self.phone()
        with open(sim.env.out / "apple-n71/m1n1-linux.macho", "ab") as f:
            f.write(b"x")
        self.assertIn("beschädigt", self.failure(sim, "files"))

    def test_no_internet(self):
        sim = self.phone()
        (sim.env.cache / "apple/n71ap/iBSS.im4p").unlink()
        self.assertIn("Internet", self.failure(sim, "files"))

    def test_outdated_copy_is_not_overwritten(self):
        sim = self.phone()
        copy = sim.env.system_copy("apple-n71")
        copy.create()
        copy.path.write_bytes(b"user data")
        copy.origin.write_text("0" * 64 + "\n")
        self.failure(sim, "files")
        self.assertEqual(self.ending()[2], "outdated")
        self.assertEqual(copy.path.read_bytes(), b"user data")

    def test_two_phones(self):
        sim = self.phone()
        other = sim.env.sysfs / "1-5"
        other.mkdir()
        (other / "idVendor").write_text("05ac\n")
        (other / "idProduct").write_text("1227\n")
        self.assertIn("mehrere", self.failure(sim, "dfu"))

    def test_cancel_everywhere(self):
        for step in ("dfu", "files", "exploit", "loader", "kernel", "connect", "system"):
            sim = self.phone(speed=10.0, fault="pwn-hang" if step == "exploit" else "")
            t = self.start(sim)
            if step != "dfu":
                sim.dfu()
            self.until(lambda e: e == ("step", step, "active"))
            self.session.cancel()
            self.assertEqual(self.ending(), ("cancelled",))
            t.join(5)
            self.assertFalse(t.is_alive(), step)


class Download(unittest.TestCase):
    """fetch_firmware against a local server with range requests."""

    def setUp(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("big", os.urandom(3 * MiB))
            z.writestr("dir/iBSS", b"loader")
        data = buf.getvalue()
        self.sent = sent = [0]
        self.resets = resets = [0]            # drop this many connections

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()

            def do_GET(self):
                if resets[0]:
                    resets[0] -= 1
                    self.close_connection = True
                    return                       # no answer at all
                a, b = map(int, re.match(r"bytes=(\d+)-(\d+)$", self.headers["Range"]).groups())
                self.send_response(206)
                self.send_header("Content-Length", str(b - a + 1))
                self.end_headers()
                self.wfile.write(data[a:b + 1])
                sent[0] += b - a + 1

            def log_message(self, *_):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name) / "fw"

    def pins(self, sha):
        return {"url": f"http://127.0.0.1:{self.srv.server_port}/x.ipsw",
                "files": {"iBSS": ["dir/iBSS", sha]}}

    def test_only_the_needed_part(self):
        pins = self.pins(boot.sha256(b"loader"))
        self.assertEqual(boot.fetch_firmware(pins, self.dest)["iBSS"].read_bytes(), b"loader")
        self.assertLess(self.sent[0], 1 * MiB)
        self.sent[0] = 0
        boot.fetch_firmware(pins, self.dest)               # cached
        self.assertEqual(self.sent[0], 0)
        (self.dest / "iBSS.im4p").write_bytes(b"damaged")  # noticed and repaired
        self.assertEqual(boot.fetch_firmware(pins, self.dest)["iBSS"].read_bytes(), b"loader")

    def test_dropped_connections_are_retried(self):
        self.resets[0] = 2
        pins = self.pins(boot.sha256(b"loader"))
        self.assertEqual(boot.fetch_firmware(pins, self.dest)["iBSS"].read_bytes(), b"loader")
        self.resets[0] = 99
        (self.dest / "iBSS.im4p").unlink()
        with self.assertRaises((OSError, zipfile.BadZipFile)):
            boot.fetch_firmware(pins, self.dest)

    def test_wrong_checksum_is_not_kept(self):
        with self.assertRaises(ValueError):
            boot.fetch_firmware(self.pins("0" * 64), self.dest)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_real_pins_are_complete(self):
        fw = boot.default_firmware()
        for (cpid, _), (model, _, device) in ic.BOARDS.items():
            if device in boot.IBOOT_DEVICES:
                self.assertEqual(set(fw[model]["files"]), {"iBSS", "iBEC", "DeviceTree"})
                self.assertTrue(fw[model]["url"].startswith("https://updates.cdn-apple.com/"))


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"), "no display")
class Gui(unittest.TestCase):
    """Clicks through the invisible window, see run_selftest() there."""

    def click(self, fault):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([str(HERE / "falloutos-iphone"), "--selftest", f"{d}/x.png",
                                "--fault", fault], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_boot_and_switch_off(self):
        self.click("")

    def test_disconnect(self):
        self.click("stop")

    def test_failure(self):
        self.click("pwn-hang")


def run_parallel():
    """Every test has its own simulated phone and mostly waits, so run each
    one in its own process, a few at a time."""
    names = [t.id().split(".", 1)[1] for suite in unittest.defaultTestLoader.loadTestsFromModule(
        sys.modules["__main__"]) for t in suite]

    def run(name):
        r = subprocess.run([sys.executable, "-I", __file__, name], capture_output=True, text=True,
                           timeout=100)
        return name, r.returncode, r.stderr
    failed = 0
    with concurrent.futures.ThreadPoolExecutor(min(6, os.cpu_count() or 1)) as pool:
        for name, rc, err in pool.map(run, names):
            print(("ok    " if rc == 0 else "FAIL  ") + name)
            if rc:
                failed += 1
                print(err)
    print(f"{len(names) - failed} of {len(names)} tests passed")
    return 1 if failed or not names else 0


if __name__ == "__main__":
    if len(sys.argv) > 1:
        unittest.main()
    sys.exit(run_parallel())
