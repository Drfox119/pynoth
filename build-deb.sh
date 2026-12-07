#!/usr/bin/env bash
# Build a local Debian package for pynoth (all architectures, pure Python).
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
pkg=pynoth
version="${VERSION:-1.1.2-1}"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT

install -Dm755 "$here/packaging/pynoth" "$stage/usr/bin/pynoth"
install -Dm755 "$here/packaging/pynoth-restart" "$stage/usr/bin/pynoth-restart"
install -Dm644 "$here/src/island.py" "$stage/usr/share/pynoth/island.py"
install -Dm644 "$here/src/style.css" "$stage/usr/share/pynoth/style.css"
install -Dm644 "$here/packaging/pynoth.conf" "$stage/usr/share/hyprland/pynoth.conf"
install -Dm644 "$here/packaging/README.Debian" "$stage/usr/share/doc/pynoth/README.Debian"
install -Dm644 "$here/LICENSE" "$stage/usr/share/doc/pynoth/copyright"
install -Dm644 "$here/LICENSE" "$stage/usr/share/doc/pynoth/CC-BY-NC-4.0.txt"

mkdir -p "$stage/DEBIAN"
cat > "$stage/DEBIAN/control" <<EOF
Package: $pkg
Version: $version
Section: x11
Priority: optional
Architecture: all
Maintainer: Drfox119 <Drfox119@users.noreply.github.com>
Homepage: https://github.com/Drfox119/pynoth
Depends: python3, python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, gir1.2-gtklayershell-0.1, python3-jeepney, playerctl
Recommends: sway-notification-center, wireplumber, hyprland, fonts-jetbrains-mono, pavucontrol, blueman, bluez-obexd
Description: Dynamic Island notch for Hyprland
 A GTK3 layer-shell overlay at the top center of the screen showing the
 clock, media info and playback controls from MPRIS players via playerctl,
 album art, volume, notifications and optional weather.
 Licensed CC BY-NC 4.0; non-commercial use with attribution only.
EOF

out="$here/${pkg}_${version}_all.deb"
dpkg-deb --root-owner-group --build "$stage" "$out"
echo "Built $out"
