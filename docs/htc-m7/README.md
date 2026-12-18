# HTC One M7 (htc-m7) – Bring-up für FalloutOS

Ziel: Bootloader → Linux-Kernel → Display → Linux-TTY → Shell, ohne X11/Wayland.
Nächster Meilenstein: Touchscreen und virtuelle Tastatur.

Stand: 2026-11-28, Branch `htc-m7-bringup`. Geräteschicht:
[`devices/htc-m7/`](../../devices/htc-m7/). Wie das M7 in die gemeinsame
Architektur passt: [../architektur.md](../architektur.md).

## Ergebnis in Kürze

- Der bisherige Port (`device-htc-m7` + `linux-htc-m7`, Downstream-Kernel 3.4.10)
  ist seit 2026-06-21 in pmaports **archiviert** und war nie gepflegt.
  Das schwarze Display hat zwei belegte Ursachen im Downstream-Treiber und
  in der Kernelkonfiguration ([02-fehleranalyse.md](02-fehleranalyse.md)).
- Ziel ist der Mainline-Kernel **Linux 7.2** (`apq8064-mainline`-Fork, den
  Nura/pmaports bereits für Nexus 7 2013 und Galaxy S4 nutzt), ergänzt um einen
  neuen Device Tree für das M7 ([04-kernelstrategie.md](04-kernelstrategie.md)).
- Stufe 1 ist **gebaut und offline getestet**: Kernel, `boot.img`,
  hboot-Übergabe und Userspace in QEMU, DTS-Abgleich gegen den HTC-Kernel
  ([07-offline-tests.md](07-offline-tests.md)). Dabei gefunden und behoben: Der
  Decompressor hätte den Kernel bei angehängtem DTB nach `0x80008000` in
  SMEM/TZ entpackt (Patch 0002).
