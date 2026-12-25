# Changelog

All notable changes to this project are documented here.

## [Unreleased]

### Added

- `degraded` state (purple by default): shown instead of green when sudo events may be getting lost, because the journal cannot be read or journald is dropping messages from a login session. `STATUS` reports it as `degraded` and `degraded_reason`
- The daemon checks every 30 seconds that it can read back a message it logged, and restarts its journal reader if it cannot

### Fixed

- `elevated` is held for any root shell started with sudo (`sudo -i`, `sudo -s`, `sudo bash`, ...), not only `sudo su`
- Colors are no longer saved to the BIOS on every write (dozens of times per fade)
- `STATUS` is valid JSON during an override without a time limit (`override_remaining` is `null` instead of `Infinity`)
- `RELOAD` clears a manual override, as documented
- `scripts/install.sh` restarts the service, so an upgrade runs the new daemon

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
