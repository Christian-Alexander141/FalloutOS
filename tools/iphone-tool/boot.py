# SPDX-License-Identifier: AGPL-3.0-or-later
"""Boot FalloutOS on an iPhone 6s over the Lightning cable. No GUI code here.

The iBoot method of HoolockLinux/remote_boot, as a sequence with checks:

    DFU mode -> gaster (checkm8) -> patched iBSS -> patched iBEC
    -> device tree, empty trust cache, m1n1 + Linux -> bootx
    -> the phone's initramfs connects to our NBD server

Everything is loaded into the phone's RAM. Nothing here writes to its
internal storage; after switching off, iOS starts as before.

irecovery always exits with 0, even if sending failed. Its verbose output and
the phone's behaviour on the USB bus are therefore checked instead.
"""

import hashlib
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import iphone_core as ic
from flasher_core import Cancelled
from nbd_server import HOST, PHONE, PORT, NbdServer

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent

STEPS = [
    ("prepare", "Werkzeuge prüfen"),
    ("dfu", "iPhone in den DFU-Modus bringen"),
    ("files", "Startdateien bereitstellen"),
    ("exploit", "Startsperre umgehen"),
    ("loader", "Bootloader senden"),
    ("kernel", "Kernel senden"),
    ("connect", "Verbindung aufbauen"),
    ("system", "System laden"),
]

# Button sequence for phones with a home button (5s, 6s)
DFU_PHASES = [
    (4, "Bereit machen", "Finger auf die Seitentaste (Power) und die Home-Taste legen."),
    (8, "Power + Home halten", "Beide Tasten drücken und gedrückt halten."),
    (10, "Nur Home halten", "Power loslassen. Home weiter gedrückt halten."),
]

TOOLS = ("gaster", "hBootPatcher", "irecovery", "ipsw")
IBOOT_DEVICES = ("apple-n71",)
RETRY_DFU = "Bringe das iPhone neu in den DFU-Modus und klicke noch einmal auf „Starten“."
FORCE_RESTART = "Power und Home etwa 10 Sekunden gedrückt halten startet das iPhone neu."


class BootError(Exception):
    """A problem in words for the user, including what to do next."""

    def __init__(self, text, code=""):
        super().__init__(text)
        self.code = code


