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
devices/htc-m7/test.sh        # alle Tests dieses Dokuments (~1,5 min)
```

## 7.1 Ergebnisse

| Test | Prüft | Ergebnis |
|---|---|---|
| `check-dts.py` | jede Reglerspannung, Versorgung, GPIO, Speicherbank, Lücke, RAM-Console und Ladeadresse im DTB gegen `board-m7*.c` des HTC-Kernels | 33 ok, 0 FAIL, 1 WARN (s. 7.3) |
| `check-dts.py` gegen absichtlich verfälschten DTB | dass der Abgleich Fehler wirklich meldet | L5 auf 3,3 V gesetzt → FAIL, Exit 1 |
| `make dtbs_check` | DTB gegen die Kernel-Bindings (dt-schema 2026.9) | 0 Meldungen (flo: 3, jflte: 16) |
| `qemu-handoff.py` | hboot-Übergabe mit dem echten `boot.img` (s. 7.2) | PASS für ATAG_MEM `vendor`, `full`, `none` |
| `qemu-stage1.py` | stage-1-Userspace in QEMU `virt` (s. 7.4) | 16/16 ok |
| AOSP `unpack_bootimg` | eigener Boot-Image-Packer gegen AOSP (mkbootimg @ `d2bb0af5`) | Kernel und Ramdisk bitgleich; Header identisch bis auf `second_addr` (s. 7.5) |
| Reproduzierbarkeit | zwei Kernel-Builds in verschiedenen Verzeichnissen | `zImage-dtb` bitidentisch (`40a0169f…`) |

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
ohne laufende MDP-Takte kein MMIO an.

Nicht getestet: der ChipIdea-UDC und die PHY des APQ8064 selbst.

## 7.5 Boot-Image

Mit denselben Parametern erzeugt AOSPs aktuelles `mkbootimg` ein Image, das
sich nur in `second_addr` unterscheidet: Das aktuelle AOSP-`mkbootimg`
schreibt 0, wenn es keine Second Stage gibt; `bootimg.py` schreibt wie das
klassische `mkbootimg` Basis + Offset. Bei `second_size = 0` ignoriert
hboot das Feld. Die SHA-1-ID ist identisch.

## 7.6 Reproduzierbarkeit

Die Build-ID des Kernels hing vom Build-Verzeichnis ab (DWARF
`DW_AT_comp_dir`). `build-kernel.sh` setzt jetzt
`-fdebug-prefix-map` für Quell- und Objektverzeichnis (ändert nur die
Debug-Info). Seitdem ist `zImage-dtb` aus zwei Verzeichnissen bitidentisch.
