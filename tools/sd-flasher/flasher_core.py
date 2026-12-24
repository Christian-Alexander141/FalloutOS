# SPDX-License-Identifier: AGPL-3.0-or-later
"""FalloutOS SD card writer: drive discovery, safety rules, write and verify.

No GUI code here (see falloutos-flasher). No root either: write access to
the card comes from udisks2 (Block.OpenForRestore), which asks polkit, i.e.
the desktop's usual password prompt. The program itself never runs as root.

Safety rules (targets_from_objects):
  * only drives that udisks reports as removable (Removable/MediaRemovable)
    are listed at all; internal disks never appear
  * a drive is refused if udisks marks it as a system device, if one of
    its file systems is mounted at a system path (/, /boot, /home, ...), if
    it holds active swap, or if it is smaller than the image
  * drives larger than 128 GiB get a warning that needs an extra
    confirmation (an external hard disk is the classic mix-up)
"""

import hashlib
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

UDISKS = "org.freedesktop.UDisks2"
UDISKS_PATH = "/org/freedesktop/UDisks2"
I_BLOCK = "org.freedesktop.UDisks2.Block"
I_DRIVE = "org.freedesktop.UDisks2.Drive"
I_PART = "org.freedesktop.UDisks2.Partition"
I_FS = "org.freedesktop.UDisks2.Filesystem"
I_SWAP = "org.freedesktop.UDisks2.Swapspace"

SYSTEM_MOUNTS = ("/", "/boot", "/boot/efi", "/efi", "/home", "/usr", "/var",
                 "/opt", "/srv", "/root", "/nix")
LARGE = 128 * 1024 ** 3
CHUNK = 4 * 1024 * 1024


class Cancelled(Exception):
    pass


def human(n):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def decode(v):
    """udisks byte strings (ay) arrive as bytes or as lists of ints."""
    if isinstance(v, (bytes, bytearray, list)):
        return bytes(v).rstrip(b"\0").decode(errors="replace")
    return v or ""


# --- image --------------------------------------------------------------------

@dataclass
class Image:
    path: Path
    size: int
    expected_sha256: str | None   # from <image>.sha256, if present
    device: str                   # codename from the file name, or ""

    @property
    def label(self):
        return f"{self.path.name} ({human(self.size)})"


def read_image(path):
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"{path} ist keine Datei")
    size = path.stat().st_size
    if size == 0 or size % 512:
        raise ValueError(f"{path.name}: Größe {size} ist kein Vielfaches von 512 Byte")
    expected = None
    sha = path.with_name(path.name + ".sha256")
    if sha.is_file():
        m = re.match(r"^([0-9a-f]{64})\s", sha.read_text())
        if m:
            expected = m.group(1)
    m = re.match(r"falloutos-(.+)\.img$", path.name)
    return Image(path, size, expected, m.group(1) if m else "")


def is_sd_image(repo, img):
    """The iPhone netboot images are no SD card images (devices/*/device.conf)."""
    try:
        conf = (Path(repo) / "devices" / img.parent.name / "device.conf").read_text()
    except OSError:
        return False
    return re.search(r"^DEVICE_BUILD=pmos-sdcard\s*$", conf, re.M) is not None


def newest_image(repo):
    imgs = sorted((p for p in Path(repo).glob("out/*/falloutos-*.img") if is_sd_image(repo, p)),
                  key=lambda p: p.stat().st_mtime)
    return imgs[-1] if imgs else None


def sha256_file(path, progress=None, cancel=None):
    h = hashlib.sha256()
    total = os.path.getsize(path)
    done = 0
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            if cancel and cancel.is_set():
                raise Cancelled()
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return h.hexdigest()


# --- targets ------------------------------------------------------------------

@dataclass
class Target:
    block_path: str               # udisks object of the whole-disk block device
    drive_path: str
    device: str                   # /dev/sdX
    size: int
    vendor: str = ""
    model: str = ""
    bus: str = ""
    mounted: list = field(default_factory=list)    # [(fs object, device, mountpoint)]
    problems: list = field(default_factory=list)   # reasons it must not be written
    warnings: list = field(default_factory=list)
    test_file: str | None = None  # test mode: a regular file instead of a card

    @property
    def name(self):
        n = " ".join(x for x in (self.vendor, self.model) if x).strip()
        return n or "Unbekanntes Laufwerk"

    @property
    def label(self):
        bus = {"usb": "USB", "sdio": "SD", "": "intern"}.get(self.bus, self.bus)
        return f"{self.name} – {human(self.size)} – {self.device} ({bus})"

    @property
    def usable(self):
        return not self.problems


