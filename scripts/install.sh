#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Security-Kbd-Asus — 100% Vibe Coded project.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DAEMON_SRC="$PROJECT_DIR/daemons/security-kbd-asus.py"
SERVICE_SRC="$PROJECT_DIR/systemd/security-kbd-asus.service"
CONFIG_SRC="$PROJECT_DIR/config/kbd-color.conf.example"

DAEMON_DST="/usr/local/bin/security-kbd-asus"
SERVICE_DST="/etc/systemd/system/security-kbd-asus.service"
CONFIG_DIR="/etc/security-kbd-asus"
CONFIG_DST="$CONFIG_DIR/kbd-color.conf"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run as root: sudo bash $0" >&2
  exit 1
fi

for f in "$DAEMON_SRC" "$SERVICE_SRC" "$CONFIG_SRC"; do
  [[ -f "$f" ]] || { echo "Missing required file: $f" >&2; exit 1; }
done

install -d -m 0755 "$CONFIG_DIR"
install -m 0755 "$DAEMON_SRC" "$DAEMON_DST"

if [[ -f "$CONFIG_DST" ]]; then
  ts="$(date +%Y%m%d%H%M%S)"
  cp -a "$CONFIG_DST" "$CONFIG_DST.bak.$ts"
  echo "Backed up existing config to $CONFIG_DST.bak.$ts"
else
  primary_user="${SUDO_USER:-$(loginctl list-sessions --no-legend 2>/dev/null | awk '$6 == "user" { print $3; exit }')}"
  primary_user="${primary_user:-$(id -un 1000 2>/dev/null || true)}"
  primary_user="${primary_user:-desktopuser}"
  primary_uid="$(id -u "$primary_user" 2>/dev/null || echo 1000)"

  sed \
    -e "s|^primary_user=.*|primary_user=$primary_user|" \
    -e "s|^primary_uid=.*|primary_uid=$primary_uid|" \
    "$CONFIG_SRC" > "$CONFIG_DST"
  chmod 0644 "$CONFIG_DST"
  echo "Installed default config to $CONFIG_DST (primary_user=$primary_user, primary_uid=$primary_uid)"
fi

install -m 0644 "$SERVICE_SRC" "$SERVICE_DST"
systemctl daemon-reload
systemctl enable security-kbd-asus.service
# "enable --now" would leave an already running old daemon in place on upgrade.
systemctl restart security-kbd-asus.service

echo
echo "Installed security-kbd-asus."
echo "Daemon: $DAEMON_DST"
echo "Config: $CONFIG_DST"
echo "Service: security-kbd-asus.service"
echo
systemctl --no-pager status security-kbd-asus.service || true
