# Roadmap

## v1.0 — Stable Linux release

Scope:

- ASUS keyboard sysfs backlight only
- systemd journald/logind event sources
- Omarchy shell lock status support
- GTK GUI
- UDP/TCP/HTTP local control

## v1.x — Linux hardening

- Authentication for the control port (it currently has none and relies on staying on `127.0.0.1`)
- Detect elevation through `su`, `pkexec`, `doas` and `run0` (only `sudo` is watched today)
- Optional OpenRGB backend for external RGB keyboards
- Config validation command (`security-kbd-asus --check`)
- GUI launch wrapper for systems without PyGObject installed globally
- Packaging: AUR/PKGBUILD, .desktop icon, screenshots

## v2.0 — Portable core

Planned architecture:

- Platform-independent state engine and config model
- Pluggable keyboard backends
- Pluggable event providers
- Portable GUI (web UI or Qt)
- Per-platform services:
  - Linux: systemd
  - Windows: Windows Service / scheduled task
  - macOS: launchd

Platform support would be capability-based, not guaranteed feature parity:

- Windows: OpenRGB/vendor SDKs, Windows Event Log/session APIs
- macOS: OpenRGB for external keyboards, screen-lock APIs, best-effort sudo logging
- Built-in keyboard RGB control varies heavily by device and is not universally available
