#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Security-Kbd-Asus — 100% Vibe Coded project.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GUI_SRC="$PROJECT_DIR/gui/security-kbd-asus-gui.py"
DESKTOP_SRC="$PROJECT_DIR/security-kbd-asus.desktop"
INSTALL_DIR="/usr/local/share/security-kbd-asus"
DESKTOP_DST="/usr/share/applications/security-kbd-asus.desktop"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run as root: sudo bash $0" >&2
  exit 1
fi

[[ -f "$GUI_SRC" ]] || { echo "Missing $GUI_SRC" >&2; exit 1; }
[[ -f "$DESKTOP_SRC" ]] || { echo "Missing $DESKTOP_SRC" >&2; exit 1; }
install -d -m 0755 "$INSTALL_DIR"
install -m 0755 "$GUI_SRC" "$INSTALL_DIR/security-kbd-asus-gui.py"
install -m 0644 "$DESKTOP_SRC" "$DESKTOP_DST"
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
echo "Installed GUI launcher: $DESKTOP_DST"
