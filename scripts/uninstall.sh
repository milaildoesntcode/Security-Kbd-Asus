#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Security-Kbd-Asus — 100% Vibe Coded project.
set -euo pipefail

DAEMON_DST="/usr/local/bin/security-kbd-asus"
SERVICE_DST="/etc/systemd/system/security-kbd-asus.service"
SERVICE_NAME="security-kbd-asus.service"
GUI_DIR="/usr/local/share/security-kbd-asus"
GUI_DST="$GUI_DIR/security-kbd-asus-gui.py"
DESKTOP_DST="/usr/share/applications/security-kbd-asus.desktop"
CONFIG_DIR="/etc/security-kbd-asus"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run as root: sudo bash $0" >&2
  exit 1
fi

# Service and daemon
systemctl disable --now "$SERVICE_NAME" 2>/dev/null || true
rm -f "$SERVICE_DST"
rm -f "$DAEMON_DST"
systemctl daemon-reload 2>/dev/null || true

# GUI and launcher (installed by scripts/install-gui.sh)
rm -f "$GUI_DST"
if [[ -d "$GUI_DIR" ]]; then
  # Only removed when empty, so files someone else put there are left alone.
  rmdir "$GUI_DIR" 2>/dev/null || true
fi
rm -f "$DESKTOP_DST"
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi

cat <<EOF
Removed the service, the daemon, the GUI and its application launcher.
Kept $CONFIG_DIR (kbd-color.conf and any *.bak.* copies made by older
installer versions) so your settings are preserved.
To remove the settings as well: sudo rm -r $CONFIG_DIR
The keyboard keeps the last color the daemon wrote until something else changes it.
EOF
