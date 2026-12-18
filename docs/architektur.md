# FalloutOS – Architektur

Stand: 2026-12-18.

FalloutOS besteht aus einem **Core**, der auf jedem Gerät identisch ist, und
einer **Geräteschicht** pro Gerät, die nur Hardwarekonfiguration enthält. Der
Core kennt kein Gerät beim Namen; welches Gerät vorliegt, erkennt er beim
Booten selbst. Ein neues Gerät hinzuzufügen heißt, ein Verzeichnis unter
`devices/` anzulegen, ohne `core/` zu ändern.

```
core/                       identisch auf jedem Gerät
  packages                  Pakete über pmOS/Nura-Basis (OpenRC, kein UI-Paket)
  setup.sh                  Einrichtung im Rootfs beim Build (Benutzer, Konsolen, Dienste)
  rootfs/                   Dateien, die in jedes Image kommen
  profiles/generic/         Fallback-Profil
  tests/run.sh              Tests der Core-Skripte auf dem Host
devices/<codename>/         nur Hardware
  device.conf               Architektur, Build-Backend, Image-Layout
  profile.conf              Laufzeitprofil (Erkennungsmerkmale, Konsole, Eingabe)
  packages, packages.lock   Kernel/Firmware-Pakete; gepinnter Paketsatz
  rootfs/, boot/, setup.sh  gerätespezifische Dateien und Einrichtung
  build.sh, test.sh         Einstieg für Build und Offline-Tests
scripts/                    gerätunabhängige Werkzeuge
  build.sh, test.sh         alle oder ausgewählte Geräte bauen/testen
  fetch-tools.sh            apk.static, Schlüssel, QEMU (alles signaturgeprüft)
  pmos-lock.py              Paketsatz auflösen und pinnen
  pmos-image.sh             Rootfs + SD-/NBD-Image ohne Root
  m1n1-payload.py           Apple-Payloads bauen und byteweise prüfen
sources.lock                gemeinsame gepinnte Eingaben
```

Geräte heute:

| Gerät | Codename | Build-Backend | Stand |
|---|---|---|---|
| Raspberry Pi 3 Model B | `rpi3b` | `pmos-sdcard` (gemeinsamer Image-Builder) | Image gebaut, bitidentisch reproduzierbar, in QEMU raspi3b getestet; Hardware offen. [rpi3b/README.md](rpi3b/README.md) |
| HTC One (M7) | `htc-m7` | `bringup` (Stufe 1: Kernel + initramfs als `boot.img`) | offline getestet; Hardware offen. [htc-m7/README.md](htc-m7/README.md) |
| Apple iPhone 6s | `apple-n71` | `pmos-apple-netboot` (NBD + m1n1, 16K) | Build und Offline-Tests bestanden; Hardware offen. [apple-n71/README.md](apple-n71/README.md) |
| Apple iPhone 5s | `apple-n51` | `pmos-apple-netboot` (NBD + m1n1, 4K) | Build und Offline-Tests bestanden; Hardware offen. [apple-n51/README.md](apple-n51/README.md) |

## Ablauf beim Booten (Core)

1. pmOS-initramfs findet Boot- und Root-Partition (UUID aus der
   Kommandozeile, sonst Label `pmOS_boot`/`pmOS_root`), vergrößert die
   Root-Partition beim ersten Start und wechselt ins Rootfs.
2. OpenRC, Runlevel `boot`: **`falloutos-device`** ruft
   `/usr/libexec/falloutos/detect-device --write` auf und schreibt
   `/run/falloutos/device` und `/run/falloutos/device.env`; danach
   `apply-profile` (Konsolenschrift, Tastaturbelegung, fbcon-Drehung, falls
   das Profil sie setzt).
3. `init` startet aus `/etc/inittab`:
   - `console-getty`: `agetty --autologin falloutos` auf der Hauptkonsole des
     Profils (`FALLOUTOS_CONSOLE`, meist `tty1`)
   - `serial-getty`: normaler Login auf der Debug-Konsole des Profils
     (`FALLOUTOS_SERIAL`, z. B. `ttyS1:115200` beim Pi, `ttyGS0` beim M7),
     sonst nichts
4. Nach dem Autologin startet `/etc/profile.d/falloutos-session.sh` auf der
   Hauptkonsole die **Session** `/usr/libexec/falloutos/session`.

Bei `pmos-apple-netboot` kommt vor Schritt 1 der pmOS-Netboot-Hook zum Zug:
Er stellt das USB-Netzwerk her, verbindet `/dev/nbd0` mit dem Host und mountet
die Partitionen des bereitgestellten Images. Die Apple-Images werden daher
nicht geflasht und die Root-Partition nicht vergrößert. Der Boot ist tethered;
nach einem Neustart sind DFU/PongoOS, m1n1 und der NBD-Server erneut nötig.

## Geräteerkennung

`detect-device` prüft der Reihe nach:

1. Kernel-Kommandozeile `falloutos.device=<codename>` (manuell, zum Testen)
2. Device Tree: `/proc/device-tree/compatible` gegen `FALLOUTOS_MATCH_DT`
   aller Profile; der spezifischste Eintrag (der erste) gewinnt
