# FalloutOS

[English](#english) · [Deutsch](#deutsch)

---

## English

FalloutOS is a minimal, shell-based operating system for older smartphones
and small boards, based on postmarketOS (renamed **Nura** in September 2026).
No X11, no Wayland, no window manager: boot loader → Linux kernel → display →
Linux TTY → FalloutOS session.

One **core** (`core/`) is identical on every device: it detects the hardware
at boot from the device tree, loads the matching hardware profile and starts
the session on the main console (autologin; `fallout-ui` if installed,
otherwise a shell). Each device only adds hardware configuration under
`devices/<codename>/`. Details: [docs/architektur.md](docs/architektur.md)
(German).

### Devices

| Device | Codename | State | Tested on hardware |
|---|---|---|---|
| Raspberry Pi 3 Model B | `rpi3b` | SD card image: pmOS/Nura edge, mainline Linux 6.18 LTS, bit-for-bit reproducible, boots in QEMU `raspi3b` (19/19 checks) | no |
| HTC One (M7) | `htc-m7` | stage 1 bring-up: mainline Linux 7.2 with a new device tree, boot.img; hboot handoff and userspace tested in QEMU, device tree cross-checked against the vendor kernel | no |

The Pi is the safe test device (everything lives on the SD card). The M7 work
found and fixed a kernel decompressor bug that would have put the kernel into
the phone's TrustZone/SMEM memory ([docs/htc-m7/07-offline-tests.md](docs/htc-m7/07-offline-tests.md)).

### Build and test

```sh
scripts/fetch-tools.sh     # once: signing keys, apk.static, QEMU (all verified)
scripts/build.sh           # all devices (or: scripts/build.sh rpi3b)
scripts/test.sh            # offline tests: core, tools, htc-m7, rpi3b (~3 min)
```

No root needed: the pmOS rootfs is built in a user namespace, foreign
architecture package scripts run through that namespace's own binfmt_misc with
a static QEMU. Results go to `out/<codename>/`, sources, caches and tools to
`work/` (both ignored by git). Every input is pinned in `sources.lock`,
`devices/*/sources.lock` or `devices/*/packages.lock`.

Write the Pi image to an SD card with the graphical tool `tools/sd-flasher/falloutos-flasher`
([docs/sd-flasher.md](docs/sd-flasher.md)) or by hand ([docs/rpi3b/README.md](docs/rpi3b/README.md)).
Test the M7 in RAM only, without writing anything:
`fastboot boot out/htc-m7/boot-htc-m7-stage1.img`; read
[docs/htc-m7/06-testplan.md](docs/htc-m7/06-testplan.md) first.

### Layout

| Path | Content |
|---|---|
| `core/` | FalloutOS core: packages, rootfs files, setup, hardware detection, session, tests |
| `devices/rpi3b/` | Raspberry Pi 3B: device config, profile, packages + lock, boot files, QEMU test |
| `devices/htc-m7/` | HTC One M7: kernel patches and config, stage-1 initramfs, pmaports patches, build scripts, offline tests |
| `scripts/` | device-independent tools: build/test entry points, rootless pmOS image builder, package lock, boot image and cpio writers |
| `tools/sd-flasher/` | graphical SD card writer (GTK 3, udisks2) |
| `docs/` | architecture, per-device documentation (German) |
| `sources.lock` | pinned inputs shared by all devices |

---

## Deutsch

FalloutOS ist ein minimales, shell-basiertes Betriebssystem für ältere
Smartphones und kleine Boards auf Basis von postmarketOS (seit September 2026
**Nura**). Kein X11, kein Wayland, kein Window Manager: Bootloader →
Linux-Kernel → Display → Linux-TTY → FalloutOS-Session.

Ein **Core** (`core/`) ist auf jedem Gerät identisch: Er erkennt die Hardware
beim Booten über den Device Tree, lädt das passende Hardwareprofil und startet
die Session auf der Hauptkonsole (Autologin; `fallout-ui`, falls installiert,
sonst eine Shell). Jedes Gerät bringt unter `devices/<codename>/` nur seine
Hardwarekonfiguration mit. Details: [docs/architektur.md](docs/architektur.md).

### Geräte

| Gerät | Codename | Stand | Auf Hardware getestet |
|---|---|---|---|
| Raspberry Pi 3 Model B | `rpi3b` | SD-Karten-Image: pmOS/Nura edge, Mainline-Linux 6.18 LTS, bitidentisch reproduzierbar, bootet in QEMU `raspi3b` (19/19 Prüfungen) | nein |
| HTC One (M7) | `htc-m7` | Stufe 1: Mainline-Linux 7.2 mit neuem Device Tree, boot.img; hboot-Übergabe und Userspace in QEMU getestet, Device Tree gegen den HTC-Kernel abgeglichen | nein |

Der Pi ist das gefahrlose Testgerät (alles liegt auf der SD-Karte). Beim M7
wurde ein Fehler im Kernel-Decompressor gefunden und behoben, der den Kernel in
den TrustZone/SMEM-Speicher des Telefons entpackt hätte
([docs/htc-m7/07-offline-tests.md](docs/htc-m7/07-offline-tests.md)).

### Bauen und testen

```sh
scripts/fetch-tools.sh     # einmal: Schlüssel, apk.static, QEMU (alles geprüft)
scripts/build.sh           # alle Geräte (oder: scripts/build.sh rpi3b)
scripts/test.sh            # Offline-Tests: core, tools, htc-m7, rpi3b (~3 min)
```

Kein Root nötig: Das pmOS-Rootfs entsteht in einem User-Namespace, Paket-
Skripte der Zielarchitektur laufen über eine eigene binfmt_misc-Instanz mit
einem statischen QEMU. Ergebnisse landen in `out/<codename>/`, Quellen, Caches
und Werkzeuge in `work/` (beide von git ignoriert). Jede Eingabe ist in
`sources.lock`, `devices/*/sources.lock` oder `devices/*/packages.lock`
gepinnt.

Pi-Image auf eine SD-Karte schreiben: mit dem grafischen Werkzeug `tools/sd-flasher/falloutos-flasher`
([docs/sd-flasher.md](docs/sd-flasher.md)) oder von Hand ([docs/rpi3b/README.md](docs/rpi3b/README.md)).
M7 nur im RAM testen, ohne etwas zu schreiben:
`fastboot boot out/htc-m7/boot-htc-m7-stage1.img`; vorher
[docs/htc-m7/06-testplan.md](docs/htc-m7/06-testplan.md) lesen.

### Aufbau

| Pfad | Inhalt |
|---|---|
| `core/` | FalloutOS-Core: Pakete, Rootfs-Dateien, Einrichtung, Geräteerkennung, Session, Tests |
| `devices/rpi3b/` | Raspberry Pi 3B: Gerätekonfiguration, Profil, Pakete + Lock, Boot-Dateien, QEMU-Test |
| `devices/htc-m7/` | HTC One M7: Kernel-Patches und -Config, Stufe-1-initramfs, pmaports-Patches, Build-Skripte, Offline-Tests |
| `scripts/` | gerätunabhängige Werkzeuge: Build-/Test-Einstieg, pmOS-Image-Builder ohne Root, Paket-Lock, Boot-Image- und cpio-Writer |
| `tools/sd-flasher/` | grafisches Werkzeug zum Beschreiben der SD-Karte (GTK 3, udisks2) |
| `docs/` | Architektur, Dokumentation je Gerät |
| `sources.lock` | gemeinsame gepinnte Eingaben |

---

License: AGPL-3.0, see [LICENSE](LICENSE). Patches against upstream projects keep the
upstream license (Linux: GPL-2.0-only, pmaports: MIT).
