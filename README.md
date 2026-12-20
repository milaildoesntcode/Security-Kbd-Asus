# Security-Kbd-Asus

![100% Vibe Coded](https://img.shields.io/badge/100%25-Vibe%20Coded-7c3aed.svg)
![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)

A Linux utility that changes the built-in ASUS keyboard backlight color in response to
security/session events, with an optional local network control API and a GTK GUI.

> **100% Vibe Coded.** Security-Kbd-Asus was designed, written, tested, documented,
> and packaged by Vibe Coded. No individual human is credited with doing the work.
> See [docs/ATTRIBUTION.md](docs/ATTRIBUTION.md).

This repository is a stable **Linux v1** release. It is intentionally scoped to the
hardware and session model it actually supports: ASUS laptop keyboard backlight via
sysfs, systemd journald/logind, and Omarchy/GTK desktop sessions.

## Features

- Security-state colors:
  - `normal` — idle/default state
  - `elevated` — a root shell started through `sudo` is open (`sudo su`, `sudo -i`,
    `sudo -s`, `sudo bash`, `sudo zsh`, ...)
  - `flash` — single sudo command just ran
  - `locked` — desktop/session locked
  - `other_user` — another non-root user has an active login session
- `stopped` color (white by default) written when the daemon exits, so a stopped
  daemon is not mistaken for the green `normal` state
- Smooth fade back from elevated/flash states to normal
- Configurable colors and timings
- Optional network control listener:
  - UDP
  - TCP
  - HTTP
- Voyager-inspired dark telemetry GUI for editing config, applying changes, previewing states, and checking service status

## Requirements

- Linux with systemd (journald and logind)
- Python 3.9 or newer (the daemon uses only the standard library)
- An ASUS laptop whose keyboard RGB is driven by the `asus-wmi` kernel driver, which
  exposes this attribute:

  ```text
  /sys/class/leds/asus::kbd_backlight/kbd_rgb_mode
  ```

  This is mainly the TUF Gaming series. The `asus::kbd_backlight` directory on its own
  is not enough: many ASUS models have it for brightness only, without `kbd_rgb_mode`.
  Check with:

  ```bash
  ls /sys/class/leds/asus::kbd_backlight/kbd_rgb_mode
  ```

- Root access via `sudo` for installation/config writes/service restarts
- For the GUI:
  - GTK 3
  - Python 3 with PyGObject (`gi`)
  - `pkexec` or `sudo`

## Install

```bash
git clone https://github.com/milaildoesntcode/Security-Kbd-Asus.git
cd Security-Kbd-Asus
sudo bash scripts/install.sh
sudo bash scripts/install-gui.sh
```

The installer:

- stops with a message, before changing anything, if `systemctl` or `python3`
  (3.9 or newer) is missing
- installs the daemon to `/usr/local/bin/security-kbd-asus`
- installs a default config to `/etc/security-kbd-asus/kbd-color.conf` if one does not
  exist, and fills in `primary_user` / `primary_uid` (from the user who ran `sudo`,
  otherwise the first logind user session, otherwise UID 1000; if none is found it
  keeps the placeholder `desktopuser` and prints a warning)
- leaves an existing config untouched and says so; it does not make a backup copy
- installs `security-kbd-asus.service`, enables it, and restarts it, so running the
  installer again after an update starts the new daemon
- prints a warning if `kbd_rgb_mode` is missing on this machine (the install itself
  still completes)

The GUI installer copies the GUI to `/usr/local/share/security-kbd-asus/` and installs
the launcher to your applications menu.

## GUI

Run from your applications menu, or directly:

```bash
python3 gui/security-kbd-asus-gui.py
```

The GUI uses tabs so configuration stays separate from testing:

- **Configuration** — every config option:
  - all state colors
  - every timing/behavior option
  - desktop identity used for lock detection
  - network listener settings
- **Diagnostics** — preview states, send temporary color overrides, check service status
- **Reference** — state priority and how changes are applied

Use **Save & Apply** to write `/etc/security-kbd-asus/kbd-color.conf` and restart the service.

Saving needs root. The GUI asks for authorization once per **Save** or **Save & Apply**;
if you dismiss the prompt, the action is cancelled.

## Configuration

Config lives at:

```text
/etc/security-kbd-asus/kbd-color.conf
```

See [`config/kbd-color.conf.example`](config/kbd-color.conf.example) for all options.

Color format:

```text
cmd mode red green blue speed
```

Only `red`, `green` and `blue` (0–255 each) are used. The six-field form is kept so
existing configs keep loading; the `cmd`, `mode` and `speed` fields are accepted and
ignored. Example:

```ini
normal=1 0 40 220 40 0
```

The six fields mirror the kernel's `kbd_rgb_mode` attribute, where `cmd` is `0` (set
only) or `1` (set and save to BIOS), `mode` `0` is static, and `speed` is `0`/`1`/`2`
(slow/normal/fast). The daemon always writes a static color, and writes it with `cmd`
`0` unless `bios_save=1`.

Further options:

| Key | Default | Meaning |
| --- | --- | --- |
| `stopped` | `1 0 255 255 255 0` | Color written when the daemon exits. White by default, deliberately not the green `normal` color. |
| `bios_save` | `0` | `0` = set the color only. `1` = also save it to the BIOS on every write, for hardware where set-only writes do not take effect. |
| `wake_backlight` | `0` | `0` = never touch the backlight brightness. `1` = when writing a non-black color while brightness is 0, raise brightness to 1. |
| `omarchy_shell` | empty | Path to the `omarchy-shell` binary used for lock checks. Empty = auto-detect. |

### Priority

Highest priority wins:

1. locked
2. elevated (root shell through sudo)
3. sudo flash
4. other user logged in
5. manual override (`COLOR` / `STATE` command)
6. fade back to normal
7. normal

