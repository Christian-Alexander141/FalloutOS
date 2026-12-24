# SPDX-License-Identifier: AGPL-3.0-or-later
"""FalloutOS iPhone tool: find the phone, manage its system image.

No GUI code here. Finding phones only reads /sys/bus/usb/devices; the USB
device itself is not opened.

    python3 iphone_core.py        show connected Apple devices (read-only)
"""

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "sd-flasher"))
from flasher_core import human, read_image, sha256_file  # noqa: E402,F401

SYSFS_USB = Path("/sys/bus/usb/devices")
APPLE = 0x05AC

NORMAL, RECOVERY, DFU, PONGO, LINUX = "normal", "recovery", "dfu", "pongo", "linux"

# (chip id, board id) -> (model, name, FalloutOS device or None).
# Several models share a chip, so the board id is always needed. Values from
# libirecovery 1.4.0, src/devices.c.
BOARDS = {
    (0x8960, 0x00): ("n51ap", "iPhone 5s (GSM)", "apple-n51"),
    (0x8960, 0x02): ("n53ap", "iPhone 5s (Global)", "apple-n51"),
    (0x8000, 0x04): ("n71ap", "iPhone 6s", "apple-n71"),
    (0x8003, 0x04): ("n71map", "iPhone 6s", "apple-n71"),
    (0x8000, 0x06): ("n66ap", "iPhone 6s Plus", None),
    (0x8003, 0x06): ("n66map", "iPhone 6s Plus", None),
    (0x8000, 0x02): ("n69uap", "iPhone SE (1. Generation)", None),
    (0x8003, 0x02): ("n69ap", "iPhone SE (1. Generation)", None),
    (0x8950, 0x00): ("n41ap", "iPhone 5 (GSM)", None),
    (0x8950, 0x02): ("n42ap", "iPhone 5 (Global)", None),
}


@dataclass(frozen=True)
class Phone:
    path: str                  # sysfs name, e.g. "1-4"
    mode: str
    cpid: int | None = None    # only known in recovery and DFU mode
    bdid: int | None = None
    pwned: bool = False        # exploit already active (DFU mode)
    busnum: int = 0
    devnum: int = 0            # changes every time the phone logs on to USB

    @property
    def known(self):
        return self.cpid is not None and self.bdid is not None

    @property
    def board(self):
        return BOARDS.get((self.cpid, self.bdid))

    @property
    def device(self):
        """FalloutOS codename, or None if unknown or unsupported."""
        return self.board[2] if self.board else None

    @property
    def name(self):
        return self.board[1] if self.board else "Apple-Gerät"

    @property
    def problem(self):
        """Why this phone cannot be used, or None (also if not known yet)."""
        if not self.known or self.device:
            return None
        if self.cpid == 0x8950:
            return (f"{self.name}: Dieses Modell hat einen 32-Bit-Prozessor. "
                    "Dafür gibt es noch kein FalloutOS.")
        if self.board:
            return f"{self.name}: Für dieses Modell gibt es noch kein FalloutOS."
        return ("Dieses Apple-Gerät wird nicht unterstützt "
                f"(Chip {self.cpid:04X}, Board {self.bdid:02X}).")


def usb_mode(vid, pid):
    if vid == APPLE:
        if pid == 0x1227:
            return DFU
        if 0x1280 <= pid <= 0x1283:
            return RECOVERY
        if pid == 0x4141:
            return PONGO
        if 0x1290 <= pid <= 0x12AF:
            return NORMAL
    return None


def parse_serial(serial):
    """Chip id, board id and exploit state from the DFU/recovery serial
    string. It also holds the ECID, which identifies the individual phone and
    is deliberately not kept or logged."""
    def num(key):
        m = re.search(rf"\b{key}:([0-9A-Fa-f]+)", serial)
        return int(m.group(1), 16) if m else None
    return num("CPID"), num("BDID"), "PWND:[" in serial


def _attr(d, name):
    try:
        return (d / name).read_text(errors="replace").strip()
    except OSError:
        return ""


def find_phones(root=SYSFS_USB):
    out = []
    try:
        entries = sorted(Path(root).iterdir())
    except OSError:
        return out
    for d in entries:
        try:
            vid, pid = int(_attr(d, "idVendor"), 16), int(_attr(d, "idProduct"), 16)
        except ValueError:
            continue                    # interfaces have no idVendor
        # The running system: pmOS uses Google's gadget ids, so check the
        # manufacturer string from our deviceinfo as well.
        if (vid, pid) == (0x18D1, 0xD001) and _attr(d, "manufacturer") == "Apple":
            mode = LINUX
        else:
            mode = usb_mode(vid, pid)
        if not mode:
            continue
        ids = parse_serial(_attr(d, "serial")) if mode in (DFU, RECOVERY) else (None, None, False)
        num = [int(n) if n.isdigit() else 0 for n in (_attr(d, "busnum"), _attr(d, "devnum"))]
        out.append(Phone(d.name, mode, *ids, *num))
    return out


# --- system image ------------------------------------------------------------------

def data_dir():
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "falloutos"


class SystemCopy:
    """The phone's writable system disk: a sparse copy of the built image.
    The build output itself is never written to."""

    def __init__(self, image_path, device, base=None):
        self.image = read_image(image_path)
        self.dir = Path(base or data_dir()) / device
        self.path = self.dir / "system.img"
        self.origin = self.dir / "system.origin"    # sha256 of the source image

    @property
    def state(self):
        """"missing", "current" or "outdated". Outdated copies must not be
        booted: their kernel modules may not match the new kernel."""
        if not self.path.is_file() or not self.origin.is_file():
            return "missing"
        want = self.image.expected_sha256 or sha256_file(self.image.path)
        return "current" if self.origin.read_text().strip() == want else "outdated"

    def create(self, progress=None, cancel=None):
        """Check the image and make a fresh copy. Replaces an existing one,
        including all data the user stored in it; the caller must ask first."""
        sha = sha256_file(self.image.path, progress, cancel)
        if self.image.expected_sha256 and sha != self.image.expected_sha256:
            raise ValueError("Prüfsumme des Images stimmt nicht mit der .sha256-Datei überein")
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / "system.img.part"
        try:
            subprocess.run(["cp", "--sparse=always", "--reflink=auto", "--no-preserve=mode",
                            "--", str(self.image.path), str(tmp)],
                           check=True, capture_output=True, text=True)
            self.origin.unlink(missing_ok=True)     # crash here: state "missing"
            os.replace(tmp, self.path)
            self.origin.write_text(sha + "\n")
        except subprocess.CalledProcessError as e:
            raise OSError(f"Kopieren fehlgeschlagen: {e.stderr.strip()}") from e
        finally:
            tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    found = find_phones()
    for p in found:
        print(f"{p.path}: {p.name}, Modus {p.mode}, FalloutOS-Gerät {p.device or '-'}")
        if p.problem:
            print("   ", p.problem)
    if not found:
        print("Kein Apple-Gerät gefunden.")
