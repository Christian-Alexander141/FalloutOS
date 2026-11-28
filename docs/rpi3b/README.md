# Raspberry Pi 3 Model B (rpi3b) – Testgerät für FalloutOS

Stand: 2026-11-28. Geräteschicht: [`devices/rpi3b/`](../../devices/rpi3b/).
Gemeinsame Architektur: [../architektur.md](../architektur.md).

Zweck: ein zweites, gefahrloses Testgerät neben dem HTC One M7. Der Pi hat
keinen internen Speicher; alles liegt auf der SD-Karte, und sein Boot-ROM
liest immer zuerst die Karte. Ein fehlerhaftes Image lässt sich durch neues
Beschreiben der Karte ersetzen, das Board kann dadurch nicht unbrauchbar
werden.

## Ergebnis in Kürze

| | Stand |
|---|---|
| Basis | postmarketOS/Nura edge (pmaports `3156402c`), 141 Pakete, kein UI-Paket |
| Kernel | Mainline, `linux-postmarketos-lts` **6.18.65** (generischer pmOS-Kernel), Device Tree `bcm2837-rpi-3-b.dtb` aus demselben Paket |
| Boot | Pi-GPU-Firmware → rohes arm64-`Image` + pmOS-initramfs (kein U-Boot) |
| Start | TTY, Autologin `falloutos` auf tty1, Session startet `fallout-ui` oder eine Shell; Login-Prompt auf der seriellen Konsole |
| Image | `out/rpi3b/falloutos-rpi3b.img`, 2 GiB (321 MiB belegt, xz ≈ 115 MiB), **bitidentisch reproduzierbar** |
| Build | ohne Root, ohne pmbootstrap; offline aus einem gepinnten Paket-Schnappschuss |
| Getestet | in QEMU `raspi3b`: 19/19 Prüfungen (s. u.) |
| **Auf Hardware getestet** | **nein** |

## Build

```sh
scripts/fetch-tools.sh          # einmal: Schlüssel, apk.static, QEMU (alles geprüft)
scripts/build.sh rpi3b          # bzw. devices/rpi3b/build.sh   (~1 min)
scripts/test.sh rpi3b           # Boot-Test in QEMU raspi3b    (~1,5 min)
```

Pakete aktualisieren (bewusster Schritt, ändert `devices/rpi3b/packages.lock`):

```sh
scripts/pmos-lock.py rpi3b
```