def targets_from_objects(objects, image_size=0):
    """Removable whole-disk drives from udisks' GetManagedObjects() result."""
    out = []
    for path, ifs in objects.items():
        blk = ifs.get(I_BLOCK)
        if not blk or I_PART in ifs or blk.get("Drive", "/") == "/":
            continue
        drv = objects.get(blk["Drive"], {}).get(I_DRIVE)
        if not drv:
            continue
        if not (drv.get("Removable") or drv.get("MediaRemovable")):
            continue                       # internal disks are never listed
        if not drv.get("MediaAvailable", True) or not blk.get("Size"):
            continue                       # card reader without a card
        t = Target(path, blk["Drive"], decode(blk.get("PreferredDevice") or blk.get("Device")),
                   blk["Size"], drv.get("Vendor", "").strip(), drv.get("Model", "").strip(),
                   drv.get("ConnectionBus", ""))
        if blk.get("HintSystem"):
            t.problems.append("udisks markiert das Laufwerk als Systemlaufwerk")
        # the disk itself and all its partitions
        members = [(path, ifs)] + [(p, i) for p, i in objects.items()
                                   if i.get(I_PART, {}).get("Table") == path]
        for p, i in members:
            dev = decode(i[I_BLOCK].get("PreferredDevice") or i[I_BLOCK].get("Device"))
            for mp in i.get(I_FS, {}).get("MountPoints", []):
                mp = decode(mp)
                if mp in SYSTEM_MOUNTS:
                    t.problems.append(f"{dev} ist als {mp} eingehängt (laufendes System)")
                else:
                    t.mounted.append((p, dev, mp))
            if i.get(I_SWAP, {}).get("Active"):
                t.problems.append(f"{dev} wird als Swap benutzt")
        if image_size and t.size < image_size:
            t.problems.append(f"zu klein: {human(t.size)} < Image {human(image_size)}")
        if t.size > LARGE:
            t.warnings.append(f"größer als {human(LARGE)} – ist das wirklich eine SD-Karte?")
        for _, dev, mp in t.mounted:
            t.warnings.append(f"{dev} ({mp}) wird vor dem Schreiben ausgehängt")
        out.append(t)
    return sorted(out, key=lambda t: t.device)


# --- write / verify -----------------------------------------------------------

def write_image(src, fd, size, progress=None, cancel=None):
    """Copy the image to fd; returns the sha256 of what was written."""
    h = hashlib.sha256()
    done = 0
    t0 = time.monotonic()
    os.lseek(fd, 0, os.SEEK_SET)
    with open(src, "rb") as f:
        while chunk := f.read(CHUNK):
            if cancel and cancel.is_set():
                raise Cancelled()
            view = memoryview(chunk)
            while view:
                n = os.write(fd, view)
                view = view[n:]
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, size, done / max(time.monotonic() - t0, 1e-3))
    if done != size:
        raise IOError(f"Image hat sich beim Schreiben geändert ({done} statt {size} Byte)")
    os.fsync(fd)
    return h.hexdigest()


def verify_image(fd, size, expected, progress=None, cancel=None):
    """Read size bytes back from the card (not from the page cache)."""
    try:
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    except OSError:
        pass
    os.lseek(fd, 0, os.SEEK_SET)
    h = hashlib.sha256()
    done = 0
    t0 = time.monotonic()
    while done < size:
        if cancel and cancel.is_set():
            raise Cancelled()
        chunk = os.read(fd, min(CHUNK, size - done))
        if not chunk:
            raise IOError(f"Karte endet nach {done} Byte")
        h.update(chunk)
        done += len(chunk)
        if progress:
            progress(done, size, done / max(time.monotonic() - t0, 1e-3))
    return h.hexdigest() == expected


# --- udisks2 ------------------------------------------------------------------

