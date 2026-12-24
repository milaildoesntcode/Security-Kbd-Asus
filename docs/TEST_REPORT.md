# Security-Kbd-Asus — Full Test Report

**Subject:** Upstream post-v1.0.0 hardening commit `41bfd32` (PR #3, `[Unreleased]`)
**Baseline:** Installed v1.0.0, commit `241f0d7`
**Test date:** 2026-12-24
**Host:** `damavik` — Arch Linux / Omarchy, systemd 7.1.0, Python 3.14, GTK 3 / PyGObject 3.58.1, `asus-nb-wmi` RGB keyboard backlight (`/sys/class/leds/asus::kbd_backlight/kbd_rgb_mode`)
**Audience:** Engineering, Security Review, and Executive / Corporate Stakeholders
**Companion document:** [docs/STATUS.md](STATUS.md) (current repository status)

---

## 1. Executive Summary

**Overall result: FAILED (end-to-end acceptance).**

The upstream `41bfd32` codebase is a substantial, well-executed hardening pass. In isolated component testing it passed **every check** — 78/78 daemon unit and integration checks, 20/20 live HTTP API and security checks, static checks, GUI checks, and live systemd sandboxing verification. Real interactive `sudo -i` detection, the red held state, the fade start, and the new white `stopped` exit color all worked.

However, the **primary user-facing acceptance criterion was not met on this machine**: after the upgrade, real `sudo` commands produced **no keyboard color change**, and the daemon reported green (`normal`, `[40, 220, 40]`) while unable to see sudo events. Root-cause investigation traced this to severe journald saturation caused by an unrelated container (`ac-world`, ~5 million `AC>` log lines every 30 seconds), which discards sudo journal records and strands the daemon's `journalctl --after-cursor` follower.

From the user's perspective this is a **loss of the product's core function**, so the test is recorded as failed rather than "passed with an environment caveat." It is not a regression introduced by `41bfd32` — v1.0.0 has the same journald dependency with less resilient follower logic — but it does expose a genuine product weakness: **the indicator fails open (green = "all clear") when its event stream is lost**.

**Decision taken by the user:** roll back to the previously installed v1.0.0 (`241f0d7`). Rollback steps are in §8.

---

## 2. Test Scope and Methodology

| Item | Detail |
|---|---|
| Code under test | Latest upstream `master` @ `41bfd32`, extracted to `/tmp/opencode/latest-repo` (git archive of `origin/master`) |
| Installed baseline | v1.0.0 @ `241f0d7`, previously installed at `/usr/local/bin/security-kbd-asus`, `/usr/local/share/security-kbd-asus/security-kbd-asus-gui.py`, `/etc/systemd/system/security-kbd-asus.service` |
| Non-root testing | Direct import of the daemon module with sysfs and config paths redirected to temporary files (`/tmp/opencode/test_latest_daemon.py`); GUI module import + live display launch; live loopback HTTP listener |
| Root-dependent testing | Performed by the user in their own terminal using `sudo bash /tmp/opencode/latest-repo/scripts/install.sh` and `install-gui.sh`; verified afterwards by inspecting installed files, systemd, journald, `/status`, and the physical keyboard |
| Live network testing | `listen_enabled=1`, `listen_protocol=http`, `127.0.0.1:7777` enabled temporarily for the test (`/tmp/opencode/test_live_http.py`), with 20 API and security assertions |
| Authentication model | No password was provided to the agent; all privileged commands were executed by the user |

---

## 3. Results Summary

| # | Test group | Result | Detail |
|---|---|---|---|
| T1 | Static checks | **PASS** | `py_compile` on daemon + GUI; `bash -n` on all scripts; LF line endings |
| T2 | Install over v1.0.0 | **PASS** | 1444-line daemon, 1553-line GUI, 33-line unit installed; config preserved; service restarted |
| T3 | Daemon unit / integration suite | **PASS — 78/78** | Config tolerance, sysfs semantics, sudo parsing, priorities, strict JSON, commands, HTTP/TCP/UDP |
| T4 | Differential check vs. v1.0.0 | **PASS** | Confirmed four v1.0.0 defects are fixed; known weaknesses reproduced |
| T5 | GUI | **PASS** | Launches on `:0`/Wayland; config and POST-only HTTP helpers verified |
| T6 | Systemd sandboxing (live) | **PASS** | `NoNewPrivs=1`, `Seccomp=2` (26 filters), `ProtectSystem=full`, `ProtectHome=read-only` |
| T7 | HTTP control API + security (live) | **PASS — 20/20** | POST-only JSON, 405/415/403/413/400, strict JSON status |
| T8 | Real interactive `sudo -i` + `stopped` exit color | **PASS** | `elevated -> (220,40,40)` held; `fade -> (219,41,40)`; `stopped -> (255,255,255)`; `normal -> (40,220,40)` |
| T9 | **Real single-sudo `flash → fade → normal`** | **FAIL** | No sudo journal entry, no color change; core function lost |
| T10 | **Sustained sudo detection reliability** | **FAIL** | Follower cursor stranded; `journalctl follower exited; restarting it`; green while blind |

---

## 4. Detailed Test Results

### T1 — Static Checks (PASS)

| Check | Command | Result |
|---|---|---|
| Daemon + GUI Python syntax | `python3 -m py_compile daemons/security-kbd-asus.py gui/security-kbd-asus-gui.py` | `PY COMPILE OK` |
| Installer / uninstaller syntax | `bash -n scripts/*.sh` | `BASH SYNTAX OK` |
| Hardware capability | `ls /sys/class/leds/asus::kbd_backlight/` | `kbd_rgb_mode` present (`-w------- root root`), `brightness=3`, `kbd_rgb_mode_index` present |
| Dependencies | `python3 -c "import gi; gi.require_version('Gtk','3.0'); from gi.repository import Gtk"` | Already satisfied (`python-gobject` 3.58.1-1, `gtk3` 3.24.52-2); no new packages needed |
| Existing service (pre-upgrade) | `systemctl status security-kbd-asus.service` | Active for 4 days on v1.0.0 |

### T2 — Installation of Upstream `41bfd32` (PASS)

First attempt ran `cd /tmp/opencode/latest-repo; sudo bash scripts/install.sh` — **files were still v1.0.0** (675-line daemon, Dec 19 timestamps). Running with absolute paths succeeded:

```bash
sudo bash /tmp/opencode/latest-repo/scripts/install.sh
sudo bash /tmp/opencode/latest-repo/scripts/install-gui.sh
```

Output confirmed: `Kept existing config /etc/security-kbd-asus/kbd-color.conf unchanged (no backup copy is made).`, `Installed security-kbd-asus.`, `Installed GUI launcher: /usr/share/applications/security-kbd-asus.desktop`.

Post-install verification:

| File | Installed | Upstream `41bfd32` | Match |
|---|---|---|---|
| `/usr/local/bin/security-kbd-asus` | 1444 lines / 51,877 bytes | 1444 lines | Yes |
| `/usr/local/share/security-kbd-asus/security-kbd-asus-gui.py` | 1553 lines / 61,602 bytes | 1553 lines | Yes |
| `/etc/systemd/system/security-kbd-asus.service` | 33 lines / 910 bytes | 33 lines | Yes |
| `/etc/security-kbd-asus/kbd-color.conf` | 1038 bytes, Dec 24 07:46 | preserved (only test-only `listen_*` change from earlier sed) | Config preserved by installer |

The previous v1.0.0 daemon logged `restored normal color on exit` during `systemctl stop`, confirming a clean handover.

### T3 — Daemon Unit / Integration Suite (PASS — 78/78)

Harness: `/tmp/opencode/test_latest_daemon.py`. Sysfs and config files redirected to a temporary directory; no hardware writes.

| Category | Checks | Representative assertions |
|---|---|---|
| Config robustness | 6 | UTF-8 BOM + invalid bytes tolerated; `poll=notanumber` falls back to `1.0`; `fade_seconds=nan` rejected to `15.0`; `bios_save`/`wake_backlight` booleans; unknown keys dropped; `stopped` defaults to white `(255,255,255)` |
| Sysfs write semantics | 5 | `bios_save=1` → `1 0 40 220 40 0`; `bios_save=0` (default) → `0 0 40 220 40 0` (set-only, no BIOS save); `wake_backlight=1` raises brightness `0→1` but never lowers `3`; `wake_backlight=0` leaves brightness untouched; failed write returns `False` |
| Sudo journal parsing | 11 | `/usr/bin/su -`, `/bin/bash`, `zsh -l`, `fish`, `pwsh` → `("shell", pid)`; `sudo -i` PAM close (`sudo-i:session`) → `("close", pid)`; `/usr/bin/ls -la` → `("command", pid)`; non-interactive `TTY=?` ignored; crafted `PWD=/tmp/COMMAND=bash` fail-safe detected as shell |
| State priority | 6 | `locked`, `elevated`, `flash`, `other_user` all beat manual `override_rgb`; override beats fade/normal; idle fade works |
| Commands & strict JSON | 13 | `STATUS` strict JSON; `override_rgb` present; `override_remaining` numeric for timed override and `null` for no/indefinite override; `COLOR`, `STATE stopped`, `CLEAR`, `RELOAD` (clears override); `nan`/negative/`>86400` duration → `ERR bad duration`; empty line → `ERR empty`; bad color / unknown command rejected; no `Infinity` in status |
| Host / HTTP helpers | 8 | `127.0.0.1`, `[::1]`, `localhost` with optional port accepted; `evil.com`, `127.0.0.1.evil.com`, `localhostevil` refused; HTTP request line regex matches `GET / HTTP/1.1` |
| Live HTTP listener integration | 20 | `GET /status` 200 JSON; `GET /color` 405; `POST /color` JSON 200 / form 415; `POST /state`, `/clear`, `/reload` 200; `GET /state`, `/clear`, `/status` POST → 405; unknown route 404; `Origin` → 403; non-IP `Host` → 403; >4096-byte body → 413; bad/negative duration → 400 |
| Live TCP listener integration | 6 | `COLOR`, `STATUS`, `CLEAR` → OK; blank line → `ERR empty`; bad duration → `ERR bad duration`; browser `GET / HTTP/1.1` line → connection closed with no response |
| Live UDP listener integration | 2 | `STATE other_user 3` → OK; empty datagram → `ERR empty` |

Note: one initial assertion failure in `/status` was a harness ordering artifact (a prior `STATE stopped` override was still active, so the daemon correctly reported `"state": "override"`). Fixed by sending `CLEAR` before the HTTP checks; 78/78 then passed.

### T4 — Differential Confirmation Against Installed v1.0.0 (PASS)

Loading the installed v1.0.0 daemon (`/usr/local/bin/security-kbd-asus` before upgrade) with the same temporary harness confirmed the specific defects fixed upstream:

| Behavior | v1.0.0 (`241f0d7`) | `41bfd32` |
|---|---|---|
| `is_privileged_shell("/bin/bash")` | `False` (only `su` recognized) | `True` (13 shells + `/etc/shells`) |
| Sysfs write | `1 0 40 220 40 0` (BIOS save every fade step) | `0 0 40 220 40 0` by default |
| `STATUS` after `COLOR 1 2 3` | Invalid JSON (`Infinity` in `override_remaining`) | Strict JSON (`override_remaining: null`) |
| `RELOAD` after override | Override persists | Override cleared |

### T5 — GUI Checks (PASS)

- Launched `/tmp/opencode/latest-repo/gui/security-kbd-asus-gui.py` on the live display (`DISPLAY=:0`, `WAYLAND_DISPLAY=wayland-1`): stayed running until `timeout` (exit 124), no errors; single `DeprecationWarning: Gtk.ColorButton.set_use_alpha is deprecated`.
- Module-level checks: 23 `DEFAULTS` keys; `STATE_KEYS` includes `stopped`; `parse_conf` tolerates BOM/invalid bytes; `conf_float` safely falls back on `poll=oops`; `conf_bool` parses `bios_save=1`; `format_conf` emits all new keys (`stopped`, `bios_save`, `wake_backlight`, `omarchy_shell`).
- HTTP client helpers produce the new POST-only API: `COLOR 1 2 3 5` → `('POST','/color',{...})`, `STATE elevated 5` → `('POST','/state',{...})`, `CLEAR` → `('POST','/clear',None)`, `STATUS` → `('GET','/status',None)`; `http_host_is_accepted("127.0.0.1") == True`, `("evil.com") == False`.
- Interactive polkit Save / Save & Apply and dismiss-prompt flows were **not** exercised (require GUI interaction / root).

### T6 — Live Systemd Sandboxing (PASS)

`systemctl show` and `/proc/<MainPID>/status` on the running new service (`PID 2505379` at time of check):

| Directive / field | Observed |
|---|---|
| `NoNewPrivileges` | `yes` (`NoNewPrivs: 1`) |
| `Seccomp` | `2`, `Seccomp_filters: 26` |
| `ProtectSystem` | `full` |
| `ProtectHome` | `read-only` |
| `RestrictAddressFamilies` | `AF_INET AF_INET6 AF_NETLINK AF_UNIX` |
| `FragmentPath` | `/etc/systemd/system/security-kbd-asus.service` |

### T7 — Live HTTP Control API & Security (PASS — 20/20)

Harness `/tmp/opencode/test_live_http.py` against `http://127.0.0.1:7777` on the running daemon. Every assertion passed:

- Status: `GET /status` → 200 strict JSON with `override_rgb: null`, `override_remaining: null`, `state: normal`.
- Method enforcement: `GET /color` → 405, `GET /state` → 405, `GET /clear` → 405, `POST /status` → 405, unknown route → 404.
- State changes: `POST /color` JSON → 200 (status showed `override_active: true`, `override_rgb: [10,20,30]`, `state: override`); `POST /state` `elevated` → 200 (`override_rgb: [220,40,40]`); `POST /clear` → 200 (override dropped, state `normal`); `POST /reload` → 200.
- Security: form-encoded `POST /color` → 415; `Origin: http://evil.example` → 403; `Host: evil.example:7777` → 403; 5000-byte body → 413; `"seconds":"nan"` → 400; `"seconds":-1` → 400.
- Final state clean (`normal`, no override).

Control commands were logged in the service journal (e.g. `control 127.0.0.1:60180 -> OK color 10 20 30`, `ERR bad duration`), confirming audit logging works.

### T8 — Real `sudo -i`, Fade Start, and `stopped` Exit Color (PASS)

Before journald saturation peaked, real sudo events were observed end-to-end:

```text
07:52:13 sudo[2508134]: milail : TTY=pts/3 ; PWD=/root ; USER=root ; COMMAND=/usr/bin/bash
07:52:13 sudo[2508134]: pam_unix(sudo:session): session opened for user root(uid=0) by milail(uid=1000)
...
07:55:34  elevated -> (220, 40, 40)     # sudo -i root shell open
07:55:34  fade -> (219, 41, 40)          # exit closed shell; fade started
07:55:35  systemd[1]: Stopping ...       # user's systemctl stop in same block
07:55:36  stopped -> (255, 255, 255)     # white "daemon stopped" color
07:55:36  systemd[1]: Started ...        # systemctl start
07:55:36  normal -> (40, 220, 40)        # green
```

`/status` during the open root shell reported `"state": "elevated", "elevated": true, "rgb": [220, 40, 40]`; process tree showed `sudo -i` and `-bash` still alive with no `session closed` line, i.e. the daemon was right to hold red. The user's description of "pink" was the configured red `(220, 40, 40)` on the physical diffuser. The uninterrupted 15-second fade was cut short by `systemctl stop`/`start` arriving ~1 second after `exit`; the white flash observed was the new `stopped` exit color working, not a fault.

### T9 / T10 — FAILED: Single-Sudo `flash` and Sustained Sudo Detection

**Acceptance criterion:** `sudo true` → orange flash `(255, 150, 20)` → 15s fade → green.

**Observed:** no color change at all.

Evidence:

1. `sudo true; journalctl -b -t sudo --no-pager -o short | tail -5` → `[sudo] password for milail:` followed by `-- No entries --`.
2. A 90-second watcher (`/tmp/opencode/watch_sudo.sh`) polling `/status` every 0.15s and following `journalctl -f -t sudo -n 0` captured **zero** sudo journal lines and one unchanging status: `07:59:10.438885877 normal [40, 220, 40]`.
3. `journalctl -b -u systemd-journald` reported ~5,000,000 suppressed messages every 30 seconds from `user@1000.service` (`podman[3536] / ac-world[3581]: AC>`), ~166,000 lines/sec. `/etc/systemd/journald.conf.d/10-omarchy.conf` sets `SystemMaxUse=100M`; `system.journal` (8 MB) rotated/vacuumed approximately every 5 seconds; `journalctl --disk-usage` stayed pinned at 88.1 MB.
4. The daemon's follower logged `journalctl follower exited; restarting it` and held `--after-cursor=s=8c40eeb9...;i=d06199e;...` while sudo-tagged lines were at `i=d072340`. Even a synthetic `logger -t sudo` line that `journalctl -t sudo` could read was never delivered to the daemon.
5. `/status` continued reporting `"state": "normal"`, `"elevated": false` — green while blind.

**Verdict:** FAILED. Loss of core functionality as experienced by the user. Environmental trigger, but a genuine fail-open product exposure (F3 below).

---

## 5. Root Cause and Product Findings

| ID | Finding | Severity | Attribution |
|---|---|---|---|
| F1 | Core sudo color indication stops working when journald rotates faster than the follower can read; sudo journal entries are discarded before consumption. | **High** — loss of primary security signal | Environment (`ac-world` log flood), unhandled by product |
| F2 | `journalctl --after-cursor` follower exits on journal vacuum and restarts without re-resyncing to the live tail; stale cursor can permanently strand sudo detection. | **Medium–High** — daemon resilience gap | Product (present in both v1.0.0 and `41bfd32`) |
| F3 | No health/degraded-state signal: `/status` reports `"normal"` (green = "all clear") while the sudo event stream is lost. | **High** — fail-open / false all-clear | Product |
| F4 | Test-only `listen_enabled=1` / `listen_protocol=http` left active on `127.0.0.1:7777` (unauthenticated by design). | Low — loopback only; revert with rollback | Test setup |

**v1.0.0 comparison on F1/F2:** v1.0.0 (`git show HEAD:daemons/security-kbd-asus.py`, line 340) used `["/usr/bin/journalctl", "-f", "-n", "0", "-t", "sudo", ...]` with no replay and no cursor handling. `41bfd32` improves this with `resync_sudo_state()` and `--after-cursor`, but neither version handles journal vacuum out from under a long-running follower, nor fails safe on event-stream loss. So the failure is **not a regression introduced by the upgrade**, but it is a real operational failure of the installed system.

---

## 6. Deliverables and Artifacts

Repository documents are relative to this checkout; `/tmp/opencode/...` paths below are local paths on the test host (transient scratch artifacts, not part of the repository).

| Artifact | Path |
|---|---|
| Full test report (this document) | `docs/TEST_REPORT.md` |
| Current repository status | `docs/STATUS.md` |
| Upstream `41bfd32` tree used for tests | `/tmp/opencode/latest-repo` |
| Full upstream diff (`241f0d7..41bfd32`, 4308 lines) | `/tmp/opencode/security-kbd-upstream.diff` |
| Daemon unit/integration harness (78 checks) | `/tmp/opencode/test_latest_daemon.py` |
| Live HTTP harness (20 checks) | `/tmp/opencode/test_live_http.py` |
| Sudo/status watcher and logs | `/tmp/opencode/watch_sudo.sh`, `watch-sudo.log`, `watch-status.log` |
| Local git checkout (v1.0.0, clean, `origin/master` fetched) | `/home/milail/Work/Security-Kbd-Asus` |

---

## 7. Conclusion

`41bfd32` is a technically strong hardening release: 78/78 daemon checks, 20/20 live HTTP security checks, active systemd sandboxing, corrected sysfs write behavior, strict JSON status, hardened control port, and confirmed `sudo -i` / `stopped` behavior. It is **not** validated for deployment on this host because the end-to-end sudo indication test failed, leaving the indicator green while unable to detect sudo. The primary defect is environmental (`ac-world` flooding journald), but the product's fail-open behavior under event-stream loss is a legitimate security concern for any future release.

**User decision:** reject the new version, roll back the installed system to v1.0.0, and revert PR #3 on `master` (commit `d1d3cb2`).

---

## 8. Rollback to v1.0.0 (`241f0d7`) and Repository Revert (completed)

Rollback was performed with the v1.0.0 installers from the `v1.0.0` checkout (`scripts/install.sh`, `scripts/install-gui.sh`), restoring `listen_enabled=0` / `listen_protocol=udp` and explicitly restarting the service (v1.0.0's `install.sh` uses `enable --now` and does not restart an already-running service):

```bash
sudo bash scripts/install.sh
sudo bash scripts/install-gui.sh
sudo sed -i -e 's/^listen_enabled=.*/listen_enabled=0/' -e 's/^listen_protocol=.*/listen_protocol=udp/' /etc/security-kbd-asus/kbd-color.conf
sudo systemctl restart security-kbd-asus.service
```

Verification expected after rollback: daemon **675 lines**, GUI **963 lines**, service unit **15 lines**, `Documentation=https://github.com/OWNER/Security-Kbd-Asus`, `listen_enabled=0`, `listen_protocol=udp`, service active.

**Repository state:** `master` now contains a clean `git revert -m 1 41bfd32` commit (`d1d3cb2`), so the code on GitHub matches tag `v1.0.0` while preserving PR #3 in history. See [docs/STATUS.md](STATUS.md).

**Behavior restored with v1.0.0 (accepted knowingly):** `cmd=1` BIOS-saving writes on every color fade, green `normal` on daemon exit, no `stopped`/`bios_save`/`wake_backlight`/`omarchy_shell` options, only `sudo su` recognized as an interactive root shell, `Infinity` possible in `STATUS` JSON, no HTTP POST/Origin/Host hardening, no systemd sandboxing, `RELOAD` does not clear manual overrides, and installer does not restart an already-running service on upgrade. The journald flood from `ac-world` remains and affects v1.0.0's sudo detection at least as severely as `41bfd32`.
