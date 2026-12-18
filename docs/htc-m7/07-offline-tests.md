# 7. Offline-Tests (ohne Gerät)

Stand: 2026-11-28. Alles hier läuft auf dem Host; nichts davon berührt das
Telefon. Ein vollständiger M7-Emulator wurde bewusst nicht gebaut: QEMU kennt
den APQ8064 nicht, und ein selbst geschriebenes Modell würde dieselben
Annahmen enthalten wie der Device Tree, also sich selbst bestätigen. Getestet
wird deshalb alles, was nicht von M7-Hardware abhängt, plus ein Abgleich jeder
Hardware-Angabe gegen den HTC-Kernel.

```sh
scripts/fetch-tools.sh        # einmal: QEMU (signaturgeprüft), apk.static
devices/htc-m7/build.sh       # Kernel + boot.img
devices/htc-m7/test.sh        # alle Tests dieses Dokuments (~2,5 min)
```

## 7.1 Ergebnisse

| Test | Prüft | Ergebnis |
|---|---|---|
| `check-dts.py` | jede Reglerspannung, Versorgung, GPIO, Speicherbank, Lücke, RAM-Console und Ladeadresse, dazu Sensorbus und Backlight-IC, im DTB gegen `board-m7*.c` des HTC-Kernels | 43 ok, 0 FAIL, 1 WARN (s. 7.3) |
| `check-dts.py` gegen absichtlich verfälschten DTB | dass der Abgleich Fehler wirklich meldet | L5 auf 3,3 V → FAIL; LM3630A aktiv ohne Stromgrenze → FAIL; 25 statt 20 mA → FAIL; jeweils Exit 1 |
| `make dtbs_check` | DTB gegen die Kernel-Bindings (dt-schema 2026.9) | 0 Meldungen (flo: 3, jflte: 16); 30 mA bzw. 41 V im LM3630A-Knoten werden gemeldet |
| `make dt_binding_check` | geändertes LM3630A-Binding (Patch 0005) inkl. Beispiele | 0 Meldungen |
| `qemu-handoff.py` | hboot-Übergabe mit dem echten `boot.img` (s. 7.2) | PASS für ATAG_MEM `vendor`, `full`, `none` |
| `qemu-stage1.py` | stage-1-Userspace in QEMU `virt` (s. 7.4) | 17/17 ok |
| `qemu-lm3630a.py` | LM3630A-Treiber mit den Patches gegen eine emulierte Registerdatei (s. 7.6) | 6 Varianten, 47 ok |
| AOSP `unpack_bootimg` | eigener Boot-Image-Packer gegen AOSP (mkbootimg @ `d2bb0af5`) | Kernel und Ramdisk bitgleich; Header identisch bis auf `second_addr` (s. 7.5) |
| Reproduzierbarkeit | zwei Kernel-Builds in verschiedenen Verzeichnissen | `zImage-dtb` bitidentisch (`9a011f12…`, mit Patches 0001–0008), DTB und initramfs ebenso |

## 7.2 hboot-Übergabe in QEMU

`devices/htc-m7/scripts/qemu-handoff.py` spielt hboot nach: Es lädt Kernel und
Ramdisk aus dem `boot.img` an die Adressen im Header, legt eine ATAG-Liste
(CORE, MEM, INITRD2, CMDLINE und das HTC-Panel-Tag) bei `tags_addr` ab und
springt mit `r0=0, r1=4308 (MACH_M7_UL), r2=tags_addr` in den Kernel. QEMUs
`virt`-Board liefert RAM an den richtigen Adressen und einen Cortex-A15, sonst
nichts. Alle Bereiche, die der Kernel nicht anfassen darf, sind vorher mit
einem Prüfmuster gefüllt: `0x80000000–0x805fffff` (SMEM, Bootloader, TZ) und
die Lücken zwischen den Vendor-Bänken. Nach 30 s liest das Skript über QMP
den Speicher und den printk-Ringpuffer.

