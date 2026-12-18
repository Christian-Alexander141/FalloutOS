# 3. Hardware: Komponenten einzeln

SoC: Qualcomm APQ8064T (Snapdragon 600, 4× Krait 300), PMICs PM8921 + PM8821,
2 GiB LPDDR2 (Elpida EDBA164B1P, im SoC-Package), Adreno 320. Die Board-Angaben
stammen aus dem Downstream-Kernel (`arch/arm/mach-msm/board-m7*.c`), ergänzt um
Datenblätter und Teardowns (Abschnitt 3.8). Sie sind **nicht** auf Hardware
nachgemessen.

Legende Mainline-Status: ✅ Treiber vorhanden · ⚠️ Treiber vorhanden, aber
Gerätebeschreibung, Firmware oder Daten fehlen · ❌ kein Treiber.

## 3.1 Display

| | |
|---|---|
| Controller | MDP4 → DSI1 (4 Lanes), 1080×1920, 60 Hz |
| Panel-Varianten | per ATAG `0x4d534d74`: JDI/Samsung `0x00940065` (+ Rev. C2 `0x02…`, C2_1 `0x04…`, C2_2 `0x06…`), Sharp/Renesas `0x00940067`, Sharp/Renesas C1 `0x00940069`, JDI/Renesas `0x00940074` |
| Modus | **nur 0x940067 im Video-Mode** (hbp 58, hfp 100, hpw 10, vbp 4, vfp 4, vpw 2, Takt 860 MHz); alle anderen Command-Mode (hbp 27, hfp 38, hpw 10, vbp/vfp 4, vpw 2, 830 MHz) |
| Versorgung | LVS5 (1,8 V, `dsi1_vddio`), L2 (1,2 V, DSI-PLL), PM8921-GPIO 37 (+5 V) und 36 (−5 V) |
| GPIOs | Reset TLMM 31, TE TLMM 0 |
| Init-Sequenzen | `board-m7-display.c`, je Panel eigene DCS-Befehlslisten |

**Mainline:** MDP4- und DSI-Treiber vorhanden ✅, aber `mdp4_dsi_encoder.c`
kann **nur Video-Mode**. Ein Panel-Treiber für das M7 fehlt ❌.

- Stufe 1b: `simple-framebuffer` auf dem Scan-out-Puffer, den hboot
  hinterlässt. Bei Video-Mode-Panels ergibt das sofort ein TTY. Bei
  Command-Mode-Panels bleibt das Bild stehen, bis jemand DMA_P anstößt.
- Stufe 1c: eigener DRM-Panel-Treiber, zuerst für Sharp/Renesas 0x940067
  (Video-Mode, mit dem vorhandenen MDP4 machbar).
- Command-Mode-Panels: entweder Command-Mode-Unterstützung für MDP4 in
  drm/msm (größerer Aufwand) oder Prüfen, ob die Renesas-Controller per
  Init-Sequenz in den Video-Mode wechseln. Ob das geht, ist offen.

## 3.2 Hintergrundbeleuchtung

| | |
|---|---|
| Treiber-IC | **TI LM3630A** (Identifikation siehe unten), im HTC-Kernel „pwm_i2c“ |
| Bus | **GSBI2-I2C, Adresse 0x36** (`board-m7.c:5042`, `0x6C >> 1`), 400 kHz; 0x36 heißt SEL an GND |
| Enable | TLMM-GPIO 86 (`BL_HW_EN`) = HWEN-Eingang des LM3630A |
| Beschaltung | ein LED-String an ILED1 (Bank A), Bank B ungenutzt |
| Herstellerwerte | Vollaussteuerung 20 mA (Current A 0x14), OVP 40 V, OCP 1,2 A, 500 kHz (Boost 0x78), exponentielle Kennlinie |
| Helligkeit | PWM-Ausgang des Panels (CABC, gesteuert per DCS 0x51) am PWM-Eingang des LM3630A; Brightness A = 0xFF. IC-Revision < A2: unter PWM 21 schaltet der HTC-Kernel PWM ab und stellt per I2C ein |
| Kennlinie (Android) | Helligkeit 0–255 → PWM min 6 (IC ≥ A2) bzw. 11, Default 69, max 255 |

**Identifikation.** Der HTC-Kernel nennt das IC nicht. Seine Init-Folge
(`board-m7-display.c`, `m7_set_backlight`) ist Register für Register die
empfohlene Initialisierung aus dem TI-Datenblatt SNVS974B, Abschnitt 8.3.1:

