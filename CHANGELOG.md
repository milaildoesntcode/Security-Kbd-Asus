# Changelog

All notable changes to this project are documented here.

## [1.0.0] - 2026-12-19

### Added

- Stable Linux release structure with README, license, release notes, and roadmap
- Clear **100% Vibe Coded** project attribution; see `docs/ATTRIBUTION.md`
- Configurable `other_user` color state (blue by default)
- Configurable desktop identity options: `primary_user`, `primary_uid`, `wayland_display`, `display`
- Optional UDP/TCP/HTTP local control listener
- GTK GUI with state color pickers, timing controls, environment fields, network settings, previews, and service status
- Install/uninstall scripts for daemon, service, config, and GUI launcher

### Changed

- Licensed the project under **GPL-3.0-or-later**
- Replaced personal placeholder identity values with generic examples
- Restyled the GUI with a Voyager-inspired dark telemetry theme, status LEDs, and command bar
- Organized the GUI into Configuration / Diagnostics / Reference tabs, with every config option on the Configuration tab

### Notes

- Scope is Linux/ASUS/systemd/Omarchy for v1.
- Cross-platform backends are planned for v2; see `docs/ROADMAP.md`.
