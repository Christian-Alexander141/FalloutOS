#!/usr/bin/env python3
"""Set every timestamp of every used inode of an ext4 image to one value.

    scripts/ext4-fix-times.py <image> <epoch>

mke2fs -d copies atime and ctime from the source tree; the kernel sets a
file's ctime to "now" on every change, and unprivileged builds cannot fake
that. This rewrites atime/ctime/mtime/crtime (and their nanosecond parts)
with debugfs, which also updates the inode checksums.
"""
import re
import os
import subprocess
import sys

ENV = dict(os.environ, LC_ALL="C")  # dumpe2fs output is parsed


def used_inodes(image):
    out = subprocess.run(["dumpe2fs", image], capture_output=True, text=True,
                         check=True, env=ENV).stdout
    total = int(re.search(r"^Inode count:\s+(\d+)", out, re.M).group(1))
    free = set()
    for line in out.splitlines():
        m = re.match(r"^\s+Free inodes: (.*)$", line)
        if not m:
            continue
        for r in m.group(1).split(","):
            r = r.strip()
            if r:
                a, _, b = r.partition("-")
                free.update(range(int(a), int(b or a) + 1))
    # 1-10 are reserved (2 is the root directory, 7 resize, 8 journal)
    return [i for i in range(1, total + 1) if i not in free and (i == 2 or i > 10)]


def main():
    image, epoch = sys.argv[1], int(sys.argv[2])
    # libext2fs stamps the superblock (s_wtime, ...) with "now" unless faked
    ENV["E2FSPROGS_FAKE_TIME"] = str(epoch)
    cmds = []
    for ino in used_inodes(image):
        for f in ("atime", "ctime", "mtime", "crtime"):
            cmds.append(f"sif <{ino}> {f} @{epoch}")
            cmds.append(f"sif <{ino}> {f}_extra 0")
    cmds += [f"ssv wtime @{epoch}", f"ssv mtime @{epoch}", f"ssv lastcheck @{epoch}"]
    subprocess.run(["debugfs", "-w", "-f", "-", image], input="\n".join(cmds) + "\n",
                   text=True, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                   env=ENV)
    print(f"==> {(len(cmds) - 3) // 8} inodes: timestamps set to {epoch}")


if __name__ == "__main__":
    main()
