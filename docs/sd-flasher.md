# SD-Karten-Werkzeug

Grafisches Werkzeug, das ein FalloutOS-Image (z. B. für den Raspberry Pi 3B)
auf eine SD-Karte schreibt und danach prüft. Code:
[`tools/sd-flasher/`](../tools/sd-flasher/).

```sh
tools/sd-flasher/falloutos-flasher                  # nimmt das neueste SD-Karten-Image aus out/
tools/sd-flasher/falloutos-flasher --image out/rpi3b/falloutos-rpi3b.img
tools/sd-flasher/install-desktop-entry.sh           # optional: Eintrag im Startmenü
```

Voraussetzungen: Python 3 mit PyGObject und GTK 3 (`python3-gi`,
`gir1.2-gtk-3.0`), udisks2, ein polkit-Agent (bringt jeder Desktop mit).
Getestet unter Ubuntu 24.04 mit Cinnamon (X11).

## Ablauf

1. Image wählen. Liegt daneben eine `.sha256`-Datei (der Build legt sie an),
   wird das Image vor dem Schreiben dagegen geprüft; bei Abweichung wird
   nichts geschrieben.
2. SD-Karte wählen. Die Liste aktualisiert sich selbst, wenn eine Karte
   eingesteckt oder entfernt wird.
3. „Schreiben“ → Bestätigung mit Name, Größe und Gerätepfad der Karte.
4. Eingehängte Partitionen der Karte werden ausgehängt, dann fragt der Desktop
   einmal nach dem Passwort (polkit, Aktion `org.freedesktop.udisks2.open-device`).
5. Schreiben mit Fortschritt, Geschwindigkeit und Restzeit; danach `fsync`.
6. Prüfen (abschaltbar): Die Karte wird am Seiten-Cache vorbei zurückgelesen
   und mit der Prüfsumme des Geschriebenen verglichen.
7. Auswerfen (abschaltbar).

Das Programm selbst läuft nie als root. Den Schreibzugriff auf genau dieses
eine Laufwerk vergibt udisks2 (`Block.OpenForRestore`) nach der
Passwortabfrage, wie bei GNOME Disks.

## Sicherheitsregeln

- Nur Laufwerke, die udisks2 als wechselbar meldet (`Removable` oder
  `MediaRemovable`), erscheinen überhaupt; interne Platten nie.
- Gesperrt wird ein Laufwerk, wenn udisks2 es als Systemlaufwerk markiert
  (`HintSystem`), wenn eine seiner Partitionen unter `/`, `/boot`, `/home`,
  `/usr`, `/var` u. a. eingehängt ist, wenn es Swap enthält oder wenn es kleiner
  als das Image ist.
- Laufwerke über 128 GiB: Die Bestätigung lässt sich erst nach dem Häkchen
  „Ich habe geprüft: das ist das richtige Laufwerk“ klicken (externe
  Festplatten sind die typische Verwechslung).
- Vor dem Schreiben wird die Laufwerksliste neu eingelesen; ist die Karte
  inzwischen weg oder gesperrt, passiert nichts.
- Abbrechen ist jederzeit möglich; die Karte ist dann unvollständig
  beschrieben und muss neu beschrieben werden.

## Getestet – und was nicht

| Test | Ergebnis |
|---|---|
| `tools/sd-flasher/test_core.py` (auch in `scripts/test.sh`): Laufwerksauswahl mit nachgebildeten udisks2-Daten (interne NVMe/SSD, leerer Kartenleser, Karte mit eingehängter Partition), zu klein, Systempartition, Swap, großes Laufwerk; Schreiben, Prüfen, Auswerfen gegen Dateien; falsche Prüfsumme schreibt nichts; beschädigte Karte wird erkannt; Abbrechen | 12/12 |
| udisks2 dieses Rechners, nur lesend | interne NVMe (512 GB) und SSD (2 TB) erscheinen nicht; Kartenleser ohne Karte erscheinen nicht |
| Oberfläche unsichtbar (Offscreen) mit Testdatei als Ziel: echtes Pi-Image (2 GiB) prüfen, schreiben, zurücklesen | Datei identisch mit dem Image; Bedienelemente danach im richtigen Zustand |
| Bestätigungsdialog | normale Karte: sofort bestätigbar; 1-TB-Laufwerk: erst nach dem Häkchen |

**Nicht getestet:** das Schreiben auf eine echte SD-Karte, d. h. die
polkit-Abfrage und `OpenForRestore`/`OpenForBackup` von udisks2 auf einem
echten Gerät. Dafür braucht es eine eingesteckte Karte und dein Passwort.

Ohne Karte ausprobieren: `--test-target /tmp/test.img` bietet zusätzlich eine
normale Datei als Ziel an („[Test] Datei statt Karte“).
