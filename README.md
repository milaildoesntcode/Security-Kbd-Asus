# Security-Kbd-Asus

![100% Vibe Coded](https://img.shields.io/badge/100%25-Vibe%20Coded-7c3aed.svg)
![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)

> **Current status (2026-12-24):** The active/deployed version is **v1.0.0** (`241f0d7`, tag `v1.0.0`). PR #3 (`41bfd32`) was installed, tested, and rejected after an end-to-end failure in sudo event detection; it has been reverted on `master` in commit `d1d3cb2`. See [docs/STATUS.md](docs/STATUS.md) and the full [test report](docs/TEST_REPORT.md).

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
  - `elevated` — a root shell started with sudo is open (`sudo su`, `sudo -i`, `sudo bash`, ...)
  - `flash` — single sudo command just ran
  - `locked` — desktop/session locked
  - `other_user` — another non-root user has an active login session
  - `degraded` — sudo events may be getting lost, so green cannot be trusted
- Smooth fade back from elevated/flash states to normal
- Configurable colors and timings
- Optional network control listener:
  - UDP
  - TCP
  - HTTP
- Voyager-inspired dark telemetry GUI for editing config, applying changes, previewing states, and checking service status

## Requirements

- Linux with systemd
- ASUS built-in keyboard backlight exposed at:

  ```text
  /sys/class/leds/asus::kbd_backlight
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

- installs the daemon to `/usr/local/bin/security-kbd-asus`
- installs a default config to `/etc/security-kbd-asus/kbd-color.conf` if one does not exist
- backs up any existing config before installing/updating
- installs and enables `security-kbd-asus.service`

The GUI installer installs the launcher to your applications menu.

## GUI

Run from your applications menu, or directly:

```bash
python3 gui/security-kbd-asus-gui.py
```

The GUI uses tabs so configuration stays separate from testing:

- **Configuration** — every config option:
  - all six state colors
  - every timing/behavior option
  - desktop identity used for lock detection
  - network listener settings
- **Diagnostics** — preview states, send temporary color overrides, check service status
- **Reference** — state priority and how changes are applied

Use **Save & Apply** to write `/etc/security-kbd-asus/kbd-color.conf` and restart the service.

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

The current daemon writes static RGB values. Use `mode 1`, `speed 0`, e.g.:

```ini
normal=1 0 40 220 40 0
```

### Priority

Highest priority wins:

1. manual override/test
2. locked
3. elevated sudo shell
4. sudo flash
5. other user logged in
6. degraded
7. normal

### When the keyboard is purple (`degraded`)

Sudo activity is read from the systemd journal. If the daemon cannot rely on it, it
shows `degraded` instead of green. `journalctl -u security-kbd-asus.service` says which
of the two causes it is:

- **Dropping messages:** something in a login session logs so much that journald discards
  messages from that session, which can include sudo's. Quiet the noisy program, e.g. a
  container started with `podman run --log-driver=none`. The warning ends about 90 seconds
  after journald last reported dropped messages.
- **Test message not read back:** every 30 seconds the daemon logs one short message
  (`security-kbd-asus-probe`) and expects to read it back within 10 seconds. If that
  fails it restarts its journal reader and tries again.

## Network control

Disabled by default.

Enable in the GUI or set:

```ini
listen_enabled=1
listen_protocol=udp
listen_port=7777
listen_addr=127.0.0.1
```

Recommended: keep `listen_addr=127.0.0.1`.

### UDP / TCP

Send newline-terminated commands:

```text
COLOR 255 0 128 5
STATE other_user 10
STATUS
RELOAD
```

### HTTP

```bash
curl 'http://127.0.0.1:7777/status'
curl 'http://127.0.0.1:7777/color?r=40&g=120&b=255&seconds=5'
curl -X POST 'http://127.0.0.1:7777/reload'
```

## Service commands

```bash
systemctl status security-kbd-asus.service
sudo systemctl restart security-kbd-asus.service
journalctl -u security-kbd-asus.service -f
```

## Uninstall

```bash
sudo bash scripts/uninstall.sh
```

The config is preserved.

## Scope and limitations

- This release does **not** provide Windows or macOS support.
- It only controls ASUS keyboards exposing the sysfs interface above.
- Lock detection is Linux/systemd based, with optional Omarchy shell status support.
- “Other user” detection uses `loginctl` sessions and ignores the configured primary user and root.
- The network listener is intentionally small and local-first; do not expose it publicly.

See [`docs/ROADMAP.md`](docs/ROADMAP.md) for planned portable-backend work.

## License

**GPL-3.0-or-later.** See [LICENSE](LICENSE) for the full GNU General Public License v3 text.

This project is free software: you can redistribute it and/or modify it under the terms
of the GNU General Public License as published by the Free Software Foundation, either
version 3 of the License, or (at your option) any later version.
