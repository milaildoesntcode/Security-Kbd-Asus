# v1.0.0 — Stable Linux Release

First stable release of Security-Kbd-Asus.

This is a **100% Vibe Coded** project. Vibe Coded is credited as the creator; no
individual human is credited with doing the work. Released under
**GPL-3.0-or-later**.

## Included

- ASUS built-in keyboard RGB control via sysfs
- Security states:
  - normal
  - elevated (`sudo su` shell)
  - flash (single sudo command)
  - locked
  - other_user (another active login session)
- Smooth fade back to normal after elevated/flash states
- Fully configurable colors and timings
- Configurable desktop identity for lock checks
- Optional local control listener:
  - UDP
  - TCP
  - HTTP
- GTK GUI for configuration, previews, status, and applying changes
- systemd service and install/uninstall scripts

## Notes

- Linux only in this release.
- Requires an ASUS keyboard exposing `/sys/class/leds/asus::kbd_backlight/kbd_rgb_mode` (mainly TUF Gaming models).
- Network listener is disabled by default and should stay bound to `127.0.0.1`.
- Existing configs are left untouched by `scripts/install.sh`.

## Upgrade from earlier local/dev setup

1. Pull or download the release.
2. Run `sudo bash scripts/install.sh`; your existing config is kept as it is.
3. Run `sudo bash scripts/install-gui.sh`.
4. Use the GUI **Reload** button to import current config values, then **Save & Apply**.
