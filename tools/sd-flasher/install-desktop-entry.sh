#!/bin/sh
# Add "FalloutOS SD-Karten-Werkzeug" to the application menu of the current
# user (~/.local/share/applications). Nothing system-wide, no root.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
dir=${XDG_DATA_HOME:-$HOME/.local/share}/applications
mkdir -p "$dir"
cat > "$dir/falloutos-flasher.desktop" <<EOD
[Desktop Entry]
Type=Application
Name=FalloutOS SD-Karten-Werkzeug
Comment=FalloutOS-Image auf eine SD-Karte schreiben und prüfen
Exec="$here/falloutos-flasher"
Icon=media-flash
Terminal=false
Categories=System;Utility;
EOD
echo "installiert: $dir/falloutos-flasher.desktop"
