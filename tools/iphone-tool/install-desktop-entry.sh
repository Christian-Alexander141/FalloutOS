#!/bin/sh
# Add "FalloutOS iPhone-Starter" to the application menu of the current user
# (~/.local/share/applications). Nothing system-wide, no root.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
dir=${XDG_DATA_HOME:-$HOME/.local/share}/applications
mkdir -p "$dir"
cat > "$dir/falloutos-iphone.desktop" <<EOD
[Desktop Entry]
Type=Application
Name=FalloutOS iPhone-Starter
Comment=FalloutOS über das Lightning-Kabel auf einem iPhone starten
Exec="$here/falloutos-iphone"
Icon=phone
Terminal=false
Categories=System;Utility;
EOD
echo "installiert: $dir/falloutos-iphone.desktop"