3. DMI (`sys_vendor:product_name`) gegen `FALLOUTOS_MATCH_DMI` (für spätere
   x86-Geräte)
4. sonst `generic`

Jedes Image enthält die Profile **aller** Geräte, damit die Erkennung
tatsächlich entscheidet und nicht ein Image fest an ein Gerät gebunden ist.
Kernel und Boot-Dateien sind trotzdem pro Gerät verschieden (Architektur,
Bootloader).

Profilschlüssel (`devices/<codename>/profile.conf`, alle optional außer den
ersten beiden):

| Schlüssel | Bedeutung | rpi3b | htc-m7 |
|---|---|---|---|
| `FALLOUTOS_DEVICE_NAME` | Anzeigename | Raspberry Pi 3 Model B | HTC One (M7) |
| `FALLOUTOS_MATCH_DT` | Device-Tree-Compatibles | `raspberrypi,3-model-b` | `htc,m7` |
| `FALLOUTOS_MATCH_DMI` | `vendor:product` | – | – |
| `FALLOUTOS_CONSOLE` | Hauptkonsole mit Autologin | `tty1` | `tty1` |
| `FALLOUTOS_INPUT` | `keyboard` oder `touch` | `keyboard` | `touch` |
| `FALLOUTOS_SERIAL` | Debug-Login `<tty>:<baud>` | `ttyS1:115200` | `ttyGS0:115200` |
| `FALLOUTOS_CONSOLE_FONT` | kbd-Schrift | – | `ter-v32n` (vorläufig) |
| `FALLOUTOS_KEYMAP` | kbd-Belegung | – | – |
| `FALLOUTOS_FBCON_ROTATE` | fbcon-Drehung | – | – |

Die Apple-Profile ergänzen die Tabelle nicht um gerätespezifische Core-Logik:
`apple-n71` matcht `apple,n71 apple,n71m`, `apple-n51` matcht
`apple,n51 apple,n53`. Beide nutzen `tty1` für die Hauptsession und
`ttySAC0:115200` für die serielle Konsole. `FALLOUTOS_INPUT=touch` bezeichnet
hier die Geräteklasse für eine spätere UI, nicht einen bereits funktionierenden
Touchscreen-Treiber.

## Schnittstelle für fallout-ui

Die Session startet `fallout-ui` (Name in `core.conf`: `FALLOUTOS_UI`) aus
`PATH`, als Benutzer `falloutos`, auf der Hauptkonsole. Ist es nicht
installiert, startet eine Shell mit Hinweis. Beendet sich `fallout-ui`, folgt
eine Shell; `exit` beendet den Login, `init` startet den Getty neu, der
Autologin startet die Session wieder.

Umgebung für `fallout-ui`:

| Variable | Inhalt |
|---|---|
| `FALLOUTOS_DEVICE` | Codename des erkannten Geräts |
| `FALLOUTOS_DEVICE_NAME` | Anzeigename |
| `FALLOUTOS_INPUT` | `keyboard` / `touch` |
| `FALLOUTOS_PROFILE` | Pfad des Profils, für weitere Schlüssel |
| `FALLOUTOS_SESSION=1` | gesetzt innerhalb der Session |
| `XDG_RUNTIME_DIR` | `/run/user/10000` (pam_rundir) |

Protokoll: `/run/falloutos/session/log` und Syslog (`logread`, Tag
`falloutos-session`). Installieren lässt sich `fallout-ui` später als Paket
oder einfach als ausführbare Datei in `/usr/local/bin/`; der Core muss dafür
nicht geändert werden. OpenRC-User-Dienste laufen (openrc-user + pam_rundir),
falls `fallout-ui` später als überwachter Dienst laufen soll.

Benutzer `falloutos` (UID 10000 wie der pmbootstrap-Standardbenutzer): ohne
Passwort, nur lokale Konsolen-Anmeldung (sshd lehnt leere Passwörter ab), nicht
in `wheel` (kein sudo/doas ohne vorher gesetztes Passwort). Gruppen: `audio`,
`input`, `netdev`, `plugdev`, `video`.

## Build

```sh
scripts/fetch-tools.sh      # einmal
scripts/pmos-lock.py rpi3b  # nur zum Aktualisieren der Pakete
scripts/pmos-lock.py apple-n71  # ebenso für apple-n51
scripts/build.sh [gerät…]   # alle oder ausgewählte Geräte
scripts/test.sh [core|gerät…]
```

Der gemeinsame Image-Builder (`scripts/pmos-image.sh`) braucht **kein Root**.
Er macht dasselbe wie `pmbootstrap install`, nur in einem User-Namespace:

| Schritt | pmbootstrap | FalloutOS |
|---|---|---|
| Rechte | sudo, chroot | User-Namespace mit Sub-UIDs (`newuidmap`), chroot darin |
| Fremdarchitektur | binfmt_misc des Hosts + qemu-user | eigene binfmt_misc-Instanz des Namespaces (Kernel ≥ 6.7) + statisches `qemu-aarch64`, aus signierter QEMU-Quelle gebaut |
| Pakete | apk.static gegen die Mirrors | apk.static, offline aus einem Schnappschuss (signierte Indizes + Paketdateien, in `packages.lock` per sha256 gepinnt) |
| Schlüssel | `pmb/data/keys` | dieselben, pmbootstrap @ `6ef6546f` |
| Partitionen | losetup, mkfs, mount | Dateisystem-Images: `mkfs.vfat --invariant` + mtools, `mke2fs -d`, `sfdisk` auf eine Datei |

Reproduzierbar: gleiche `packages.lock` + gleicher Schnappschuss → bitgleiches
Image. Zeitstempel = neueste Paket-Buildzeit (`SOURCE_DATE_EPOCH` in der
Lock-Datei), feste UUIDs, `mke2fs`-Zeitstempel per `debugfs` normalisiert
(`scripts/ext4-fix-times.py`), `/var/log/apk.log` entfernt. Geprüft für
`rpi3b`: zwei Builds, identisches sha256.

Grenze: Die Mirrors liefern nur den aktuellen Index und löschen alte
Paketversionen. Ein Build aus einer alten Lock-Datei braucht deshalb den
Schnappschuss `work/cache/apk/` (aufbewahren oder archivieren). Neu auflösen
(`pmos-lock.py`) ist ein bewusster Schritt, dessen Ergebnis als geänderte
`packages.lock` sichtbar wird.

Standardmäßig liegt der Schnappschuss unter `work/cache/apk/<arch>/`. Ein Gerät
kann mit `APK_SNAP_DIR=<name>` in `device.conf` einen eigenen Pfad
`work/cache/apk/<name>/` wählen. Das nutzen beide Apple-Geräte, damit das
Auflösen ihrer aktuellen Paketindizes die älteren Pi-Locks und deren
Offline-Schnappschuss nicht verändert. `APK_SNAP_DIR` ist ein einfacher
Verzeichnisname ohne `/`.

## Ein Gerät hinzufügen

1. `devices/<codename>/device.conf` (Architektur, `DEVICE_BUILD`, Layout)
2. `devices/<codename>/profile.conf` (mindestens `FALLOUTOS_MATCH_DT`)
3. `packages` (Kernel, Firmware), gegebenenfalls `rootfs/`, `boot/`, `setup.sh`
4. `scripts/pmos-lock.py <codename>`, dann `scripts/build.sh <codename>`
5. `test.sh` mit dem, was sich ohne Gerät prüfen lässt

## Apple iPhone 6s und 5s: Netboot-Backend

`pmos-apple-netboot` verwendet denselben rootless Rootfs- und Image-Builder wie
`pmos-sdcard`. Das Ergebnis ist ein MBR-Image mit `pmOS_boot` und `pmOS_root`,
das der Host über NBD bereitstellt, sowie `m1n1-linux.bin` für PongoOS und
`m1n1-linux.macho` für remote_boot. Es ist kein Image für den internen
Flash-Speicher. `scripts/m1n1-payload.py` prüft Kernel, gzip-/xz-initramfs,
DTB-Compatibles und Kommandozeile und baut beide Payload-Formate reproduzierbar.

Die Device-Tree-Listen enthalten alle Varianten des jeweiligen Modells:

| FalloutOS-Codename | Modell | DTBs / Compatibles | Kernel |
|---|---|---|---|
| `apple-n71` | iPhone 6s | `s8000-n71`/`apple,n71`, `s8003-n71m`/`apple,n71m` | `linux-postmarketos-apple-16k` |
| `apple-n51` | iPhone 5s | `s5l8960x-n51`/`apple,n51`, `s5l8960x-n53`/`apple,n53` | `linux-postmarketos-apple-4k` |

m1n1 wählt aus den angehängten DTBs anhand des ADT-`target-type` aus. Der Core
bleibt unverändert; die Profile und die Kernel-Kommandozeile
`falloutos.device=<codename>` sorgen für die Erkennung. Die Offline-Tests
prüfen Image- und Payload-Hashes sowie beide Payloads byteweise. Ein
Apple-QEMU- oder Hardwaretest ist damit nicht ersetzt.

## HTC One M7 später integrieren

Heute baut das M7 noch sein Stufe-1-Image (Kernel + initramfs) für die
Inbetriebnahme. Sobald Display und Rootfs stehen (Stufen 1b–4), bekommt
`devices/htc-m7/` ein eigenes Build-Backend `pmos-androidboot`: derselbe
Rootfs-Schritt wie beim Pi (`pmos-image-inner.sh` bis einschließlich
mkinitfs), aber statt SD-Karten-Image ein `boot.img` (über boot-deploy,
`deviceinfo_generate_bootimg`) und ein Rootfs-Image für die
`system`-Partition. Der Kernel kommt dann als Paket
(`linux-postmarketos-qcom-apq8064` mit den Patches aus `devices/htc-m7/`).
Das M7-Profil liegt schon heute in jedem Image; der Core bleibt unverändert.
Voraussetzung: `qemu-arm` (User-Mode, armv7) in `fetch-tools.sh` und das
passende binfmt-Muster in `pmos-image-inner.sh`.