| Register | HTC schreibt | Datenblatt 8.3.1 (Beispielwerte) | Bedeutung laut Datenblatt |
|---|---|---|---|
| 0x50 Filter Strength | 0x02 | 0x03 | PWM-Abtastfilter |
| 0x01 Configuration | 0x09 | 0x09 | Feedback und PWM für Bank A, Bank B aus |
| 0x02 Boost Control | 0x78 | 0x78 | OVP 40 V, OCP 1,2 A, 500 kHz |
| 0x05 Current A | 0x14 | 0x14 | 5 mA + 20 × 0,75 mA = 20 mA |
| 0x00 Control | 0x04 (bzw. 0x14) | 0x14 | Bank A an, exponentiell (bzw. linear) |
| 0x03 Brightness A | 0xFF | 0xFF | volle Helligkeit, PWM moduliert |

Dazu passen die Adresse (0x36 ist eine der beiden LM3630A-Adressen) und das
„PWM IC version“-Register 0x1F, das der HTC-Kernel liest: Beim LM3630A ist
0x1F das Revisionsregister mit Reset-Wert 0x02. Der HTC-Code unterscheidet
genau „A2“ (≥ 2) und älter. Die Teardowns von TechInsights und iFixit nennen
keinen Backlight-Treiber. Der dort genannte TI TPS61311 ist der Blitz-LED-Treiber
(im HTC-Kernel `TPS61310_FLASHLIGHT` an 0x33). Die Zuordnung ist also ein
Indizienschluss: sehr wahrscheinlich, aber **erst durch Auslesen am Gerät
belegt** (Testplan T1, `m7-probe` liest die Register, schreibt nichts).

**Mainline:** ✅ Treiber `lm3630a_bl` (`ti,lm3630a`), in der pmaports-Config
fest eingebaut (`CONFIG_BACKLIGHT_LM3630A=y`). **Unverändert ist er für das M7
ungeeignet:** Er programmiert immer 28,25 mA Vollaussteuerung (0x1F, 41 % über
dem HTC-Wert), OVP 24 V statt 40 V und lässt das Feedback für den unbenutzten
String an (das Datenblatt verlangt in 7.3.1.8 Feedback nur für angeschlossene
Strings). Deshalb:

- Kernel-Patch 0005: Binding um `led-max-microamp` (je Bank) und
  `ti,ovp-microvolt` erweitert
- Kernel-Patch 0006: Feedback nur für die Strings, die der DT einer Bank zuordnet
- Kernel-Patch 0007: Vollaussteuerung und OVP aus dem DT, abgerundet auf die
  0,75-mA-Stufen, damit der Wert nie überschritten wird; ohne die Properties
  bleibt alles wie bisher
- Kernel-Patch 0008: GSBI2 mit HTC-Padwerten, LM3630A-Knoten mit 20 mA und
  40 V, **`status = "disabled"`**

Mainline steuert die Helligkeit nur über I2C (PWM aus). Das funktioniert
ohne Panel-Treiber, also auch mit dem `simple-framebuffer` aus Stufe 1b.
`default-brightness = 208` ergibt nach der exponentiellen Kennlinie
(Datenblatt Gleichung 2) etwa 5,4 mA. Das entspricht ungefähr dem
Android-Default: 255 bei 69/255 PWM.

Eigenheit des Mainline-Treibers, im QEMU-Test gefunden und unabhängig von
den Patches: Beim Probe löscht er das SLEEP-Bit (Control Bit 7) nicht.
Kommt der Chip aus dem Reset (Control 0xC0, z. B. wenn HWEN vorher low war),
bleibt er nach dem Probe im Sleep. Laut Datenblatt übernimmt er dann auch
die Helligkeit nicht. Erst das erste Schreiben nach
`/sys/class/backlight/lcd-backlight/brightness` weckt ihn. Hat hboot den
Chip initialisiert (Control 0x04), tritt das nicht auf. Für FalloutOS
reicht es, wenn die Session die Helligkeit einmal schreibt.

Stufe 1 aktiviert den Bus, damit `m7-probe` lesen kann, lässt den
LM3630A-Knoten aber aus. Die Beleuchtung bleibt, wie hboot sie gesetzt hat.
Den Knoten erst einschalten, wenn das Auslesen am Gerät das Revisionsregister
0x1F = 0x02 bzw. 0x01 und plausible Werte in 0x01/0x02/0x05 zeigt.
`check-dts.py` meldet FAIL, wenn der Knoten ohne Patch 0007 aktiv ist oder
mehr Strom bzw. OVP als der HTC-Kernel verlangt.

