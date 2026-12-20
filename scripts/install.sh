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
SERVICE_NAME="security-kbd-asus.service"
CONFIG_DIR="/etc/security-kbd-asus"
CONFIG_DST="$CONFIG_DIR/kbd-color.conf"
RGB_ATTR="/sys/class/leds/asus::kbd_backlight/kbd_rgb_mode"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run as root: sudo bash $0" >&2
  exit 1
fi

# Fail before touching the system if a hard requirement is missing.
if ! command -v systemctl >/dev/null 2>&1; then
  echo "systemctl not found. Security-Kbd-Asus needs a systemd-based Linux system." >&2
  exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 not found. Install Python 3.9 or newer, then run this script again." >&2
  exit 1
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
  echo "python3 is older than 3.9. Install Python 3.9 or newer, then run this script again." >&2
  exit 1
fi

for f in "$DAEMON_SRC" "$SERVICE_SRC" "$CONFIG_SRC"; do
  [[ -f "$f" ]] || { echo "Missing required file: $f" >&2; exit 1; }
done

# True if the argument is the name of an existing account.
user_exists() {
  [[ -n "$1" ]] && id -u -- "$1" >/dev/null 2>&1
}

# Print the name of the desktop user, or nothing if it cannot be determined.
# Session properties are read by name, so this does not depend on the column
# layout that a particular systemd version prints for `loginctl list-sessions`.
# Every loginctl call is allowed to fail without aborting the script.
detect_primary_user() {
  local sid class name

  if [[ -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]] && user_exists "$SUDO_USER"; then
    printf '%s\n' "$SUDO_USER"
    return 0
  fi

  if command -v loginctl >/dev/null 2>&1; then
    while read -r sid _; do
      [[ -n "$sid" ]] || continue
      class="$(loginctl show-session "$sid" -p Class --value 2>/dev/null || true)"
      [[ "$class" == "user" ]] || continue
      name="$(loginctl show-session "$sid" -p Name --value 2>/dev/null || true)"
      [[ "$name" != "root" ]] || continue
      user_exists "$name" || continue
      printf '%s\n' "$name"
      return 0
    done < <(loginctl list-sessions --no-legend 2>/dev/null || true)
  fi

  name="$(getent passwd 1000 2>/dev/null | cut -d: -f1 || true)"
  if [[ -z "$name" ]]; then
    name="$(id -un 1000 2>/dev/null || true)"
  fi
  if [[ -n "$name" ]]; then
    printf '%s\n' "$name"
  fi
  return 0
}

install -d -m 0755 "$CONFIG_DIR"
install -m 0755 "$DAEMON_SRC" "$DAEMON_DST"

if [[ -f "$CONFIG_DST" ]]; then
  echo "Kept existing config $CONFIG_DST unchanged (no backup copy is made)."
  echo "Options added in newer versions use their built-in defaults until you add them;"
  echo "see $CONFIG_SRC for the full list."
else
  primary_user="$(detect_primary_user)"
  detected=1
  if [[ -z "$primary_user" ]]; then
    primary_user="desktopuser"
    detected=0
  fi
  primary_uid="$(id -u -- "$primary_user" 2>/dev/null || echo 1000)"

  # Fill in the template without sed, so no character in a user name can be
  # interpreted as a pattern or replacement. A trailing CR is dropped in case
  # the template was checked out with Windows line endings.
  tmp_conf="$(mktemp "$CONFIG_DIR/.kbd-color.conf.XXXXXX")"
  trap 'rm -f "$tmp_conf"' EXIT
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    case "$line" in
      primary_user=*) printf 'primary_user=%s\n' "$primary_user" ;;
      primary_uid=*)  printf 'primary_uid=%s\n' "$primary_uid" ;;
      *)              printf '%s\n' "$line" ;;
    esac
  done < "$CONFIG_SRC" > "$tmp_conf"
  chmod 0644 "$tmp_conf"
  mv -f "$tmp_conf" "$CONFIG_DST"
  trap - EXIT

  echo "Installed default config to $CONFIG_DST (primary_user=$primary_user, primary_uid=$primary_uid)"
  if [[ "$detected" -eq 0 ]]; then
    echo "WARNING: could not detect the desktop user. Set primary_user and primary_uid in" >&2
    echo "         $CONFIG_DST, then run: sudo systemctl restart $SERVICE_NAME" >&2
  fi
fi

install -m 0644 "$SERVICE_SRC" "$SERVICE_DST"
systemctl daemon-reload
systemctl enable "$SERVICE_NAME"
# restart (not "enable --now"): on an upgrade the service is already running
# and must be restarted to pick up the newly installed daemon.
if ! systemctl restart "$SERVICE_NAME"; then
  echo "ERROR: $SERVICE_NAME did not start. Check: journalctl -u $SERVICE_NAME -n 50 --no-pager" >&2
  exit 1
fi

echo
echo "Installed security-kbd-asus."
echo "Daemon: $DAEMON_DST"
echo "Config: $CONFIG_DST"
echo "Service: $SERVICE_NAME"
echo
systemctl --no-pager status "$SERVICE_NAME" || true

if [[ ! -e "$RGB_ATTR" ]]; then
  {
    echo
    echo "WARNING: $RGB_ATTR does not exist."
    echo "         The service is installed, but it cannot change the keyboard color on this"
    echo "         machine. The attribute is only provided for ASUS models whose keyboard RGB"
    echo "         is driven by the asus-wmi kernel driver (mainly TUF Gaming); the"
    echo "         asus::kbd_backlight directory on its own is not enough."
  } >&2
fi