class UDisks:
    """Thin wrapper around the udisks2 D-Bus API (needs PyGObject)."""

    def __init__(self):
        import gi
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib
        self.Gio, self.GLib = Gio, GLib
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

    @classmethod
    def files_only(cls):
        """Without a system bus: only test targets (regular files) work."""
        self = cls.__new__(cls)
        self.bus = None
        return self

    def _opts(self):
        return self.GLib.Variant("(a{sv})", ({"auth.no_user_interaction":
                                              self.GLib.Variant("b", False)},))

    def _call(self, path, iface, method, params=None, reply=None):
        # no timeout: the polkit password prompt may take a while
        return self.bus.call_sync(UDISKS, path, iface, method, params,
                                  self.GLib.VariantType(reply) if reply else None,
                                  self.Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
                                  self.GLib.MAXINT, None)

    def objects(self):
        res = self._call(UDISKS_PATH, "org.freedesktop.DBus.ObjectManager",
                         "GetManagedObjects", reply="(a{oa{sa{sv}}})")
        return res.unpack()[0]

    def targets(self, image_size=0):
        return targets_from_objects(self.objects(), image_size)

    def unmount(self, fs_path):
        self._call(fs_path, I_FS, "Unmount", self._opts())

    def open(self, target, write):
        """File descriptor for the whole card (polkit asks for the password)."""
        if target.test_file:
            return os.open(target.test_file, (os.O_RDWR | os.O_CREAT) if write else os.O_RDONLY, 0o644)
        method = "OpenForRestore" if write else "OpenForBackup"
        res, fds = self.bus.call_with_unix_fd_list_sync(
            UDISKS, target.block_path, I_BLOCK, method, self._opts(),
            self.GLib.VariantType("(h)"),
            self.Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
            self.GLib.MAXINT, None, None)
        return fds.get(res.unpack()[0])

    def eject(self, target):
        if target.test_file:
            return
        try:
            self._call(target.drive_path, I_DRIVE, "Eject", self._opts())
        except Exception:
            self._call(target.drive_path, I_DRIVE, "PowerOff", self._opts())

    def watch(self, callback):
        """callback() on any change of drives, media or mounts."""
        def on_signal(*_):
            callback()
        for iface in ("org.freedesktop.DBus.ObjectManager", "org.freedesktop.DBus.Properties"):
            self.bus.signal_subscribe(UDISKS, iface, None, None, None,
                                      self.Gio.DBusSignalFlags.NONE, on_signal)


def flash(udisks, image, target, verify=True, eject=True, status=None, progress=None,
          cancel=None, checked_sha=None):
    """The whole sequence; status(text) and progress(done, total, rate) are callbacks.
    Returns a result text. Raises on errors (Cancelled when cancelled)."""
    say = status or (lambda s: None)
    if image.expected_sha256 and checked_sha is None:
        say("Image wird geprüft …")
        checked_sha = sha256_file(image.path, lambda d, t: progress and progress(d, t, 0), cancel)
        if checked_sha != image.expected_sha256:
            raise ValueError("Prüfsumme des Images stimmt nicht mit der .sha256-Datei überein")
    for fs_path, dev, mp in target.mounted:
        say(f"{dev} wird ausgehängt …")
        udisks.unmount(fs_path)
    say("Schreibzugriff anfordern (Passwortabfrage) …")
    fd = udisks.open(target, write=True)
    try:
        say(f"Schreibe auf {target.device} …")
        written = write_image(image.path, fd, image.size, progress, cancel)
    finally:
        os.close(fd)
    if image.expected_sha256 and written != image.expected_sha256:
        raise ValueError("Das Image hat sich während des Schreibens geändert")
    result = f"{human(image.size)} geschrieben"
    if verify:
        say("Prüfe, was auf der Karte steht …")
        fd = udisks.open(target, write=False)
        try:
            if not verify_image(fd, image.size, written, progress, cancel):
                raise IOError("Die Karte enthält nicht das Image (Lesefehler oder defekte Karte)")
        finally:
            os.close(fd)
        result += ", geprüft"
    if eject and not target.test_file:
        say("Karte wird ausgeworfen …")
        udisks.eject(target)
        result += ", ausgeworfen"
    return result