## 3.3 Touchscreen

| | |
|---|---|
| Chip | Synaptics ClearPad 3K (`synaptics_3200`), RMI4-Protokoll; Bauteilaufdruck laut Teardown „S32028“ (iFixit) bzw. „32028“ (TechInsights: „ClearPad 3200 series“) |
| Bus | **GSBI3-I2C** (TLMM 8/9), Adresse **0x20** (`board-m7.c:3095`) |
| IRQ / Reset | TLMM 34 (`TP_ATTz`, low aktiv) / TLMM 85 |
| Versorgung | L15 (Low-Power-Modus, `board-m7.c:2254`); Hauptversorgung noch unklar |
| Bereich | Sensor 1620×2880 auf Display 1080×1920; die kapazitiven Tasten (Home/Back) liegen im Sensorbereich unter dem Display |

**Mainline:** ✅ `rmi4_i2c` mit F11/F12 ist in der Config. Der DTS-Knoten folgt
in Meilenstein 2 (Vorlage: jflte). Absichtlich noch nicht aktiv: Bei falscher
IRQ-Konfiguration droht ein IRQ-Sturm, der Stufe 1 lahmlegen würde.

## 3.4 Audio

| | |
|---|---|
| Codec | WCD9310 („Tabla“) über SLIMbus (`board-m7.c:2084`) |
| Verstärker | 2× NXP TFA9887 (GSBI1-I2C 0x34/0x35, „BoomSound“), RT5501 (0x78), TPA6185 (0x63) |
| I2S | MI2S RX auf TLMM 27/28/32 (zu den TFA9887) |

**Mainline:** ❌ kein Treiber für WCD9310, TFA9887, RT5501 oder TPA6185. Der
APQ8064-SLIMbus-Controller (`slim-qcom-ctrl`) ist aus dem Kernel entfernt, im
Fork liegt nur noch `qcom-ngd-ctrl`. Für eine reine Shell ohne Ton ist das nicht
nötig. Am ehesten realistisch wäre ein Lautsprecherpfad über MI2S und die TFA9887,
das bedeutet aber neue Treiber und Firmware.

## 3.5 WLAN

| | |
|---|---|
| Chip | Broadcom BCM4335 (802.11ac) über **SDIO auf SDCC3** (`board-m7-storage.c:530`) |
| Steuerung | `WL_REG_ON` PM8921-GPIO 16, Host-Wake PM8921-GPIO 38, 32-kHz-Takt PM8921-GPIO 43 |
| Firmware (Android) | `/system/etc/firmware/fw_bcm4335_b0.bin`, NVRAM `/system/etc/calibration` |

**Mainline:** ⚠️ `brcmfmac` kennt den BCM4335 (`brcmfmac4335-sdio`), als Modul
in der Config. Es fehlen der DTS-Knoten (`mmc-pwrseq-simple` mit GPIO 16, 32 kHz
aus PM8921-GPIO 43; Vorlage jflte) und die Firmware. Die Android-Firmware muss
vom Gerät kommen und darf vermutlich nicht weiterverteilt werden.

## 3.6 Übrige Komponenten (für Stufe 1 nötig)

| Komponente | Daten | Mainline / Stufe 1 |
|---|---|---|
| Tasten | Power TLMM 26, Lauter TLMM 11, Leiser TLMM 77 (alle low aktiv, Pull-up) | ✅ `gpio-keys` im DTS |
| eMMC | SDCC1, 8 Bit, vmmc L5 2,95 V, vqmmc S4 1,8 V | ✅ im DTS; Stufe 1 liest nur |
| USB | ChipIdea, PHY mit L3 3,075 V / L4 1,8 V, ID-Pin PM8921-GPIO 7 | ✅ im DTS als `peripheral` (Debug-Kanal) |
| PMIC-IRQ | PM8921 an TLMM 74; PM8821 direkt an GIC SPI 15 (anders als jflte) | ✅ PM8921; PM8821 in Stufe 1 weggelassen |
| RAM-Console | `0x8F100000`, 896 KiB (`msm_iomap-8960.h:136`) | ✅ als `ramoops` |
| Modem | externes MDM9215 über HSIC | ❌ nicht geplant |
| GPU | Adreno 320 | ⚠️ freedreno vorhanden, für TTY nicht nötig |

