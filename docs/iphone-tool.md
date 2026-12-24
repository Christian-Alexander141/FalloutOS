# iPhone-Werkzeug

Ziel: FalloutOS per Lightning-Kabel mit einer grafischen Anwendung starten,
ohne NBD, Netzwerk und Bootbefehle von Hand. Code:
[`tools/iphone-tool/`](../tools/iphone-tool/).

**Stand 2026-12-24: Oberfläche und automatischer Start für das iPhone 6s sind
fertig und gegen ein simuliertes iPhone geprüft. Auf keinem echten iPhone
getestet.**

| Teil | Stand |
|---|---|
| Boot-Werkzeuge gepinnt und gebaut (`scripts/fetch-apple-tools.sh`) | fertig, nicht am Gerät ausgeführt |
| Geräteerkennung (`iphone_core.py`) | fertig, mit nachgebauten USB-Daten getestet |
| Systemkopie und NBD-Server (`nbd_server.py`) | fertig, offline getestet |
| Startablauf iPhone 6s (`boot.py`) | fertig, nur gegen das simulierte iPhone (`simphone.py`) getestet |
| Oberfläche (`falloutos-iphone`) | fertig, offline per Selbsttest geprüft |
| Startablauf iPhone 5s | offen |
| Interne Installation iPhone 6s | offen |

Auf echter Hardware ist noch kein Schritt erprobt. Das simulierte iPhone zeigt
nur, dass unser Ablauf vollständig ist und auf Fehler reagiert; es sagt nichts
darüber, ob ein echtes iPhone die Dateien annimmt.

## Grenzen

- Nach jedem Ausschalten muss das iPhone wieder am PC über den DFU-Modus
  gestartet werden. Das gilt auch nach einer späteren internen Installation.
- Das System liegt auf dem PC. Das Kabel muss im Betrieb stecken bleiben.
- Eingaben am iPhone 6s sind noch nicht möglich: Der Kernel unterstützt den
  Touchscreen noch nicht. Zu sehen ist die FalloutOS-Konsole.
- iPhone 5 (A6, 32 Bit), 6s Plus und SE werden erkannt und abgelehnt.
- Auf das iPhone wird nichts geschrieben; iOS bleibt unverändert.

## Benutzen

```sh
scripts/fetch-apple-tools.sh                 # einmalig, baut die Boot-Werkzeuge, ohne root
scripts/build.sh apple-n71                   # Image bauen, falls noch nicht geschehen
tools/iphone-tool/falloutos-iphone           # Starter öffnen
tools/iphone-tool/falloutos-iphone --simulate  # ohne iPhone ausprobieren
tools/iphone-tool/install-desktop-entry.sh   # optional: Eintrag im Startmenü
```

Der Starter führt durch vier sichtbare Schritte: Gerät anstecken, DFU-Modus mit
Countdown, automatischer Start, „FalloutOS läuft". Jede Fehlermeldung nennt den
nächsten Handgriff; ein aufklappbares Protokoll zeigt die technischen Details.

Damit der PC ohne root mit dem iPhone reden darf, installiert der Starter auf
Wunsch einmalig eine udev-Regel (`install-host.sh` über `pkexec`). Rückgängig:
`sudo rm /etc/udev/rules.d/70-falloutos-iphone.rules`.

## Startweg (iPhone 6s)

Die iBoot-Methode von HoolockLinux, als geprüfte Abfolge:

1. iPhone im DFU-Modus; `gaster` nutzt checkm8 und hebt die Signaturprüfung auf.
2. `gaster` entschlüsselt iBSS/iBEC, `hBootPatcher` patcht sie, `ipsw` verpackt
   sie mit der passenden Signatur (`im4m`). Diese Zwischenergebnisse werden
   zwischengespeichert.
3. `irecovery` sendet Bootloader, DeviceTree, einen leeren Trust-Cache und den
   m1n1-Kernel und löst `bootx` aus.
4. Linux startet, richtet das USB-Netz ein und verbindet sich mit unserem
   NBD-Server; von dort lädt es das Wurzeldateisystem.

`irecovery` endet immer mit Rückgabewert 0, auch wenn das Senden scheitert.
Der Ablauf verlässt sich deshalb nicht darauf, sondern prüft die Ausgabe und
ob sich das iPhone danach wie erwartet neu am USB meldet.

## Apple-Startdateien

Die drei Original-Startdateien (iBSS, iBEC, DeviceTree) stammen aus Apples
IPSW. Sie werden vom PC der Nutzerin direkt bei Apple geladen (per
Range-Request nur die nötigen ~1 MB) und gegen die in
[`firmware.json`](../tools/iphone-tool/firmware.json) hinterlegten sha256-Werte
geprüft. Sie liegen nicht im Repository und gehören nicht in ein Release; ihre
Weitergabe wäre nicht erlaubt. Dies ist der einzige Schritt, der ins Internet
geht; Build und alle Tests laufen offline.

## Erkennung

Gelesen wird nur `/sys/bus/usb/devices`. Chip- und Board-Kennung stehen im DFU-
und Recovery-Modus in der USB-Seriennummer; im normalen iOS-Betrieb ist das
Modell noch unbekannt. Die Chip-Kennung allein reicht nicht: `8003` haben zum
Beispiel iPhone 6s und SE, deshalb wird zusätzlich das Board geprüft. Die ECID
(eindeutige Gerätenummer) wird weder gespeichert noch protokolliert.

## Systemkopie und NBD-Server

- Das Telefon arbeitet auf einer Kopie unter
  `~/.local/share/falloutos/<gerät>/system.img`. Das gebaute Image bleibt
  unverändert. Nach einem neuen Build gilt die Kopie als veraltet, weil Kernel
  und Module sonst nicht zusammenpassen; „Zurücksetzen" legt sie neu an.
- Der Server lauscht nur auf `172.16.42.2:9999`, der Adresse des USB-Netzes, und
  nimmt nur Verbindungen von `172.16.42.1` an. NBD selbst kennt keine Anmeldung.
- Eine Dateisperre verhindert zwei Server auf derselben Kopie.

## Tests

`scripts/test.sh tools` prüft, alles offline:

- Erkennung mit nachgebautem sysfs-Baum, auch iPhone 5 und fremde Modelle mit
  gleicher Chip-Kennung (`test_iphone.py`).
- Systemkopie und NBD-Server, auch gegen `qemu-img`/`qemu-io` und den
  `nbd-client` aus dem iPhone-Image (`test_iphone.py`).
- Den gesamten Startablauf gegen ein simuliertes iPhone (`simphone.py`):
  vollständiger Start, Abbruch in jedem Schritt, falsches Modell, Exploit hängt,
  iPhone meldet sich nicht zurück, iOS statt Linux, Firewall, abgerissene
  Verbindung, veraltete Kopie (`test_boot.py`).
- Den Download der Startdateien gegen einen lokalen Server mit Range-Requests,
  inklusive Prüfsumme und Wiederholung bei Abbruch (`test_boot.py`).
- Die Oberfläche unsichtbar per `--selftest` (`test_boot.py`, Klasse `Gui`).

Keiner dieser Tests geht ins Internet oder benutzt ein echtes iPhone.
