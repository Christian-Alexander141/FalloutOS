# 5. Reproduzierbarer Build

## 5.1 Ablauf

```sh
devices/htc-m7/scripts/fetch-sources.sh toolchain   # alles laden und prüfen
devices/htc-m7/scripts/build-kernel.sh              # zImage + DTB, initramfs eingebettet
devices/htc-m7/scripts/build-bootimg.sh             # out/htc-m7/boot-htc-m7-stage1.img
# oder alles zusammen:
devices/htc-m7/build.sh          # bzw. scripts/build.sh htc-m7
```

Arbeitsverzeichnisse: `work/` (Quellen, Toolchain, Zwischenstände) und
`out/htc-m7/` (Ergebnisse). Beide stehen in `.gitignore`. `WORK=` und `OUT=`
überschreiben sie.

| Schritt | Ergebnis | Stand 2026-11-28 |
|---|---|---|
| `fetch-sources.sh` | pmaports-Config, Kernelquelle, busybox | ✅ |
| `fetch-sources.sh toolchain` | Cross-GCC 15.2.0 | ✅ Signatur, sha256, entpackt |
| `build-initramfs.sh` | `out/htc-m7/initramfs-stage1.cpio` | ✅ bitidentisch reproduziert |
| `build-kernel.sh` | `out/htc-m7/zImage-dtb` (7.2.0-falloutos-htc-m7) | ✅ gebaut, bitidentisch aus zwei Build-Verzeichnissen |
| `build-bootimg.sh` | `out/htc-m7/boot-htc-m7-stage1.img` (7,8 MB von 16 MiB) | ✅ gegen AOSP `unpack_bootimg` geprüft |
| `build-qemu.sh` | Testkernel für QEMU `virt` (`out/htc-m7/qemu/`) | ✅, nur für Tests |
| `build-qemu-lm3630a.sh` | Testkernel + `lm3630a_bl.ko` für QEMU `vexpress-a15` (`out/htc-m7/qemu-lm3630a/`) | ✅, nur für Tests |

Die Compiler-Warnungen des Builds stammen alle aus vorhandenen Treibern des
Forks (jflte-Panel, `pinctrl-ssbi-mpp`), keine aus den FalloutOS-Patches.

## 5.2 Was „reproduzierbar“ hier heißt

- Jede Eingabe ist in `sources.lock` (gemeinsam) bzw.
  `devices/htc-m7/sources.lock` (M7) über einen git-Commit oder eine
  Prüfsumme festgelegt. Die Skripte brechen bei Abweichungen ab.
- Alle Zeitstempel kommen aus `SOURCE_DATE_EPOCH` (Commitdatum des Kernels),
  Benutzer und Host sind fest (`KBUILD_BUILD_*`), `LC_ALL=C`, `TZ=UTC`.
- Der Kernel wird vor jedem Build auf `KERNEL_COMMIT` zurückgesetzt, die
  Patches aus `devices/htc-m7/kernel/patches/` werden mit `git am` angewendet.
  `LOCALVERSION=` verhindert das „+“ für einen ungetaggten Baum.
- `-fdebug-prefix-map` für Quell- und Objektverzeichnis: Die Debug-Info (und
  damit die Build-ID, die im zImage landet) hängt nicht davon ab, wo gebaut
  wird. Ohne das unterschieden sich zwei Builds in genau zwei 20-Byte-Stellen.
- Kein zufälliger Modul-Signaturschlüssel (der öffentliche Teil landet sonst in
  `vmlinux`), siehe Config-Fragment.
- initramfs: eigener newc-Writer (`scripts/mkcpio.py`) mit festen Rechten,
  Besitzern, Inodes und Zeitstempeln. Damit entstehen Geräteknoten ohne
  Root-Rechte, und das Ergebnis hängt nicht von der `umask` ab.
- Boot-Image: eigener v0-Packer (`scripts/bootimg.py`, Header wie AOSP
  mkbootimg v0, 1632 Bytes, SHA-1-ID). `bootimg.py info` zerlegt und prüft ein
  Image.

Geprüft: Zwei Builds in `work/build/linux` und `work/build/linux-repro`
ergeben dasselbe `zImage-dtb` (sha256 `9a011f12…`, Stand Patches 0001–0008).

## 5.3 Vertrauenskette der Downloads

| Eingabe | Prüfung |
|---|---|
| pmaports | git-Commit `3156402c`; Config zusätzlich per sha512 aus dem APKBUILD |
| Kernel | git-Commit `9e451475` (shallow fetch per Hash) |
| Cross-GCC 15.2.0 (kernel.org crosstool) | `sha256sums.asc` mit GPG-Signatur „Kernel.org checksum autosigner“ `B8868C80…589DA6B1`, Schlüssel aus `git.kernel.org/…/pgpkeys.git`; dann sha256 |
| busybox-static 1.37.0-6+b9 (Debian 13, armhf) | `InRelease` mit VALIDSIG Debian Stable Release Key 13 `41587F7D…B2C39DE4` (Fingerprint auf ftp-master.debian.org/keys.html) → sha256 `Packages.xz` → sha256 `.deb` → sha256 Binary; Fallback snapshot.debian.org |
| QEMU 11.1.3 (nur Tests) | GPG-Signatur des QEMU-Release-Schlüssels `CEACC9E1…F108B584` (laut qemu.org/download), dann sha256 |

Warum nicht Alpine-busybox? Alpine baut busybox ohne `devmem`, `telnetd` und
`udhcpd` (beides nur im dynamischen `busybox-extras`). Geprüft in
`aports/main/busybox/busyboxconfig`.

## 5.4 Abhängigkeiten

Host (Ubuntu 24.04 getestet): `sh`, `git`, `curl`, `gpg`, `make`, `gcc`
(Host-Werkzeuge des Kernels), `bc`, `bison`, `flex`, `perl`, `python3` (≥ 3.8),
`openssl`/`libssl-dev`, `ar` (binutils), `tar`, `xz`, `gzip`, `cpio`,
`sha256sum`/`sha512sum`. Kein Root nötig.

Für die Offline-Tests zusätzlich: `ninja`, `libglib2.0-dev`, `zlib1g-dev`
(QEMU-Build), `cpp` (Test-DTBs des LM3630A-Tests), optional `dt-schema` in
einer venv für `dtbs_check`.

Zielgerät: HTC One M7 mit entsperrtem Bootloader (htcdev). Zum Testen auf dem
Host: `fastboot` (Paket `android-tools-fastboot` / `fastboot`).

Unterschied zu pmaports: pmaports baut den Kernel mit clang/LLVM, diese
Skripte mit GCC 15.2. Die pmaports-Config wird per `olddefconfig` angepasst
(`CC_IS_GCC`). Der Build über pmbootstrap (`devices/htc-m7/pmaports/`) ist
davon unabhängig und nutzt weiter clang.

## 5.5 Nura/pmbootstrap (Stufe 4)

```sh
cd "$(pmbootstrap config aports)"
git am /pfad/zu/FalloutOS/devices/htc-m7/pmaports/*.patch
pmbootstrap init        # Gerät: htc-m7, UI: none
pmbootstrap build linux-postmarketos-qcom-apq8064 device-htc-m7
```

Nicht ausgeführt: pmbootstrap braucht sudo. Langfristig baut das M7 wie der
Pi 3B mit dem gemeinsamen Image-Builder (`scripts/pmos-image.sh`), der ohne
Root auskommt; siehe [../architektur.md](../architektur.md).