## 3.7 Sensorbus GSBI2 (TLMM 24/25)

Laut HTC-Kernel (`board-m7.c`, `register_i2c_devices`) hängen am
GSBI2-I2C außer dem Backlight-IC diese Bausteine. Die GSBI2-UART auf TLMM
22/23 ist die Eindraht-Fernbedienung des Headsets (`htc_headset_one_wire`),
deshalb läuft GSBI2 im Modus I2C + UART. Nichts davon braucht eine Shell.
Stufe 1 beschreibt nur den Bus, keinen dieser Bausteine.

| Baustein | Adresse | Signale | Mainline |
|---|---|---|---|
| TI TPS61310 Blitz-/Taschenlampen-LED | 0x33 | Strobe PM-GPIO 19, Reset PM-GPIO 11 | ✅ `leds-tps6131x` (`ti,tps61310`), nicht in der Config |
| NXP PN544 NFC | 0x28 | IRQ TLMM 56, VEN PM-GPIO 30 (invertiert), Firmware-Modus PM-GPIO 29 | ✅ `pn544_i2c`, nicht in der Config |
| Capella CM3629 Licht/Nähe | 0x60 | IRQ PM-GPIO 17 | ❌ kein Treiber |
| Bosch BMA250 Beschleunigung | 0x18 | IRQ TLMM 65 | ✅ `bma180` (`bosch,bma250`), nicht in der Config |
| AKM AK8963 Kompass | 0x0d | IRQ PM-GPIO 6 | ✅ `ak8975` (`asahi-kasei,ak8963`), in der Config |
| ST R3GD20 Gyroskop | 0x68 | IRQ PM-GPIO 3 | ⚠️ WHO_AM_I 0xD4 wie L3GD20, also vermutlich `st,l3gd20-gyro` (nicht belegt), nicht in der Config |
| alternativ InvenSense MPU-3050 (+ Beschl. + Kompass als Slaves) | 0x68 | IRQ PM-GPIO 3 | ✅ `mpu3050`, in der Config |

Der HTC-Kernel wählt zur Laufzeit zwischen R3GD20/BMA250/AK8963 und MPU-3050
(`gy_type`), es gibt also Hardwarevarianten. TechInsights nennt für das
untersuchte Gerät einen Bosch BMA220 und einen ST „H3G2“ statt BMA250 und
R3GD20; welcher Stand für das eigene Gerät gilt, zeigt erst ein I2C-Scan.

## 3.8 Quellen

| Quelle | Wofür |
|---|---|
| HTC/LineageOS-Kernel `android_kernel_htc_m7@f6eb6496` (`arch/arm/mach-msm/board-m7*.c`) | alle Board-Daten (GPIOs, Spannungen, Busse, Init-Folgen) |
| [TI LM3630A, SNVS974B (Rev. B, Okt. 2015)](https://www.ti.com/lit/ds/symlink/lm3630a.pdf) | Registerkarte, Init-Folge, Feedback-Regel, Strom- und OVP-Kodierung, Kennlinie |
| [TechInsights: HTC One Teardown (März 2013)](https://techinsights.com/blog/htc-one-teardown) | Bauteile: APQ8064, PM8921, PM8018 (Modem), WCD9310, TFA9887, TPA2011D1, BCM4335, PN544, Synaptics 32028, TPS61311, AK8963, BMA220, Elpida EDBA164B1P |
| [iFixit: HTC One Teardown](https://www.ifixit.com/Teardown/HTC+One+Teardown/13494) | Bauteile: Samsung KLMBG4GE2A (eMMC 32 GB), Synaptics S32028, BCM4335, MDM9215M; Panel ohne Hersteller (nur FPC-Aufdruck „XT6088C07B“) |

Nicht gefunden bzw. nicht verwendet: öffentliche Datenblätter für APQ8064,
PM8921 und WCD9310 (Qualcomm veröffentlicht sie nicht; ein „APQ8064E Device
Specification LM80-P0598-1“ kursiert nur auf Fremdseiten, Herkunft
ungeprüft), Synaptics S3202 (nur unter NDA) und das Panel (Hersteller und
Controller nennt keine Quelle; der Panel-Typ kommt am Gerät aus ATAG
0x4d534d74).