- Das Backlight-IC ist identifiziert: **TI LM3630A** (Init-Folge des HTC-Kernels
  = Beispiel-Init des TI-Datenblatts). Der Mainline-Treiber würde die LEDs mit
  41 % mehr Strom betreiben als HTC; Patches 0005–0007 machen Strom und OVP
  einstellbar, 0008 beschreibt das IC (vorerst deaktiviert)
  ([03-hardware.md](03-hardware.md#32-hintergrundbeleuchtung)).
- **Auf Hardware ist noch nichts getestet.**

## Status: gebaut vs. auf Hardware getestet

| Komponente | Gebaut / geprüft | Auf Hardware getestet |
|---|---|---|
| Downstream `linux-htc-m7` 3.4.10 | nicht gebaut (laut Issues #3264, #3237 Build-Probleme mit aktuellem GCC) | laut Wiki: bootet, nur SSH über USB, Display schwarz |
| Device Tree `qcom-apq8064-htc-m7.dts` | ✅ kompiliert, `dtbs_check` ohne Meldung, Abgleich mit HTC-Kernel 0 FAIL | ❌ |
| Kernel-Config (pmaports-Basis + Fragment) | ✅ `olddefconfig`, alle Fragmentwerte verifiziert | ❌ |
| Kernel zImage 7.2 (+ Patches 0001–0008) | ✅ gebaut, bitidentisch reproduzierbar | ❌ |
| LM3630A-Treiber (Patches 0006, 0007) | ✅ in QEMU gegen eine emulierte Registerdatei: schreibt die HTC-Werte, nie mehr als 20 mA | ❌ (Knoten deaktiviert) |
| hboot-Übergabe (Decompressor, ATAGs, Speicher) | ✅ in QEMU mit dem echten `boot.img`, 3 ATAG-Varianten | ❌ |
| Stage-1-initramfs | ✅ bitidentisch reproduzierbar; in QEMU: Gadget, DHCP, Telnet, serielle Shell, Probe | ❌ |
| Boot-Image `out/htc-m7/boot-htc-m7-stage1.img` | ✅ gebaut, gegen AOSP `unpack_bootimg` geprüft | ❌ |
| pmaports-Patches (3 Stück) | ✅ lassen sich sauber auf den gepinnten Commit anwenden; die Kernel-Patches im Aport ergeben mit `patch -p1` denselben Baum wie der Build | ❌ |
| pmaports-Pakete (`pmbootstrap build`) | ❌ nicht gebaut (pmbootstrap braucht sudo) | ❌ |

Hardware einzeln: [03-hardware.md](03-hardware.md).

## Dokumente

1. [01-bestandsaufnahme.md](01-bestandsaufnahme.md): was es gibt, Versionen, Herkunft
2. [02-fehleranalyse.md](02-fehleranalyse.md): schwarzes Display, Neustarts, Mainline-Risiken
3. [03-hardware.md](03-hardware.md): Display, Backlight, Touch, Audio, WLAN (+ Tasten, eMMC, USB, RAM)
4. [04-kernelstrategie.md](04-kernelstrategie.md): Entscheidung, Risiken, Stufenplan
5. [05-build.md](05-build.md): reproduzierbarer Build, Abhängigkeiten
6. [06-testplan.md](06-testplan.md): Hardwaretests mit Freigabepunkten (nichts wird ohne Freigabe geflasht)
7. [07-offline-tests.md](07-offline-tests.md): was ohne Gerät getestet ist und wie

## Änderungen

Am Originalcode wird nichts direkt verändert. Jede Änderung an Upstream-Code
liegt als `git format-patch`-Datei vor und lässt sich auf den gepinnten Commit
anwenden. Pfade relativ zu `devices/htc-m7/`.

| Datei | Inhalt |
|---|---|
| `kernel/patches/0001-ARM-dts-qcom-apq8064-add-HTC-One-M7-stage-1.patch` | neuer DTS + Makefile-Eintrag, gegen `apq8064-mainline/linux@9e451475` |
| `kernel/patches/0002-ARM-decompressor-honour-linux-usable-memory-range-of.patch` | Decompressor prüft die Startadresse auch bei angehängtem DTB mit `linux,usable-memory-range` |
| `kernel/patches/0003-ARM-dts-qcom-apq8064-htc-m7-match-vendor-USB-PHY-and.patch` | USB-PHY-Abstimmung und L4-Pull-down wie im HTC-Kernel |
| `kernel/patches/0004-dt-bindings-arm-qcom-Add-HTC-One-M7.patch` | `htc,m7` in den Board-Bindings |
| `kernel/patches/0005-dt-bindings-backlight-lm3630a-Add-OVP-and-full-scale.patch` | LM3630A-Binding: `ti,ovp-microvolt`, `led-max-microamp` |
| `kernel/patches/0006-backlight-lm3630a-Enable-feedback-only-for-the-strin.patch` | LM3630A: Feedback nur für angeschlossene Strings (Datenblatt 7.3.1.8) |
| `kernel/patches/0007-backlight-lm3630a-Set-full-scale-current-and-OVP-fro.patch` | LM3630A: Vollaussteuerung und OVP aus dem DT statt fest 28,25 mA / 24 V |
| `kernel/patches/0008-ARM-dts-qcom-apq8064-htc-m7-add-the-sensor-I2C-bus-a.patch` | M7: GSBI2-Sensorbus, LM3630A-Knoten (deaktiviert) |
| `kernel/config/htc-m7-bringup.config` | Config-Fragment über der pmaports-Config |
| `kernel/config/qemu-virt-test.config` | nur für den QEMU-Testkernel |
| `kernel/config/qemu-lm3630a-test.config` | nur für den QEMU-Testkernel des LM3630A-Treibers (vexpress) |
| `pmaports/0001-…-fix-source-add-HTC-O.patch` | `linux-postmarketos-qcom-apq8064`: Quell-URL repariert, alle M7-Kernel-Patches 0001–0008 ergänzt (bis 2026-11-28 nur 0001, also ohne den Decompressor-Fix 0002) |
| `pmaports/0002-…-move-from-archived-to-testing.patch` | `device-htc-m7`: reine Verschiebung |
| `pmaports/0003-…-switch-to-the-mainline-apq8064-kernel.patch` | `device-htc-m7`: auf Mainline umgestellt |
| `initramfs/` | `/init`, `m7-probe`, `udhcpd.conf` für Stufe 1 |
| `scripts/` | Build (Kernel, initramfs, Boot-Image) und Offline-Tests |
| `test/qemu/` | Selbsttest-Overlay für den QEMU-Test (nie im Telefon-Image) |
| `test/qemu-lm3630a/` | `/init` des LM3630A-Tests (nie im Telefon-Image) |
| `profile.conf` | Laufzeitprofil für die Geräteerkennung des Cores (vorläufig) |
| `sources.lock` | M7-Eingaben mit Commit-Hash bzw. Prüfsumme |

Für eine Upstream-Einreichung würden 0003 und 0008 in 0001 aufgehen und 0004
davor kommen; 0005–0007 sind eine eigene Serie an die Backlight-Maintainer
(dri-devel, Bindings zusätzlich an devicetree).
Signed-off-by fehlt noch (das bestätigt der Autor selbst).

## Upstream-relevante Befunde

- **Kernel-Decompressor:** Mit `ARM_APPENDED_DTB` ignoriert `head.S`
  `linux,usable-memory-range` und entpackt bei Bootloadern, die das zImage
  knapp über reserviertem Speicher ablegen, in diesen hinein. Patch 0002 ist
  allgemein formuliert und wäre ein Kandidat für linux-arm-kernel.
- **LM3630A-Treiber:** Programmiert unabhängig vom Board 28,25 mA und 24 V und
  lässt das Feedback des unbenutzten Strings an. Patches 0005–0007 sind
  allgemein formuliert (ohne Properties ändert sich nichts außer dem Feedback
  bei Ein-String-Boards; im Baum betrifft das nur `imx6sl-kobo-aura2`).
- **pmaports-Bug:** `linux-postmarketos-qcom-apq8064` lädt über
  `archive/$_tag/$_commit.tar.gz` den aktuellen Branch-HEAD statt des gepinnten
  Commits, deshalb schlägt die sha512 inzwischen fehl. Der Fix steckt in
  pmaports-Patch 0001 und wäre einen Merge Request wert.
- postmarketOS heißt seit 2026-09-27 **Nura**. `gitlab.postmarketos.org`
  leitet auf `gitlab.nura.eco` um, `mirror.postmarketos.org` auf
  `mirror.nura.eco` (gleicher Host bei OSUOSL).