A manual override can never hide a security state. It is only displayed while the
real state would be fade or normal, and its timer keeps running while it is hidden.

### How states are detected

- **elevated / flash** come from the `sudo` entries in the systemd journal. A root
  shell started through sudo holds `elevated` until that shell's sudo session ends.
  The daemon replays the journal when it starts, so a root shell that was already open
  is still shown after a daemon restart, and entries whose sudo process is gone are
  dropped. A single sudo command shows `flash` for `flash_seconds`, then fades back
  to normal over `fade_seconds`.
- **locked** comes from logind (the session's lock hint) and, where available, the
  Omarchy shell lock status.
- **other_user** comes from logind user sessions that belong to neither the configured
  primary user nor root.

Session properties are read from logind by name, so detection does not depend on the
column layout that a particular systemd version prints for `loginctl list-sessions`.

## Network control

Disabled by default.

Enable in the GUI or set:

```ini
listen_enabled=1
listen_protocol=udp
listen_port=7777
listen_addr=127.0.0.1
```

The listener is started when the daemon starts, so a change to these four settings
takes effect after a service restart (the GUI's **Save & Apply** restarts the service).
The `RELOAD` command does not re-bind the listener: after it, `STATUS` reports the new
`listen_*` values from the file while the daemon still listens where it did before.

The control port has **no authentication**: anything that can reach it can send
commands and read the status. Keep `listen_addr=127.0.0.1`. If you set a non-loopback
address, the daemon logs a warning that the port is reachable from the network.

Full reference: [`docs/PROTOCOL.md`](docs/PROTOCOL.md).

### UDP / TCP

Send one command per UDP datagram, or newline-terminated commands over TCP. Each
datagram or line gets a one-line reply; an empty one gets `ERR empty`.

```text
COLOR 255 0 128 5
STATE other_user 10
CLEAR
RELOAD
STATUS
```

- `COLOR R G B [seconds]` — show an RGB color as a manual override
- `STATE <name> [seconds]` — show the configured color of a state (`normal`,
  `elevated`, `flash`, `locked`, `other_user`, `stopped`) as a manual override
- `CLEAR` — drop the manual override
- `RELOAD` — re-read the config and drop the manual override. Colors, timings and the
  other settings apply at once; the `listen_*` settings need a service restart
- `STATUS` — reply with `OK ` followed by compact JSON

`seconds` is optional, from 0 to 86400. `0` or omitted keeps the override until
`CLEAR`, `RELOAD`, or a service restart.

### HTTP

```bash
curl http://127.0.0.1:7777/status
curl -X POST -H 'Content-Type: application/json' -d '{"r":40,"g":120,"b":255,"seconds":5}' http://127.0.0.1:7777/color
curl -X POST -H 'Content-Type: application/json' -d '{"name":"other_user","seconds":10}' http://127.0.0.1:7777/state
curl -X POST http://127.0.0.1:7777/clear
curl -X POST http://127.0.0.1:7777/reload
```

- `GET` requests never change anything. `/color`, `/state`, `/clear` and `/reload`
  are `POST` only; a `GET` on them returns `405`. `HEAD` is not supported (`501`).
- `POST` replies are a JSON object such as `{"result": "OK cleared"}`; errors use the
  same form with an `ERR ...` text. Parse it as JSON rather than comparing the bytes.
- `/color` and `/state` need a JSON body sent with `Content-Type: application/json`.
  Query-string parameters and form-encoded bodies are not accepted.
- To keep web pages in a browser from driving the daemon, a request with an `Origin`
  header, or with a `Host` header that is neither an IP address nor `localhost`, is
  refused with `403`. Use the IP address in the URL, not a host name.

## Service commands

```bash
systemctl status security-kbd-asus.service
sudo systemctl restart security-kbd-asus.service
journalctl -u security-kbd-asus.service -f
```

When the service stops, the keyboard is set to the `stopped` color.

The unit runs the daemon with systemd sandboxing (`NoNewPrivileges`,
`ProtectSystem=full`, `ProtectHome=read-only`, restricted namespaces and address
families, among others). The helper programs the daemon starts inherit it, including
the Omarchy lock check and a binary set with `omarchy_shell=`: for them `/usr`, `/etc`,
`/home`, `/root` and `/run/user` are read-only.

## Uninstall

```bash
sudo bash scripts/uninstall.sh
```

The uninstaller stops and disables the service, then removes the service unit, the
daemon, the GUI file (and its directory `/usr/local/share/security-kbd-asus/` if that
leaves it empty) and the application launcher.

The config directory `/etc/security-kbd-asus/` is preserved.

## Scope and limitations

- This release does **not** provide Windows or macOS support.
- It only controls ASUS keyboards exposing the `kbd_rgb_mode` sysfs attribute above.
- It is an indicator, not a security control: it shows state and does not block anything.
- Only `sudo` is watched. Elevation through a direct `su`, `pkexec`, `doas`, `run0`,
  or a root login is not detected.
- Lock detection is Linux/systemd based, with optional Omarchy shell status support.
- “Other user” detection uses logind sessions and ignores the configured primary user and root.
- The network listener has no authentication. Keep it on `127.0.0.1` and do not expose
  it publicly; other local users and programs on the machine can still reach it there.
- Manual overrides are cosmetic and cannot hide a security state (see Priority).

See [`docs/ROADMAP.md`](docs/ROADMAP.md) for planned portable-backend work.

## License

**GPL-3.0-or-later.** See [LICENSE](LICENSE) for the full GNU General Public License v3 text.

This project is free software: you can redistribute it and/or modify it under the terms
of the GNU General Public License as published by the Free Software Foundation, either
version 3 of the License, or (at your option) any later version.