Ablauf von `scripts/pmos-image.sh rpi3b` (Details in
[../architektur.md](../architektur.md#build)):

1. Paket-Schnappschuss gegen `packages.lock` prüfen (3 signierte Indizes,
   141 Pakete, jeweils sha256)
2. in einem User-Namespace: leeres Rootfs, Geräteschicht (deviceinfo,
   boot-deploy-Hook, Kernel-Kommandozeile), `apk add` offline; Abgleich, dass
   genau die gepinnten Pakete installiert sind
3. Core (`core/rootfs`, `core/setup.sh`), alle Geräteprofile,
   `devices/rpi3b/setup.sh`, `/etc/fstab` mit festen UUIDs
4. `mkinitfs` → boot-deploy → Hook `50-falloutos-rpi3b-kernel` (rohes Image,
   DTB), `cmdline.txt`
5. FAT32-Boot-Partition (512 MiB) und ext4-Root, MBR, alles mit festen
   Zeitstempeln und IDs

### Abhängigkeiten (Host)

Ubuntu 24.04 getestet, **kein Root**: `unshare` und `newuidmap`/`newgidmap`
(util-linux, uidmap) mit Einträgen in `/etc/subuid` und `/etc/subgid`;
unprivilegierte User-Namespaces erlaubt
(`kernel.apparmor_restrict_unprivileged_userns=0` oder ein passendes
AppArmor-Profil); Linux ≥ 6.7 (binfmt_misc pro Namespace); `mke2fs`/`debugfs`/
`dumpe2fs` (e2fsprogs), `mkfs.vfat` (dosfstools ≥ 4.2, `--invariant`),
`mtools`, `sfdisk`, `python3`, `openssl`, `git`, `curl`, `gpg`. Für den QEMU-Bau
zusätzlich `ninja`, `cc`, glib und zlib (inkl. statischer Bibliotheken für
`qemu-aarch64`).

## Auf die SD-Karte schreiben

Am einfachsten mit dem grafischen Werkzeug, das Karte und Image prüft und
interne Laufwerke gar nicht erst anbietet ([../sd-flasher.md](../sd-flasher.md)):

```sh
tools/sd-flasher/falloutos-flasher
```

Oder von Hand. Das schreibt **nur die SD-Karte**, nicht den Pi. Gerätenamen vorher mit
`lsblk` prüfen; ein falsches `of=` überschreibt eine andere Platte.

```sh
(cd out/rpi3b && sha256sum -c falloutos-rpi3b.img.sha256)
sudo dd if=out/rpi3b/falloutos-rpi3b.img of=/dev/sdX bs=4M conv=fsync status=progress
```

Beim ersten Start wächst die Root-Partition auf die Kartengröße.

## Testplan auf Hardware

| Schritt | Wie | Erwartung |
|---|---|---|
| P1 serielle Konsole | USB-UART-Adapter mit **3,3 V** (nicht 5 V): GPIO 14/TXD (Pin 8) an RX des Adapters, GPIO 15/RXD (Pin 10) an TX, GND (Pin 6); `picocom -b 115200 /dev/ttyUSB0` | Kernelmeldungen, dann `falloutos login:` |
| P2 HDMI + USB-Tastatur | Monitor und Tastatur anschließen, booten | nach dem Kernel-Log Autologin auf tty1, Hinweis „fallout-ui is not installed yet“, Shell |
| P3 Erkennung | `cat /run/falloutos/device.env` | `FALLOUTOS_DEVICE=rpi3b`, `dt:raspberrypi,3-model-b` |
| P4 Root-Größe | `df -h /` | ≈ Kartengröße |
| P5 Ethernet | Kabel, dann `ip a` | Ethernet-Schnittstelle (smsc95xx) mit Link; DHCP-Client ist noch nicht eingerichtet |

Fällt P2 aus, aber P1 geht: vc4 (HDMI) ist das Problem, siehe Annahme A6.

## Was der QEMU-Test prüft – und was nicht

`devices/rpi3b/scripts/qemu-boot.py` startet das Image in QEMUs Maschine
`raspi3b` (SoC mit UARTs, SD-Controller, Mailbox, GPIO, Timer,
Interrupt-Controller; keine GPU-Firmware, kein HDMI). Kernel, DTB und
initramfs kommen aus der Boot-Partition des Images, die Kommandozeile aus
dessen `cmdline.txt`; die SD-Karte ist eine 4-GiB-Kopie des Images. Über
`ttyS1` meldet sich der Test als `falloutos` an.

Bestanden (19/19): Kernel 6.18, Modell aus dem DTB, Root = `mmcblk0p2` (ext4),
`/boot` = `mmcblk0p1`, Root auf Kartengröße gewachsen, Gerät `rpi3b` über den
Device Tree erkannt, Profil geladen, Autologin auf tty1, Session gestartet
(Fallback-Shell als `falloutos` auf tty1), `XDG_RUNTIME_DIR`, OpenRC-User-
Dienste, kein USB-Gadget-DHCP, `falloutos-device` gestartet, keine
abgestürzten Dienste, Build-Info.

Nicht abgedeckt: GPU-Firmware und `config.txt`/`usercfg.txt` (QEMU lädt den
Kernel selbst), HDMI/vc4, USB, Ethernet, WLAN, echte SD-Karten-Zeitverhalten.

## Upstream geprüft (2026-11-28)

| Quelle | Befund |
|---|---|
| pmaports `main` @ `3156402c` (2026-11-27) | `channels.cfg`: `edge` empfohlen; `v26.06` = aktuelles Release (Alpine 3.24) |
| `device/downstream/device-raspberry-pi3` | „Raspberry Pi 3B/3B+“, aarch64, pkgver 6; hängt an `linux-rpi` (Downstream-Kernel), `raspberrypi-bootloader`, `bluetooth-raspberry-pi`; `usercfg.txt` mit `dtoverlay=vc4-fkms-v3d` (für weston/wayland), `gpu_mem=256` |
| `device/archived/device-raspberry-pi` | archiviert |
| generische Kernel | `linux-postmarketos-lts` 6.18.65, `-stable` 7.3.6, `-mainline` 7.4-rc4; aarch64-Config mit `ARCH_BCM2835`, `MMC_BCM2835`, `DRM_VC4`, `USB_DWC2`, `USB_NET_SMSC95XX`, `BRCMFMAC` |
| Binär-Repo | `mirror.postmarketos.org` → `mirror.nura.eco`; `main` = `master` = edge; `v26.06` ohne Downstream-Geräte (kein `device-raspberry-pi3`), LTS dort 6.18.35 |
| `postmarketos-base` 80 | busybox, OpenRC (über `postmarketos-base-openrc`), eudev, openssh-server-pam, zram, pmOS-initramfs; kein X11/Wayland/mesa |
| Paketsignaturen | pmOS-Pakete mit kurzlebigen Build-Schlüsseln (`pmos@local-…`), Index mit `build.postmarketos.org`; Alpine mit `alpine-devel@…` |
| pmbootstrap @ `6ef6546f` (2026-11-26) | braucht sudo; `apk_tools_min_version` edge = 3.0.11-r0; Schlüsselablage `pmb/data/keys` |
| Alpine edge | `apk-tools-static` 3.0.11-r0, `raspberrypi-bootloader` 1.20260915-r0, `agetty` 2.42.4, `kbd` 2.10.0, `pam-rundir` 1.0.0 |

## Annahmen und Entscheidungen

| # | Annahme / Entscheidung | Begründung | Risiko |
|---|---|---|---|
| A1 | Kanal **edge**, nicht v26.06 | v26.06 enthält keine Downstream-Geräte und keine `testing`-Kernel; das M7 braucht edge. Gleicher Kanal = gleicher Core | edge bricht gelegentlich; abgefangen durch Lock + Schnappschuss |
| A2 | `linux-postmarketos-lts` (6.18) statt `-stable` (7.3) | weniger Änderungen; beide enthalten alle Pi-3B-Treiber | – |
| A3 | `device-raspberry-pi3` nicht installiert, sondern übernommen, soweit möglich | es zieht den Downstream-Kernel `linux-rpi`. Übernommen: `deviceinfo` (Kernel/DTB angepasst), Kernel-Kommandozeile, Grundgerüst der `usercfg.txt`. Weggelassen: `vc4-fkms`-Overlay und `gpu_mem=256` (Desktop/weston), NetworkManager-Konfiguration, Bluetooth-Paket, `dwc_otg`-Parameter (gibt es unter Mainline nicht) | – |
| A4 | Firmware startet den Kernel direkt (kein U-Boot/EFI); das rohe `Image` wird bei jedem Kernel-Update von einem boot-deploy-Hook aus dem EFI-zboot-`vmlinuz` gelöst | die Firmware kann kein EFI-zboot; U-Boot wäre eine weitere Komponente | Firmware-Lade-Verhalten nur auf Hardware prüfbar (P1) |
| A5 | Mainline-DTB `bcm2837-rpi-3-b.dtb` per `device_tree=`, keine `dtoverlay`/`dtparam` | Overlays der Firmware zielen auf den Downstream-DT | – |
| A6 | HDMI-Konsole über vc4 (Modul, lädt eudev) | so arbeitet Mainline; ob die Firmware zusätzlich einen simplefb übergibt, ist ungeprüft | bis vc4 geladen ist, möglicherweise nur serielle Ausgabe; falls vc4 scheitert, kein HDMI (P2) |
| A7 | serielle Konsole `ttyS1` (Mini-UART, GPIO 14/15) mit `enable_uart=1` | die PL011 gehört unter Mainline dem Bluetooth-Chip | – |
| A8 | pmOS-initramfs mit `pmos.force-partition-resize` | findet Partitionen per UUID, vergrößert Root auf Kartengröße | – |
| A9 | alle Karten tragen dieselben UUIDs | Reproduzierbarkeit | zwei FalloutOS-Karten gleichzeitig an einem Rechner sind verwechselbar |
| A10 | `falloutos` ohne Passwort, nicht in `wheel`; sshd läuft (pmOS-Standard), lässt ohne Passwort/Schlüssel niemanden herein | Autologin-TTY wie gewünscht, kein Root ohne Passwort | wer vor dem Gerät sitzt, hat eine Shell (wie bei jedem Autologin) |
| A11 | kein WLAN/Bluetooth-Firmware-Paket | nicht-freie Firmware, für eine TTY nicht nötig | WLAN fehlt bis `linux-firmware-brcm` + NVRAM ergänzt sind |
| A12 | keine Uhr: der Pi hat keine RTC, NTP ist nicht eingerichtet | Basissystem-Thema | Zeit beginnt bei 1970 bis zur Einrichtung |
| A13 | Netzwerk (DHCP-Client) nicht eingerichtet | Basissystem-Thema | Ethernet-Link ja, Adresse erst nach Einrichtung |

## Dateien

| Datei | Inhalt |
|---|---|
| `device.conf` | Architektur, Build-Backend, Image-Layout, feste IDs |
| `packages` / `packages.lock` | Kernel + Firmware; vollständiger gepinnter Paketsatz |
| `profile.conf` | Laufzeitprofil für die Geräteerkennung |
| `rootfs/usr/share/deviceinfo/deviceinfo` | pmOS-deviceinfo (Mainline) |
| `rootfs/usr/lib/kernel-cmdline.d/10-falloutos-rpi3b.conf` | Konsolen, Root-Vergrößerung |
| `rootfs/usr/share/boot-deploy/hooks/50-falloutos-rpi3b-kernel` | rohes Kernel-Image + DTB für die Firmware |
| `boot/usercfg.txt` | Firmware-Einstellungen (wird von `config.txt` eingebunden) |
| `setup.sh` | schaltet den USB-Gadget-DHCP ab (der Pi 3B hat keinen Gadget-Port) |
| `scripts/qemu-boot.py`, `test.sh` | Boot-Test in QEMU raspi3b |
