#!/usr/bin/env bash
# Add Kestrel Control to the Ubuntu app menu and the desktop. Safe to re-run.
#   ./install_desktop.sh            install
#   ./install_desktop.sh --remove   take it away again
set -e
DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
APPS="$HOME/.local/share/applications"
ENTRY="$APPS/kestrel-control.desktop"
DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"

if [ "$1" = "--remove" ]; then
  rm -f "$ENTRY" "$DESKTOP_DIR/kestrel-control.desktop"
  echo "Removed Kestrel Control shortcuts."
  exit 0
fi

chmod +x "$DIR/kestrel-control"
mkdir -p "$APPS"
cat > "$ENTRY" <<EOF
[Desktop Entry]
Type=Application
Name=Kestrel Control
GenericName=Drone monitor
Comment=Watch Kestrel patrol drones and review alerts (watch only)
Exec="$DIR/kestrel-control"
Icon=$DIR/control/assets/kestrel_icon.png
Terminal=false
Categories=Utility;Monitor;
StartupWMClass=kestrel-control
Actions=demo;

[Desktop Action demo]
Name=Demo (simulated)
Exec="$DIR/kestrel-control" --demo
EOF
chmod +x "$ENTRY"
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" 2>/dev/null || true
echo "Added to the app menu: $ENTRY"

if [ -d "$DESKTOP_DIR" ]; then
  cp "$ENTRY" "$DESKTOP_DIR/kestrel-control.desktop"
  chmod +x "$DESKTOP_DIR/kestrel-control.desktop"
  # GNOME asks before running desktop launchers until they're marked trusted.
  gio set "$DESKTOP_DIR/kestrel-control.desktop" metadata::trusted true 2>/dev/null || true
  echo "Added desktop icon: $DESKTOP_DIR/kestrel-control.desktop"
  echo "(If Ubuntu shows it greyed out: right-click it > Allow Launching.)"
else
  echo "No desktop folder found; skipped the desktop icon (the menu entry still works)."
fi
