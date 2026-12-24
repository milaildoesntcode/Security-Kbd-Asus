#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Security-Kbd-Asus — 100% Vibe Coded project.
set -euo pipefail

DAEMON_DST="/usr/local/bin/security-kbd-asus"
SERVICE_DST="/etc/systemd/system/security-kbd-asus.service"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run as root: sudo bash $0" >&2
  exit 1
fi

systemctl disable --now security-kbd-asus.service 2>/dev/null || true
rm -f "$SERVICE_DST"
rm -f "$DAEMON_DST"
systemctl daemon-reload

cat <<'EOF'
Removed service and daemon.
Kept /etc/security-kbd-asus/kbd-color.conf (and any backups) so your settings are preserved.
EOF