def default_cache():
    return Path(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")) / "falloutos"


def default_firmware():
    return json.loads((HERE / "firmware.json").read_text())


@dataclass
class Env:
    """All outside connections, so that a simulated phone can replace them."""
    tools: Path = REPO / "work/tools/apple"
    out: Path = REPO / "out"
    data: Path = field(default_factory=ic.data_dir)
    cache: Path = field(default_factory=default_cache)
    sysfs: Path = ic.SYSFS_USB
    usbdev: Path = Path("/dev/bus/usb")
    firmware: dict = field(default_factory=default_firmware)
    nbd: tuple = (HOST, PORT, PHONE)
    speed: float = 1.0             # > 1 shortens all waiting times (tests)
    simulated: bool = False

    def phones(self):
        return ic.find_phones(self.sysfs)

    def can_access(self, phone):
        node = self.usbdev / f"{phone.busnum:03d}" / f"{phone.devnum:03d}"
        return os.access(node, os.R_OK | os.W_OK)

    def image(self, device):
        return self.out / device / f"falloutos-{device}.img"

    def system_copy(self, device):
        return ic.SystemCopy(self.image(device), device, self.data)


# --- Apple's boot files ---------------------------------------------------------

class HttpFile(io.RawIOBase):
    """Read-only seekable file over HTTP range requests: takes single files
    out of an IPSW of several gigabytes. Apple's servers now and then reset a
    connection, so every request gets several attempts."""

    PAUSES = (0.5, 1, 2)

    def __init__(self, url):
        self.url, self.pos = url, 0
        self.size = self.request(lambda r: int(r.headers["Content-Length"]), method="HEAD")

    def request(self, handle, **kw):
        for pause in (*self.PAUSES, None):
            try:
                with urllib.request.urlopen(urllib.request.Request(self.url, **kw), timeout=20) as r:
                    return handle(r)
            except (OSError, http.client.HTTPException) as e:
                refused = isinstance(e, urllib.error.HTTPError) and e.code < 500
                if pause is None or refused:
                    raise OSError(f"{type(e).__name__}: {e}") from e
                time.sleep(pause)

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=os.SEEK_SET):
        self.pos = {os.SEEK_SET: 0, os.SEEK_CUR: self.pos, os.SEEK_END: self.size}[whence] + offset
        return self.pos

    def readinto(self, buf):
        if self.pos >= self.size or not len(buf):
            return 0
        end = min(self.pos + len(buf), self.size) - 1

        def body(r):
            if r.status != 206:              # would be the whole IPSW
                raise OSError("server ignores range requests")
            data = r.read()
            if len(data) != end - self.pos + 1:
                raise OSError("incomplete answer")
            return data
        data = self.request(body, headers={"Range": f"bytes={self.pos}-{end}"})
        buf[:len(data)] = data
        self.pos += len(data)
        return len(data)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def fetch_firmware(pins, dest):
    """Download the pinned files that are missing in dest. Returns their paths."""
    dest.mkdir(parents=True, exist_ok=True)
    paths = {name: dest / f"{name}.im4p" for name in pins["files"]}
    todo = [n for n, p in paths.items()
            if not p.is_file() or sha256(p.read_bytes()) != pins["files"][n][1]]
    if todo:
        with zipfile.ZipFile(io.BufferedReader(HttpFile(pins["url"]), 256 * 1024)) as z:
            for name in todo:
                member, want = pins["files"][name]
                data = z.read(member)
                if sha256(data) != want:
                    raise ValueError(f"{member}: Prüfsumme stimmt nicht")
                part = paths[name].with_suffix(".part")
                part.write_bytes(data)
                os.replace(part, paths[name])
    return paths


# --- boot sequence -----------------------------------------------------------------

