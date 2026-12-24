# fallout-ui – Demo (Wegwerf)

**Das ist nicht die echte fallout-ui.** Es ist ein Platzhalter, nur damit das
Retro-Menü auf echter Hardware (Raspberry Pi 3B) sichtbar wird, bevor die
richtige Oberfläche gebaut ist. Die echte fallout-ui wird später gemeinsam neu
gebaut; dieser Ordner kann dann ersatzlos gelöscht werden.

- Eine einzige Datei: [`rootfs/usr/local/bin/fallout-ui`](rootfs/usr/local/bin/fallout-ui),
  ein POSIX-sh-Skript mit ANSI-Farben. Das Pi-Image hat nichts anderes (kein
  Python, kein dialog, kein ncurses) und läuft auf der Linux-Konsole.
- Sie liest den Session-Vertrag aus der Umgebung
  (`FALLOUTOS_DEVICE`, `FALLOUTOS_DEVICE_NAME`, `FALLOUTOS_INPUT`,
  `FALLOUTOS_PROFILE`), wie in
  [`core/.../session`](../../core/rootfs/usr/libexec/falloutos/session) beschrieben.
- Tasten: Pfeile oder `j`/`k` bewegen, `1`–`6` springen, `Enter` öffnet,
  `Q` beendet. Der Punkt „TERMINAL" öffnet eine Shell (`exit` kehrt zurück).

## Ins Image bringen

Der Image-Builder nimmt bei gesetztem `EXTRA_OVERLAY` einen zusätzlichen
Dateibaum auf. Für den Pi:

```sh
EXTRA_OVERLAY="$PWD/tools/fallout-ui-demo/rootfs" scripts/build.sh rpi3b
```

Ohne `EXTRA_OVERLAY` ändert sich am Build nichts; das Standard-Image bleibt
bitgenau reproduzierbar und enthält diese Demo **nicht**. Das so gebaute Image
ist wegen der zusätzlichen Datei nicht mehr identisch mit dem Standard-Image —
es ist nur für den Test gedacht.

## Grenzen

- Nur ein Platzhalter, keine echte Funktion hinter den meisten Menüpunkten.
- Nicht in den Offline-Tests; nicht auf Reproduzierbarkeit ausgelegt.
- Nicht in `core/` oder `devices/`, damit nichts am System hängen bleibt.