Ohne Patch 0002 (Stand vom 2026-11-27): Kernel bei `0x80008000`, 1532 von
1536 Seiten in SMEM/TZ überschrieben, ATAG-Liste zerstört. Auf dem Telefon
wäre der erste Test daran gescheitert, vermutlich mit sofortigem Reset (nichts
wird geflasht, also kein Schaden). Ursache und Patch:
[02-fehleranalyse.md](02-fehleranalyse.md#23-risiken-für-mainline-die-vorab-entschärft-wurden).

Mit Patch, für alle drei ATAG-Varianten (`vendor`: Bänke wie im HTC-Kernel,
`full`: 2 GiB ab `0x80000000`, `none`: kein ATAG_MEM):

- `PHYS_OFFSET 0x80600000`; SMEM/TZ, alle Lücken, ATAG-Liste und Ramdisk
  unberührt
- Kernel-Log: Modell „HTC One (M7)“, Kommandozeile aus dem ATAG, alle
  reservierten Bereiche, Speicherknoten ab `0x80600000`
- Ende erwartungsgemäß beim ersten Zugriff auf APQ8064-Hardware
  (`msm_timer_set_next_event`): QEMU hat weder den GIC an `0x02000000` noch den
  Krait-Timer

Nicht getestet: alles ab dem ersten Gerätezugriff, ob hboot `fastboot boot`
annimmt und welche ATAGs hboot wirklich übergibt.

## 7.3 Abgleich Device Tree ↔ HTC-Kernel

`devices/htc-m7/scripts/check-dts.py` liest den kompilierten DTB direkt und
die Board-Dateien des HTC-Kernels (mit den `#if`-Zweigen der
`cyanogenmod_m7_defconfig`). Eine falsche Reglerspannung ist der einzige
DTS-Fehler, der Hardware beschädigen kann; Spannungen und Versorgungen sind
deshalb FAIL-Kriterien.

Gefundene und behobene Abweichungen (Patch 0003):

- USB-PHY: HTC programmiert eine eigene ULPI-Abstimmung (`phy_init_seq`:
  `0x37 → 0x81`, `0x3c → 0x82`); jetzt `qcom,init-seq = <0x1 0x37 0x2 0x3c>`
- L4: Pull-down wie im HTC-Kernel und bei den anderen APQ8064-Boards

Bewusst belassen (WARN): Treiberstärke der eMMC-Pins. Mainline nutzt für alle
APQ8064-Boards 16/10/10 mA (clk/cmd/data), HTC 4/6/6 mA. Das ist keine
Spannung und kann nichts beschädigen; falls in T1 eMMC-Lesefehler auftreten,
die HTC-Werte probieren.

Außerdem fehlte `htc,m7` in den Board-Bindings (`dtbs_check`); Patch 0004.

Seit Patch 0008 prüft der Abgleich auch den Sensorbus und das Backlight-IC
gegen `board-m7.c`, `board-m7-display.c` und `board-m7-gpiomux.c`: GSBI-Nummer,
Adresse, Takt (400 kHz), Protokoll (I2C + UART), Pins und Pad-Werte (8 mA,
Keeper), HWEN-GPIO und -Pad, die String-Belegung aus Control/Configuration der
HTC-Init-Folge sowie Vollaussteuerung und OVP aus Current A und Boost Control.
FAIL, wenn `led-max-microamp` fehlt oder über dem HTC-Wert liegt, wenn die OVP
höher ist, oder wenn der Knoten ohne Patch 0007 aktiv ist. Gegenprobe:
Knoten aktiv ohne `led-max-microamp` → FAIL „driver would program
28.25 mA“; 25 mA statt 20 mA → FAIL; jeweils Exit 1.

## 7.4 stage-1-Userspace in QEMU virt

Testkernel = Stufe-1-Kernel (gleicher Baum, gleiche Patches, gleiche Config)
plus `kernel/config/qemu-virt-test.config` (PL011, `dummy_hcd`,
USB-Host-Treiber); das initramfs ist unverändert. `dummy_hcd` verbindet
Gadget und Host im selben Kernel; die Host-Seite des USB-Netzes liegt in einem
eigenen Netz-Namespace, damit DHCP und Telnet wirklich über die USB-Verbindung
laufen. Ein kleines Overlay (`test/qemu/`) hängt den Selbsttest hinter die
Probe; `/init` bleibt PID 1 und läuft wie auf dem Telefon. Die ATAG-Liste aus
7.2 liegt bei `0x80600100`, wo `m7-probe` sie sucht.

Geprüft: Gadget an UDC gebunden, ACM + NCM, `usb0` = 172.16.42.1/24, udhcpd,
telnetd, Host erhält 172.16.42.2, Telnet-Shell und serielle Shell führen
Befehle aus, Probe liest Panel-Typ und Kommandozeile aus den ATAGs und fasst
ohne laufende MDP-Takte kein MMIO an und überspringt das Auslesen des
Backlight-ICs, wenn es den GSBI2-Bus nicht gibt.

Nicht getestet: der ChipIdea-UDC und die PHY des APQ8064 selbst.

## 7.5 Boot-Image

Mit denselben Parametern erzeugt AOSPs aktuelles `mkbootimg` ein Image, das
sich nur in `second_addr` unterscheidet: Das aktuelle AOSP-`mkbootimg`
schreibt 0, wenn es keine Second Stage gibt; `bootimg.py` schreibt wie das
klassische `mkbootimg` Basis + Offset. Bei `second_size = 0` ignoriert
hboot das Feld. Die SHA-1-ID ist identisch.

## 7.6 LM3630A-Treiber in QEMU vexpress

`devices/htc-m7/scripts/qemu-lm3630a.py` (Testkernel:
`build-qemu-lm3630a.sh`, gleicher Baum und gleiche Patches,
`vexpress_defconfig` + `kernel/config/qemu-lm3630a-test.config`). QEMUs
`vexpress-a15` hat einen I2C-Controller, den Linux treibt (`i2c-versatile`).
Ein `at24c-eeprom` an 0x36 dient als Registerdatei des Chips: Was der
Treiber schreibt, liest er zurück. `/init` schreibt zuerst einen
Chipzustand hinein, lädt dann `lm3630a_bl.ko` und gibt alle Register nach dem
Probe und nach zwei Helligkeitsänderungen aus. Der DT-Knoten ist der aus dem
Telefon-DTB, ohne `enable-gpios`/`pinctrl` (gibt es auf vexpress nicht) und
mit `status = "okay"`. Die Sollwerte stammen aus dem HTC-Kernel und dem
Datenblatt, nicht aus dem Treiber.

| Variante | Chipzustand vorher | Ergebnis nach dem Probe |
|---|---|---|
| M7-Knoten | Reset-Werte | Configuration 0x08, Boost 0x78, Current A 0x14, Control Bank A exponentiell, Filter 0x03, Brightness 208; danach 100 und 2 (< 4 schaltet ab); nie mehr als 20 mA, OVP immer 40 V |
| M7-Knoten | Zustand nach HTC-Init | wie oben |
| ohne neue Properties | Reset-Werte | Boost 0x38, Current A 0x1f: wie vor den Patches |
| zwei Strings (`led-sources = <0 1>`) | Reset-Werte | Configuration 0x18 (Feedback beide, wie vorher), LED2 an Bank A |
| `led-max-microamp = <30000>` | Reset-Werte | Probe abgelehnt, kein Register geschrieben |
| `ti,ovp-microvolt = <41000000>` | Reset-Werte | Probe abgelehnt, kein Register geschrieben |

Nebenbefund: Aus dem Reset-Zustand bleibt nach dem Probe das SLEEP-Bit
gesetzt (Control 0xC4). Siehe [03-hardware.md](03-hardware.md#32-hintergrundbeleuchtung).

Zwei Hürden im Testaufbau, beide in QEMU 11.1.3, nicht im Treiber:

- Der physmap-Probe des leeren vexpress-NOR-Flashs hängt; der Testkernel
  hat deshalb kein `CONFIG_MTD_PHYSMAP`.
- Das `at24c`-Modell behält beim Setzen des Adresszeigers dessen alten Wert
  (`cur = (cur << 8) | byte`). Mit 512 Byte (die Blockschicht nimmt nur
  Vielfache von 512) landete so jeder zweite Zugriff in der oberen Hälfte. Der
  Test nutzt deshalb 256 Byte ohne Backing-Datei und lädt den Zustand im Gast
  vor, bevor der Treiber geladen wird.

Nicht getestet: der echte Chip (Timing, HWEN, LED-String), der
GSBI2/QUP-Controller und ob am Telefon wirklich ein LM3630A sitzt. Das
zeigt erst das Auslesen in T1.

## 7.7 Reproduzierbarkeit

Die Build-ID des Kernels hing vom Build-Verzeichnis ab (DWARF
`DW_AT_comp_dir`). `build-kernel.sh` setzt jetzt
`-fdebug-prefix-map` für Quell- und Objektverzeichnis (ändert nur die
Debug-Info). Seitdem ist `zImage-dtb` aus zwei Verzeichnissen bitidentisch.