class BootSession:
    """run() does the whole sequence in the calling thread and then serves the
    phone until cancel() is called or the connection ends.

    emit(kind, *args) reports progress from that thread:
      step(id, state)   state: "active", "done", "failed"
      message(text)     what is happening / what the user has to do
      hint(text)        extra help while waiting, "" clears it
      log(line)         technical log
      running()         FalloutOS has mounted its file system
    and exactly one of these at the end:
      ended(text), failed(text, code), cancelled()
    """

    def __init__(self, env, emit):
        self.env, self.emit = env, emit
        self.cancel_event = threading.Event()
        self.server = None
        self.device = None
        self._nbd = {"connected": False, "ended": False}
        self._step = None

    def cancel(self):
        self.cancel_event.set()

    # --- helpers ------------------------------------------------------------------

    def log(self, line):
        # serial strings contain numbers that identify the individual phone
        line = re.sub(r"\b(ECID|SRNM|IMEI|NONC|SNON)(\s*[:=]\s*)\[?[0-9A-Za-z]+\]?", r"\1\2…", line)
        self.emit("log", line)

    def step(self, name):
        if self._step:
            self.emit("step", self._step, "done")
        self._step = name
        self.emit("hint", "")
        if name:
            self.emit("step", name, "active")

    def sleep(self, seconds):
        if self.cancel_event.wait(seconds / self.env.speed):
            raise Cancelled()

    def wait(self, check, seconds, hints=()):
        """Poll check() until it returns something. hints: [(after seconds,
        text)]. Returns None on timeout."""
        t0 = time.monotonic()
        hints = list(hints)
        while True:
            res = check()
            if res:
                self.emit("hint", "")
                return res
            passed = (time.monotonic() - t0) * self.env.speed
            if hints and passed >= hints[0][0]:
                self.emit("hint", hints.pop(0)[1])
            if seconds is not None and passed >= seconds:
                return None
            if self.cancel_event.wait(0.25 / self.env.speed):
                raise Cancelled()

    def tool(self, name, *args, timeout=30, check=True):
        """Run one of the pinned tools; returns (ok, output)."""
        cmd = [str(self.env.tools / "bin" / name), *map(str, args)]
        self.log("$ " + " ".join([name, *(Path(str(a)).name if "/" in str(a) else str(a)
                                          for a in args)]))
        home = self.env.cache / "tool-home"          # no config files from the user's home
        home.mkdir(parents=True, exist_ok=True)
        # stdbuf: show the output line by line instead of at the end
        proc = subprocess.Popen(["stdbuf", "-oL", "-eL", *cmd], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env={"PATH": "/usr/bin:/bin", "HOME": str(home), "LC_ALL": "C.UTF-8"})
        lines = []

        def reader():
            for raw in proc.stdout:
                # progress bars redraw one line with \r: keep the last state
                text = raw.decode(errors="replace").rstrip("\r\n").split("\r")[-1].rstrip()
                if text:
                    lines.append(text)
                    self.log("  " + text)
        t = threading.Thread(target=reader, daemon=True)
        t.start()
        # a simulation is faster than the clock, starting a program is not
        end = time.monotonic() + max(timeout / self.env.speed, 3)
        try:
            while proc.poll() is None:
                if self.cancel_event.wait(0.05):
                    raise Cancelled()
                if time.monotonic() > end:
                    self.log(f"  (nach {timeout} s abgebrochen)")
                    break
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            t.join(3)
            proc.stdout.close()
        ok = proc.returncode == 0
        if check and not ok:
            raise BootError(f"Das Hilfsprogramm {name} ist fehlgeschlagen. Einzelheiten stehen "
                            f"im technischen Protokoll. {RETRY_DFU}")
        return ok, "\n".join(lines)

    # --- phone state -----------------------------------------------------------------

    def bootable(self):
        """The one phone in DFU, recovery or PongoOS mode, or None. The tools
        simply take the first one they find, so there must not be two."""
        found = [p for p in self.env.phones() if p.mode in (ic.DFU, ic.RECOVERY, ic.PONGO)]
        if len(found) > 1:
            raise BootError("Es sind mehrere iPhones im DFU- oder Wiederherstellungsmodus "
                            "angeschlossen. Bitte nur eines anschließen.")
        return found[0] if found else None

    def fail_if_ios(self):
        if any(p.mode == ic.NORMAL for p in self.env.phones()):
            raise BootError("Das iPhone hat iOS gestartet statt FalloutOS. " + RETRY_DFU)

    def accessible(self, phone):
        if self.wait(lambda: self.env.can_access(phone), 3):
            return phone
        raise BootError("Der PC darf noch nicht auf das iPhone zugreifen. Klicke einmalig auf "
                        "„Zugriff einrichten“ und danach wieder auf „Starten“.", "access")

    def after_send(self, old, what):
        """Wait until the phone logs on to USB again with the program it has
        just received."""
        def back():
            self.fail_if_ios()
            p = self.bootable()
            return p if p and (p.path, p.devnum) != (old.path, old.devnum) else None
        p = self.wait(back, 60, [(8, "Das iPhone meldet sich noch nicht zurück. Ziehe das Kabel kurz "
                                     "ab und stecke es wieder ein. Keine Tasten drücken.")])
        if not p:
            raise BootError(f"Das iPhone hat {what} nicht gestartet. {FORCE_RESTART} {RETRY_DFU}")
        self.log(f"  iPhone meldet sich im Modus „{p.mode}“")
        self.sleep(1.5)
        return self.accessible(p)

    # --- steps --------------------------------------------------------------------------

    def run(self):
        try:
            self.prepare()
            phone = self.wait_dfu()
            files = self.files(phone)
            self.exploit()
            self.loader(files)
            self.kernel(files)
            self.connect()
            self.system()
            self.step(None)
            self.emit("running")
            self.emit("ended", self.serve())
        except Cancelled:
            self.emit("cancelled")
        except BootError as e:
            self.failed(str(e), e.code)
        except Exception as e:  # noqa: BLE001 - the user must see every failure
            self.log(f"{type(e).__name__}: {e}")
            self.failed(f"Unerwarteter Fehler: {e}")
        finally:
            if self.server:
                self.server.stop()

    def failed(self, text, code=""):
        if self._step:
            self.emit("step", self._step, "failed")
        self.emit("failed", text, code)

    def prepare(self):
        self.step("prepare")
        self.emit("message", "Werkzeuge werden geprüft …")
        missing = [t for t in TOOLS if not os.access(self.env.tools / "bin" / t, os.X_OK)]
        if missing:
            raise BootError(f"Es fehlen Hilfsprogramme ({', '.join(missing)}). Führe einmal "
                            "scripts/fetch-apple-tools.sh aus.")

    def wait_dfu(self):
        self.step("dfu")
        self.emit("message", "Schließe das iPhone an und bringe es in den DFU-Modus.")
        unreadable = 0

        def dfu():
            nonlocal unreadable
            p = self.bootable()
            if not p:
                if any(q.mode == ic.LINUX for q in self.env.phones()):
                    self.emit("hint", "Auf dem iPhone läuft noch FalloutOS von einem früheren "
                                      f"Start. {FORCE_RESTART}")
                return None
            if p.problem:
                raise BootError(p.problem)
            if p.mode != ic.DFU:
                return None
            if not p.known:              # the serial may lag behind the device
                unreadable += 1
                if unreadable > 12:
                    raise BootError("Das iPhone ist im DFU-Modus, nennt aber sein Modell nicht. "
                                    + RETRY_DFU)
                return None
            return p
        phone = self.wait(dfu, None)
        self.log(f"{phone.name} ({phone.board[0]}) im DFU-Modus")
        if phone.device not in IBOOT_DEVICES:
            raise BootError(f"{phone.name} erkannt. Der automatische Start ist für dieses Modell "
                            "noch nicht eingebaut.")
        self.device = phone.device
        return self.accessible(phone)

    def files(self, phone):
        """Everything that can go wrong without the phone goes wrong here,
        before the exploit runs."""
        self.step("files")
        out = self.env.out / self.device
        payload, stub = out / "m1n1-linux.macho", out / "monitor-stub.macho"
        for f in (payload, stub, self.env.image(self.device)):
            if not f.is_file():
                raise BootError(f"{f.name} fehlt. Baue zuerst das Image: scripts/build.sh {self.device}")
        for f in (payload, stub):
            want = Path(f"{f}.sha256").read_text().split()[0]
            if ic.sha256_file(f) != want:
                raise BootError(f"{f.name} ist beschädigt. Baue das Image neu: "
                                f"scripts/build.sh {self.device}")

        copy = self.env.system_copy(self.device)
        state = copy.state
        if state == "outdated":
            raise BootError("Das FalloutOS-Image wurde neu gebaut und passt nicht mehr zu deiner "
                            "Systemkopie. Klicke auf „Zurücksetzen“. Dabei gehen die im "
                            "iPhone-System gespeicherten Daten verloren.", "outdated")
        if state == "missing":
            self.emit("message", "Das System wird auf dem PC angelegt …")
            self.env.data.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.env.data).free < copy.image.size:
                raise BootError(f"Zu wenig Speicherplatz auf dem PC: {ic.human(copy.image.size)} "
                                "werden gebraucht.")
            copy.create(cancel=self.cancel_event)
        try:
            host, port, peer = self.env.nbd
            self.server = NbdServer(copy.path, host, port, peer, on_event=self.on_nbd)
        except BlockingIOError:
            raise BootError("Der iPhone-Starter läuft schon in einem anderen Fenster.") from None

        model = phone.board[0]
        self.emit("message", "Startdateien werden von Apple geladen (unter 1 MB) …")
        cache = self.env.cache / "apple" / model
        try:
            paths = fetch_firmware(self.env.firmware[model], cache)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
            self.log(f"{type(e).__name__}: {e}")
            raise BootError("Die Startdateien konnten nicht von Apple geladen werden. Prüfe die "
                            "Internetverbindung und versuche es noch einmal.") from e

        im4m = self.env.tools / "share/im4m" / f"0x{phone.cpid:04X}.im4m"
        self.emit("message", "Kernel wird verpackt …")
        files = {"cache": cache, "im4m": im4m, "raw": paths}
        dt = cache / "DeviceTree.bin"
        self.tool("ipsw", "--no-color", "img4", "im4p", "extract", "-o", dt, paths["DeviceTree"])
        files["DeviceTree"] = self.img4(files, "DeviceTree", dt, "rdtr")
        files["TrustCache"] = self.img4(files, "TrustCache",
                                        self.env.tools / "share/empty_trustcache.bin", "rtsc")
        files["Kernel"] = self.img4(files, "Kernel", payload, "rkrn",
                                    "--extra", stub, "--compress", "lzss")
        return files

    def img4(self, files, name, src, kind, *extra):
        dst = files["cache"] / f"{name}.img4"
        dst.unlink(missing_ok=True)
        self.tool("ipsw", "--no-color", "img4", "create", "--input", src, "--type", kind, *extra,
                  "--im4m", files["im4m"], "--output", dst, timeout=60)
        if not dst.is_file() or not dst.stat().st_size:
            raise BootError(f"{name} konnte nicht verpackt werden (siehe technisches Protokoll).")
        return dst

    def exploit(self):
        self.step("exploit")
        self.emit("message", "Die Startsperre wird umgangen. Das Kabel nicht berühren …")
        ok, _ = self.tool("gaster", "pwn", timeout=60, check=False)
        if not ok:
            raise BootError("Das hat diesmal nicht geklappt. Das kommt vor und ist harmlos. "
                            f"{FORCE_RESTART} {RETRY_DFU} Hilfreich sind ein USB-A-Kabel und ein "
                            "Anschluss direkt am PC, ohne Hub.")
        # remote_boot does this too and also ignores the result
        self.tool("gaster", "decrypt_kbag", "0" * 96, timeout=20, check=False)

    def loader(self, files):
        self.step("loader")
        self.emit("message", "Der Bootloader wird vorbereitet …")
        # iBSS and iBEC can only be decrypted by the phone itself. The result
        # is the same for all phones of a model and is kept.
        cache = files["cache"]
        parts = [files["im4m"], self.env.tools / "bin/hBootPatcher",
                 files["raw"]["iBSS"], files["raw"]["iBEC"]]
        key = sha256(b"".join(hashlib.sha256(p.read_bytes()).digest() for p in parts))
        keyfile = cache / "loader.key"
        img = {n: cache / f"{n}.img4" for n in ("iBSS", "iBEC")}
        if not (keyfile.is_file() and keyfile.read_text() == key and all(p.is_file() for p in img.values())):
            keyfile.unlink(missing_ok=True)
            for name in img:
                plain, patched = cache / f"{name}.bin", cache / f"{name}.patched"
                self.tool("gaster", "decrypt", files["raw"][name], plain, timeout=60)
                self.tool("hBootPatcher", "-airs", plain, patched)
                self.img4(files, name, patched, name.lower())
            keyfile.write_text(key)

        self.emit("message", "Der Bootloader wird gesendet …")
        self.tool("gaster", "reset", timeout=15)
        self.sleep(1)
        for name in ("iBSS", "iBEC"):
            phone = self.wait(self.bootable, 10)
            if not phone:
                raise BootError("Das iPhone ist nicht mehr verbunden. " + RETRY_DFU)
            self.accessible(phone)
            # The phone may leave the bus before it confirms the transfer, so
            # an error message alone means nothing: what counts is its return.
            self.send("-f", img[name], strict=False)
            self.after_send(phone, "den Bootloader")

    def send(self, *args, strict=True):
        _, out = self.tool("irecovery", "-v", *args, timeout=60, check=False)
        ok = "Command completed successfully" in out
        if strict and not ok:
            raise BootError("Das iPhone hat die Daten nicht angenommen. "
                            f"{FORCE_RESTART} {RETRY_DFU}")
        return ok

    def kernel(self, files):
        self.step("kernel")
        self.emit("message", "Der Kernel wird gesendet …")
        self.send("-f", files["DeviceTree"])
        self.send("-c", "devicetree")
        self.send("-f", files["TrustCache"])
        self.send("-c", "firmware")
        self.send("-f", files["Kernel"])
        self.send("-c", "bootx", strict=False)      # does not answer any more if it works

    def on_nbd(self, name, detail=None):
        self.log(f"NBD: {name}" + (f" ({detail})" if detail is not None else ""))
        if name == "connected":
            self._nbd["connected"] = True
        elif name == "disconnected":
            self._nbd["ended"] = True
        elif name == "io-error":
            self.emit("hint", f"Der PC kann die Systemkopie nicht mehr schreiben: {detail}")

    def linux(self):
        return any(p.mode == ic.LINUX for p in self.env.phones())

    def connect(self):
        self.step("connect")
        self.emit("message", "Linux startet auf dem iPhone. Das kann eine Minute dauern …")

        def started():
            self.fail_if_ios()
            return self.linux()
        if not self.wait(started, 90, [(30, "Es dauert länger als erwartet. Was zeigt das Display? "
                                            "Text ist ein gutes Zeichen.")]):
            stuck = self.bootable()
            raise BootError(("Das iPhone hat den Kernel nicht gestartet. " if stuck else
                             "Der Kernel wurde gesendet, aber Linux meldet sich nicht über das Kabel. "
                             "Fotografiere das Display, falls dort Text steht. ")
                            + f"{FORCE_RESTART}")
        self.emit("message", "Linux läuft. Die Netzwerkverbindung wird aufgebaut …")
        if not self.wait(self.server.start, 60, [
                (15, "Der PC hat noch keine Adresse vom iPhone bekommen. Prüfe in den "
                     "Netzwerkeinstellungen, ob die neue Kabelverbindung auf „Automatisch (DHCP)“ steht.")]):
            raise BootError("Der PC hat vom iPhone keine Netzwerkadresse bekommen. Stelle die neue "
                            f"Kabelverbindung auf „Automatisch (DHCP)“. {FORCE_RESTART} {RETRY_DFU}")
        self.log(f"NBD: wartet auf {self.server.host}:{self.server.port}")
        firewall = ("Vermutlich blockiert die Firewall des PCs. Erlaube die Verbindung mit: "
                    f"sudo ufw allow from {PHONE} to {HOST} port {PORT} proto tcp")
        if not self.wait(lambda: self._nbd["connected"], 90, [(20, firewall)]):
            raise BootError(f"Das iPhone erreicht den PC nicht. {firewall}")

    def system(self):
        self.step("system")
        self.emit("message", "FalloutOS wird geladen …")

        def mounted():
            if self._nbd["ended"]:
                raise BootError("Die Verbindung zum iPhone ist beim Laden abgerissen. Prüfe das "
                                f"Kabel. {FORCE_RESTART} {RETRY_DFU}")
            # Linux writes to the file system as soon as it is mounted
            return self.server.bytes_written > 0
        if not self.wait(mounted, 120, [(45, "Das Laden dauert länger als erwartet. Kabel stecken lassen.")]):
            raise BootError("Das iPhone ist verbunden, lädt das System aber nicht. Fotografiere das "
                            f"Display, falls dort Text steht. {FORCE_RESTART}")

    def serve(self):
        gone = None
        while True:
            if self.cancel_event.wait(0.5 / self.env.speed):
                raise Cancelled()
            # The USB network may drop out briefly while the system starts.
            if self.linux():
                gone = None
            elif gone is None:
                gone = time.monotonic()
            if self._nbd["ended"] or (gone and (time.monotonic() - gone) * self.env.speed > 15):
                return ("Das iPhone ist nicht mehr verbunden. Hast du es selbst neu gestartet oder "
                        "ausgeschaltet, ist alles in Ordnung. Sonst prüfe das Kabel. Für einen neuen "
                        "Start klicke auf „Starten“.")
