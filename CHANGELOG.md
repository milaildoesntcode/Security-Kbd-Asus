# Changelog

All notable changes to this project are documented here.

## [Unreleased]

### Added

- `CLEAR` command and `POST /clear`: drop the manual override without reloading the config
- `POST /state`: HTTP counterpart of the `STATE` command
- `stopped` color (default white) and `STATE stopped`
- Config keys `bios_save`, `wake_backlight` and `omarchy_shell`
- Status key `override_rgb`
- `.gitattributes` forcing LF line endings, so the scripts are not broken by a Windows checkout

### Fixed

- Elevated (red) is now held for any root shell started through sudo (`sudo su`, `sudo -i`, `sudo -s`, `sudo bash`, `sudo zsh`, ...), not only `sudo su`
- An open root shell is still shown after a daemon restart (the journal is replayed), and entries whose sudo process is gone are dropped
- Session and lock detection read logind properties by name and no longer depend on the `loginctl` column layout of a particular systemd version
- The daemon no longer saves the color to the BIOS on every write (about 75 writes per fade); it now writes with `cmd` 0 (set only) unless `bios_save=1`
- `STATUS` output is always valid JSON: `override_remaining` is `null` for an indefinite override instead of `Infinity`
- `RELOAD` now drops the manual override, as documented; before, it only re-read the config
- A bad `seconds` value returns `ERR bad duration`
- A blank line sent over TCP is answered with `ERR empty`, like an empty UDP datagram; before, it got no reply
- A control listener that cannot bind logs a clear one-line error, and the daemon keeps running without it
- `scripts/install.sh` restarts the service, so an upgrade runs the new daemon (`enable --now` did not restart a running service)
- `scripts/install.sh` detects the primary user from `SUDO_USER` or logind session properties and no longer parses `loginctl` columns; the user name is written to the config without `sed`
- `scripts/install.sh` stops early with a message if `python3` (3.9 or newer) or `systemctl` is missing, and warns if `kbd_rgb_mode` does not exist
- `scripts/install-gui.sh` checks that the `.desktop` file exists before installing anything
- `scripts/uninstall.sh` also removes the GUI and its application launcher
- GUI asks for authorization once per Save / Save & Apply, and a dismissed prompt cancels the action
- README: corrected the color format description (the old text said both "mode 0 = static" and "use mode 1") and the hardware requirement (`kbd_rgb_mode`, mainly TUF Gaming models)

### Changed

- **Priority:** a manual override (`COLOR` / `STATE`) now ranks below `locked`, `elevated`, `flash` and `other_user`. It is only displayed while the real state would be fade or normal; previously it was the highest priority
- **HTTP:** state changes are `POST` only. `GET /color?r=..&g=..&b=..` is gone; `GET` on `/color`, `/state`, `/clear` or `/reload` returns `405`
- **HTTP:** `POST /color` requires a JSON body with `Content-Type: application/json`; form-encoded bodies are no longer accepted (`415`)
- **Exit color:** when the daemon stops it writes the `stopped` color (default white) instead of the green `normal` color
- **Brightness:** the daemon no longer raises a zero backlight brightness on its own; set `wake_backlight=1` to get that behavior back
- **Installer:** an existing config is left untouched and no `kbd-color.conf.bak.*` backup copy is made on each run
- Only the red, green and blue fields of a color value are used; `cmd`, `mode` and `speed` are accepted and ignored
- Status: `override_active` is `true` for an override that is set but hidden by a higher state, and `override_remaining` is `null` when there is no override
- `seconds` for `COLOR` / `STATE` must be between 0 and 86400

### Security

- The HTTP listener refuses any request with an `Origin` header and any request whose `Host` header names something other than an IP address or `localhost` (`403`), so a web page in a browser cannot drive the daemon (CSRF, DNS rebinding)
- `GET` requests can no longer change state
- HTTP request bodies are limited to 4096 bytes (`413`), a request has 5 seconds in total to arrive, and at most 16 connections are served at a time
- TCP connections have a 30 second idle timeout, a 4096-byte line limit and a limit of 16 concurrent connections
- A TCP line that has the form of an HTTP request line closes the connection, so a web page cannot use a browser to send commands to the line protocol
- A warning is logged when `listen_addr` is not a loopback address, because the control port has no authentication
- A manual override can no longer hide a locked, elevated, flash or other-user state
- The systemd unit now runs the daemon with conservative sandboxing (`NoNewPrivileges`, `ProtectSystem=full`, `ProtectHome=read-only`, `ProtectClock`, `RestrictNamespaces`, `RestrictAddressFamilies` and related directives). Helper programs the daemon starts inherit it (`journalctl`, `loginctl`, and `runuser` for the Omarchy lock check, including a binary set with `omarchy_shell=`): for them `/usr`, `/etc`, `/home`, `/root` and `/run/user` are read-only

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
