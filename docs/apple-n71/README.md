# Apple iPhone 6s (apple-n71) – FalloutOS Netboot

Stand: 2026-12-18. Geräteschicht: [`devices/apple-n71/`](../../devices/apple-n71/).
Gemeinsame Architektur: [../architektur.md](../architektur.md).

## Status

| Komponente | Stand |
|---|---|
| Basis | generischer pmOS/Nura-Port `device-apple-idevice`, 146 gepinnte Pakete |
| Modellvarianten | N71 (Samsung A9) und N71m (TSMC A9); nicht iPhone 6s Plus |
| Kernel | `linux-postmarketos-apple-16k` 7.0.12-r0, 16-KiB-Seiten |
| DTBs | `s8000-n71.dtb` (`apple,n71`) und `s8003-n71m.dtb` (`apple,n71m`) |
| Boot | DFU/checkm8 → PongoOS → m1n1 → Linux; tethered, kein Flashen |
| Rootfs | `out/apple-n71/falloutos-apple-n71.img`, über NBD bereitgestellt |
| Payloads | `m1n1-linux.bin` für PongoOS, `m1n1-linux.macho` für remote_boot |
| Konsolen | Display `tty1`, Apple-UART `ttySAC0:115200` |
| Geprüft | Build, Paket-Pins, Image-/Payload-Hashes und Offline-Payload-Tests bestanden |
| **Auf Hardware getestet** | **nein** |

Die beiden DTBs werden in denselben Payload gehängt. m1n1 wählt anhand des
ADT-`target-type` die passende Variante. Der FalloutOS-Core erkennt beide
Compatibles als `apple-n71`; die Kernel-Kommandozeile setzt denselben Codenamen
zusätzlich explizit.

## Bauen und offline testen

```sh
scripts/fetch-tools.sh          # einmal, falls die Werkzeuge noch fehlen
scripts/build.sh apple-n71
scripts/test.sh apple-n71
```

Die Lockdatei ist bereits enthalten. Nur zum bewussten Aktualisieren der Pakete:

```sh
scripts/pmos-lock.py apple-n71
```

`APK_SNAP_DIR=apple-n71` hält Index und APK-Schnappschuss unter
`work/cache/apk/apple-n71/` getrennt von den anderen Geräten. Der Build braucht
kein Root und schreibt nichts auf ein Telefon.

Wichtige Ausgaben:

```text
out/apple-n71/falloutos-apple-n71.img       NBD-Image, nicht flashen
out/apple-n71/m1n1-linux.bin               PongoOS-Payload
out/apple-n71/m1n1-linux.macho             remote_boot-Payload
out/apple-n71/monitor-stub.macho           zweite Datei für remote_boot
out/apple-n71/boot/                        Kernel, Initramfs, DTBs, cmdline
```

Die zugehörigen `.sha256`-Dateien werden vom Build erzeugt und vom Test geprüft.

## Boot auf eigener Hardware

Voraussetzungen sind ein vom checkm8-Bug betroffenes eigenes iPhone 6s, DFU,
die von Upstream benötigten palera1n-/PongoOS-Werkzeuge und ein Host mit
USB-Netzwerk. Die Installation und Bedienung dieser Werkzeuge ist im
[generischen Nura-Apple-Guide](https://wiki.nura.eco/wiki/Apple_Generic_iDevice_(apple-idevice)#Booting)
beschrieben. Dort steht auch, dass pmbootstrap für diesen Port derzeit nicht
flashen kann.

1. Das NBD-Image auf dem Host bereitstellen. Der pmOS-Netboot-Hook erwartet
   standardmäßig den Host `172.16.42.2` und TCP-Port `9999`; Host-Adresse,
   Firewall und `nbd-server` müssen dafür eingerichtet sein. Der Aufruf lautet
   nach der Netzwerkeinrichtung beispielsweise:

   ```sh
   nbd-server 172.16.42.2@9999 "$PWD/out/apple-n71/falloutos-apple-n71.img" -d
   ```

   Das ist ein Host-Schritt und nicht Bestandteil des rootless Builds.
2. Das Telefon in den DFU-Modus versetzen und PongoOS nach der Upstream-Anleitung
   starten. Danach den raw Payload senden und `bootm` ausführen, beispielsweise:

   ```sh
   printf '/send %s\nbootm\n' "$PWD/out/apple-n71/m1n1-linux.bin" | pongoterm
   ```

3. Für remote_boot stattdessen `m1n1-linux.macho` zusammen mit dem aus dem
   Paket `m1n1-apple-idevice` stammenden `idevice-monitor-stub.macho` verwenden.
   Die modellabhängigen iBSS/iBEC-/DeviceTree-Dateien und die Vorbereitung
   beschreibt der Upstream-Guide.

Nach dem Boot sollte die serielle Konsole Kernelmeldungen zeigen und der
FalloutOS-Login auf `tty1` beziehungsweise `ttySAC0` erscheinen. Beim ersten
Start bleibt das Rootfs auf dem NBD-Host; es wird keine Root-Partition auf dem
Telefon vergrößert oder beschrieben.

## Grenzen und offene Hardwaretests

- Der Boot ist **tethered**: Nach jedem Neustart sind DFU/PongoOS, m1n1 und
  NBD erneut erforderlich. Das Image ist nicht für den internen Speicher.
- Upstream meldet für den generischen Port unter anderem Display und USB-Netboot
  als funktionsfähig, Touch, WLAN und Flashing dagegen nicht. Das ist keine
  FalloutOS-Hardwarezusage; Display, Touch, USB-Netzwerk und NBD müssen auf dem
  konkreten N71/N71m-Gerät noch getestet werden.
- `FALLOUTOS_INPUT=touch` ist nur die Geräteklasse für eine spätere UI. Ein
  funktionierender Touchscreen oder eine Bildschirmtastatur ist damit nicht
  behauptet.
- Die Offline-Tests prüfen Formate, Compatibles, Kommandozeile und Hashes. Sie
  ersetzen weder einen Apple-QEMU-Test noch einen echten DFU-/NBD-Boot.
- Das ursprüngliche iPhone 5 (A6, 32 Bit, `apple-n41`) ist ein anderes Gerät
  und wird von diesem ARM64-Port nicht abgedeckt.

## Dateien

| Datei | Inhalt |
|---|---|
| `device.conf` | Architektur, Netboot-Backend, DTB-Liste, reproduzierbares NBD-Layout |
| `packages`, `packages.lock` | generischer Apple-Port, 16K-Kernel, m1n1 und Netboot-Hook |
| `profile.conf` | N71/N71m-Erkennung, Konsolen und Eingabetyp |
| `rootfs/etc/deviceinfo` | gzip, 512-Byte-NBD-Sektoren, beide DTBs und cmdline-Erzeugung |
| `rootfs/usr/lib/kernel-cmdline.d/` | serielle Konsole, Display-Konsole und `falloutos.device=apple-n71` |
| `build.sh`, `test.sh` | Build-Einstieg und Offline-Artefakttests |
