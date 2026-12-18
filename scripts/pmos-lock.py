#!/usr/bin/env python3
"""Resolve and pin the packages of a pmOS/Nura based device image.

    scripts/pmos-lock.py <device>

Reads core/packages and devices/<device>/packages and freezes a snapshot of
every repository in sources.lock under work/cache/apk/<arch>/<repo>/ (or
work/cache/apk/<APK_SNAP_DIR>/<repo>/ when device.conf sets APK_SNAP_DIR):
the signed APKINDEX.tar.gz as it is right now, plus exactly the package
files apk.static resolves for that list (in a throw-away root inside a user
namespace, against these very index files). Writes
devices/<device>/packages.lock:

    index <repository> <sha256 of APKINDEX.tar.gz>
    <name> <version> <repository> <sha256>
    SOURCE_DATE_EPOCH=<newest package build time>

The image build installs offline from that snapshot after checking every
sha256; apk itself checks the index signatures against the pmbootstrap key
store and each package against its index (pmOS signs packages with
short-lived build keys, so the index is what carries the trust). Re-running
this script is the explicit step to newer packages; commit the lock file
and keep work/cache/apk (mirrors drop old versions).
"""

import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WORK = Path(os.environ.get("WORK", REPO / "work"))


def shell_vars(path):
    """KEY="value" assignments of a sourced shell file (only ${VAR} expansion)."""
    out = {}
    for line in Path(path).read_text().splitlines():
        m = re.match(r'^([A-Z_][A-Z0-9_]*)=(?:"([^"]*)"|(\S*))', line)
        if m:
            v = m.group(2) if m.group(2) is not None else m.group(3)
            out[m.group(1)] = re.sub(r"\$\{(\w+)\}", lambda x: out.get(x.group(1), ""), v)
    return out


def package_list(path):
    return [line.split("#")[0].strip() for line in Path(path).read_text().splitlines()
            if line.split("#")[0].strip()]


def download(url, dest):
    tmp = dest.with_name(dest.name + ".part")
    with urllib.request.urlopen(url, timeout=300) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    tmp.rename(dest)


def index_entries(path):
    """(name, version) -> build time for every package of an APKINDEX.tar.gz."""
    with tarfile.open(fileobj=io.BytesIO(path.read_bytes()), mode="r:gz") as t:
        text = t.extractfile("APKINDEX").read().decode()
    out = {}
    for block in text.split("\n\n"):
        f = dict(line.split(":", 1) for line in block.splitlines() if line[1:2] == ":")
        if "P" in f:
            out[(f["P"], f["V"])] = int(f.get("t", "0"))
    return out


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    device = sys.argv[1]
    ddir = REPO / "devices" / device
    lock = shell_vars(REPO / "sources.lock")
    device_config = shell_vars(ddir / "device.conf")
    arch = device_config["DEVICE_ARCH"]
    snap_name = device_config.get("APK_SNAP_DIR", arch)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", snap_name) or snap_name in {".", ".."}:
        sys.exit(f"invalid APK_SNAP_DIR: {snap_name}")
    apk = WORK / "tools/apk.static"
    keys = WORK / "src/pmbootstrap/pmb/data/keys"
    if not apk.exists() or not keys.is_dir():
        sys.exit("run scripts/fetch-tools.sh first")

    mirrors = {
        "pmos": lock["PMOS_MIRROR"],
        "alpine-main": lock["ALPINE_MIRROR"] + "/main",
        "alpine-community": lock["ALPINE_MIRROR"] + "/community",
    }
    world = package_list(REPO / "core/packages") + package_list(ddir / "packages")

    # 1. snapshot of the signed indexes
    # A device can opt into its own snapshot. This is necessary when two
    # devices with the same architecture resolve different index versions.
    snap = WORK / "cache/apk" / snap_name
    local = {}
    for name, url in mirrors.items():
        d = snap / name / arch
        d.mkdir(parents=True, exist_ok=True)
        download(f"{url}/{arch}/APKINDEX.tar.gz", d / "APKINDEX.tar.gz")
        local[name] = snap / name

    # 2. resolve against exactly these indexes (apk checks their signatures)
    root = WORK / "lock" / device
    shutil.rmtree(root, ignore_errors=True)
    (root / "etc/apk/keys").mkdir(parents=True)
    for k in keys.glob("*.pub"):
        shutil.copy(k, root / "etc/apk/keys")
    base = [str(apk), "--root", str(root), "--arch", arch, "--no-progress",
            "--no-cache", "--no-network", "--repositories-file", "/dev/null"]
    for p in local.values():
        base += ["--repository", str(p)]
    ns = ["unshare", "--map-root-user", "--map-auto"]
    subprocess.run(ns + base + ["--initdb", "add", "--no-interactive"], check=True,
                   stdout=subprocess.DEVNULL)
    sim = subprocess.run(ns + base + ["add", "--simulate", "--no-interactive"] + world,
                         check=True, capture_output=True, text=True).stdout
    pkgs = re.findall(r"^\(\s*\d+/\d+\) Installing (\S+) \((\S+)\)$", sim, re.M)
    total = re.search(r"OK: .* in (\d+) packages", sim)
    if not pkgs or not total or int(total.group(1)) != len(pkgs):
        sys.exit("could not parse apk's resolution:\n" + sim)
    print("==> %d packages for %s (%s)" % (len(pkgs), device, arch))

    # 3. fetch exactly those package files into the snapshot
    indexes = {n: index_entries(local[n] / arch / "APKINDEX.tar.gz") for n in mirrors}
    wanted = {}
    lines, newest = [], 0
    for name, ver in sorted(pkgs):
        where = [r for r in mirrors if (name, ver) in indexes[r]]
        if not where:
            sys.exit(f"{name}-{ver} not in any index")
        r = where[0]
        newest = max(newest, indexes[r][(name, ver)])
        dest = local[r] / arch / f"{name}-{ver}.apk"
        if not dest.exists():
            download(f"{mirrors[r]}/{arch}/{name}-{ver}.apk", dest)
        wanted.setdefault(r, set()).add(dest.name)
        lines.append(f"{name} {ver} {r} {sha256(dest)}")
    # drop package files of older locks from the snapshot
    for r in mirrors:
        for f in (local[r] / arch).glob("*.apk"):
            if f.name not in wanted.get(r, set()):
                f.unlink()

    header = [
        f"# FalloutOS {device}: pinned packages ({arch}), written by scripts/pmos-lock.py",
        f"# resolved {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}; snapshot of:",
    ] + [f"#   {n} = {u}" for n, u in mirrors.items()] + [
        f"# world: {' '.join(world)}",
        "# timestamps in the image (newest package build time):",
        f"SOURCE_DATE_EPOCH={newest}",
        "# index <repository> <sha256 of APKINDEX.tar.gz>",
    ] + [f"index {n} {sha256(local[n] / arch / 'APKINDEX.tar.gz')}" for n in mirrors] + [
        "# <name> <version> <repository> <sha256>",
    ]
    (ddir / "packages.lock").write_text("\n".join(header + lines) + "\n")
    print("==> wrote %s" % (ddir / "packages.lock").relative_to(REPO))


if __name__ == "__main__":
    main()
