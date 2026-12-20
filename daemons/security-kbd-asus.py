#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Security-Kbd-Asus — 100% Vibe Coded project.
"""Internal (built-in) keyboard RGB security indicator.

Only the built-in ASUS keyboard backlight is ever written (static colour via
/sys/class/leds/asus::kbd_backlight/kbd_rgb_mode).

Colour priority, highest first:
  1 locked     - the desktop session is locked (off by default)
  2 elevated   - a root shell started through sudo is still open (red):
                 `sudo su`, `sudo su -`, `sudo -i`, `sudo -s`, `sudo bash`, ...
  3 flash      - a single sudo command just ran (orange, briefly)
  4 other_user - another user is logged in (blue by default)
  5 override   - manual colour set with a COLOR/STATE command
  6 fade       - smooth transition from red/orange back to green
  7 normal     - nothing going on (green)
A manual override can never hide a real security state; it is only shown when
the real state would be fade/normal. Its timer keeps running while hidden.
On exit the `stopped` colour is written (white by default), so a stopped
daemon never looks like "all clear".

Sudo events come from journald and are matched for any user with a terminal.
The session-close event of a sudo shell ends its red state; a sudo process
that vanished without one is noticed within about a second. At start (and
whenever the journal follower restarts) this boot's sudo log is replayed, so
an open root shell is still shown after a daemon restart.

Config: /etc/security-kbd-asus/kbd-color.conf (key=value, # comments).
  normal elevated flash locked other_user stopped
      colours as `cmd mode R G B speed`; only R G B are used
  poll fade_seconds flash_seconds step_seconds
  lock_poll_seconds other_user_poll_seconds
  primary_user primary_uid wayland_display display
  bios_save=0       1 = write with cmd 1 (save to BIOS on every write)
  wake_backlight=0  1 = raise a zero brightness to 1 for non-black colours
  omarchy_shell=    explicit path to omarchy-shell; empty = auto-detect

Optional network control (for GUI / integrations), unauthenticated, so keep
it on a loopback address:
  listen_enabled=1
  listen_protocol=udp|tcp|http
  listen_port=7777
  listen_addr=127.0.0.1

Commands (UDP datagram or TCP line; the reply is one line):
  COLOR R G B [seconds]   -> OK color R G B | ERR bad color | ERR bad duration
  STATE <name> [seconds]  -> OK state <name> | ERR unknown state | ERR bad duration
        name: normal|elevated|flash|locked|other_user|stopped
  CLEAR                   -> OK cleared   (drops the manual override)
  RELOAD                  -> OK reloaded  (re-reads config, drops the override)
  STATUS                  -> OK <compact JSON>
  seconds: 0..86400; 0 or omitted = until CLEAR/RELOAD/restart.
  TCP: every line gets one reply line (an empty one: ERR empty); a line that
  is an HTTP request line closes the connection, so a web page cannot use a
  browser to send commands to the line protocol.

HTTP (JSON replies; only POST changes state):
  GET  /status
  POST /color   {"r":R,"g":G,"b":B,"seconds":S}   Content-Type: application/json
  POST /state   {"name":"...","seconds":S}        Content-Type: application/json
  POST /clear
  POST /reload
  Requests (any method) with an Origin header, or with a Host header that is
  neither an IP literal nor `localhost`, are refused (403) to keep web pages
  out. A request has 5 seconds in total to arrive.

TCP and HTTP serve at most 16 connections at a time; more are closed at once.
"""
import io
import ipaddress
import json
import math
import os
import posixpath
import re
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import pwd
except ImportError:  # only on non-Linux hosts (unit tests)
    pwd = None

SYSFS = "/sys/class/leds/asus::kbd_backlight"
MODE_FILE = SYSFS + "/kbd_rgb_mode"
BRIGHTNESS_FILE = SYSFS + "/brightness"
CONF = "/etc/security-kbd-asus/kbd-color.conf"
SHELLS_FILE = "/etc/shells"
JOURNALCTL = "/usr/bin/journalctl"
RUNUSER = "/usr/bin/runuser"

# The desktop lock check still follows the logged-in user's Wayland session.
# These can be overridden in the config file for non-default setups.
UID = 1000
USERNAME = "desktopuser"
WAYLAND = "wayland-1"
DISPLAY = ":0"

STATE_NAMES = ("normal", "elevated", "flash", "locked", "other_user", "stopped")

DEFAULTS = {
    "normal": "1 0 40 220 40 0",      # green
    "elevated": "1 0 220 40 40 0",    # red
    "flash": "1 0 255 150 20 0",      # orange
    "locked": "1 0 0 0 0 0",          # black/off
    "other_user": "1 0 40 120 255 0", # blue when another user is logged in
    "stopped": "1 0 255 255 255 0",   # white when the daemon is not running
    "poll": "1.0",
    "fade_seconds": "15.0",
    "flash_seconds": "1.0",
    "step_seconds": "0.2",
    "lock_poll_seconds": "1.0",
    "other_user_poll_seconds": "2.0",
    "primary_user": USERNAME,
    "primary_uid": str(UID),
    "wayland_display": WAYLAND,
    "display": DISPLAY,
    "bios_save": "0",
    "wake_backlight": "0",
    "omarchy_shell": "",
    "listen_enabled": "0",
    "listen_protocol": "udp",
    "listen_port": "7777",
    "listen_addr": "127.0.0.1",
}

# A sudo COMMAND whose first word is one of these (or `su`) is a root shell.
BUILTIN_SHELLS = frozenset((
    "bash", "sh", "zsh", "fish", "dash", "ksh", "mksh", "tcsh", "csh",
    "nu", "xonsh", "elvish", "pwsh",
))
OMARCHY_CANDIDATE = "/usr/bin/omarchy-shell"

MAX_LINE = 4096            # longest UDP datagram / TCP line
MAX_BODY = 4096            # largest HTTP request body
MAX_SECONDS = 86400.0      # longest timed override
TCP_IDLE_SECONDS = 30.0
TCP_MAX_CONNECTIONS = 16   # concurrent connections, line protocol and HTTP alike
HTTP_TIMEOUT_SECONDS = 5.0 # for one whole HTTP request, not per read
PRUNE_SECONDS = 1.0        # how often vanished sudo pids are dropped
MAX_WAIT_SECONDS = 1.0     # the main loop never sleeps longer than this

LINE_RE = re.compile(r"\bsudo\[(\d+)\]:\s*(.*)$")
# user : TTY=tty ; PWD=dir ; USER=user ; [ENV=... ;] COMMAND=command line
CMD_RE = re.compile(r"^\s*\S+\s*:\s*TTY=(\S+)\s*;(.*\bCOMMAND=.*)$")
COMMAND_FIELD_RE = re.compile(r"\bCOMMAND=")
# `sudo -i` uses the PAM service "sudo-i" on some distributions.
CLOSE_RE = re.compile(r"^pam_unix\(sudo(?:-i)?:session\): session closed for user ")
CURSOR_PREFIX = "-- cursor: "
# What a browser sends first when a web page points it at the TCP port.
HTTP_REQUEST_RE = re.compile(rb"^\s*\S+\s+\S+\s+HTTP/\d")
SESSION_PROPERTIES = ("Id", "Name", "User", "Class", "State", "LockedHint")

# CONFIG and COLORS are never mutated: load_config() builds new dicts and
# rebinds the names, so a reader always sees one complete, typed set.
CONFIG = {}
COLORS = {}
SHELL_NAMES = BUILTIN_SHELLS

state_lock = threading.Lock()   # guards everything below up to cached_*
shell_pids = set()              # sudo pids that hold an open root shell
flash_until = 0.0
fade_from = None
fade_start = 0.0
override_rgb = None             # manual override colour, or None
override_until = None           # monotonic deadline, None = indefinite
cached_locked = False
cached_other_user = False
cached_other_users = []

stopping = False                    # set by the signal handler
stop_event = threading.Event()      # set by main() for the background threads
wake_event = threading.Event()      # "state changed, redraw now"
journal_synced = threading.Event()  # first journal replay has finished
journal_proc = None
write_failing = False
_log_last = {}


def log(message, error=False):
    print("security-kbd-asus: %s" % message,
          file=sys.stderr if error else sys.stdout, flush=True)


def log_limited(key, message, interval=60.0):
    """Log an error, but at most once per `interval` seconds for each key."""
    now = time.monotonic()
    last = _log_last.get(key)
    if last is not None and now - last < interval:
        return
    _log_last[key] = now
    log(message, error=True)


def clamp_byte(v):
    return max(0, min(255, int(v)))


def parse_rgb_triplet(text):
    parts = [p for p in re.split(r"[\s,;]+", text.strip()) if p]
    if len(parts) != 3:
        raise ValueError("expected R G B")
    return tuple(clamp_byte(p) for p in parts)


# --------------------------------------------------------------- config ---

def parse_color(text, default):
    """Parse `cmd mode R G B speed`; cmd, mode and speed are ignored."""
    parts = text.split()
    if len(parts) != 6:
        return default
    try:
        return tuple(clamp_byte(x) for x in parts[2:5])
    except ValueError:
        return default


def read_config_file(path):
    """Return the raw key -> value strings of a config file ({} if unreadable)."""
    values = {}
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                values[key.strip()] = val.strip()
    except OSError:
        pass
    return values


def build_config(raw):
    """Turn raw strings into fully typed (config, colors) dicts.

    Unknown keys are dropped and bad values fall back to the default, so
    readers never meet a raw string where a number is expected.
    """
    values = dict(DEFAULTS)
    values.update((k, v) for k, v in raw.items() if k in DEFAULTS)

    def ffloat(key, lo, hi):
        default = float(DEFAULTS[key])
        try:
            value = float(values[key])
        except ValueError:
            return default
        if math.isnan(value):
            return default
        return max(lo, min(hi, value))

    def fint(key, lo, hi):
        try:
            return max(lo, min(hi, int(float(values[key]))))
        except (ValueError, OverflowError):
            return int(DEFAULTS[key])

    def fbool(key):
        return values[key].lower() in ("1", "true", "yes", "on")

    def fstr(key):
        return values[key] or DEFAULTS[key]

    colors = {}
    for name in STATE_NAMES:
        fallback = tuple(int(x) for x in DEFAULTS[name].split()[2:5])
        colors[name] = parse_color(values[name], fallback)

    config = {
        "poll": ffloat("poll", 0.2, 60.0),
        "fade_seconds": ffloat("fade_seconds", 0.0, 300.0),
        "flash_seconds": ffloat("flash_seconds", 0.0, 60.0),
        "step_seconds": ffloat("step_seconds", 0.02, 5.0),
        "lock_poll_seconds": ffloat("lock_poll_seconds", 0.2, 60.0),
        "other_user_poll_seconds": ffloat("other_user_poll_seconds", 0.5, 120.0),
        "primary_user": fstr("primary_user"),
        "primary_uid": fint("primary_uid", 0, 65534),
        "wayland_display": fstr("wayland_display"),
        "display": fstr("display"),
        "bios_save": fbool("bios_save"),
        "wake_backlight": fbool("wake_backlight"),
        "omarchy_shell": values["omarchy_shell"],
        "omarchy_bin": None,     # filled in by load_config()
        "omarchy_path": None,
        "listen_enabled": fbool("listen_enabled"),
        "listen_protocol": values["listen_protocol"].lower() or DEFAULTS["listen_protocol"],
        "listen_port": fint("listen_port", 1, 65535),
        "listen_addr": fstr("listen_addr"),
    }
    config["runtime_dir"] = "/run/user/%d" % config["primary_uid"]
    return config, colors


def resolve_omarchy(explicit, primary_user):
    """Find omarchy-shell. Returns (binary, OMARCHY_PATH) or (None, None)."""
    if explicit:
        candidates = [explicit]
    else:
        candidates = [OMARCHY_CANDIDATE]
        try:
            home = pwd.getpwnam(primary_user).pw_dir
        except (AttributeError, KeyError, OSError, ValueError):
            home = ""
        if home:
            candidates.append(posixpath.join(home, ".local/share/omarchy/bin/omarchy-shell"))
    for binary in candidates:
        if os.path.exists(binary):
            if binary == OMARCHY_CANDIDATE:
                return binary, "/usr/share/omarchy"
            return binary, posixpath.dirname(posixpath.dirname(binary))
    return None, None


def load_shell_names():
    """Built-in shell names plus the basenames listed in /etc/shells."""
    names = set(BUILTIN_SHELLS)
    try:
        with open(SHELLS_FILE, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if line:
                    names.add(posixpath.basename(line))
    except OSError:
        pass
    names.discard("")
    return frozenset(names)


def load_config():
    """(Re)read the config file and swap the new settings in at once."""
    global CONFIG, COLORS, SHELL_NAMES
    config, colors = build_config(read_config_file(CONF))
    config["omarchy_bin"], config["omarchy_path"] = resolve_omarchy(
        config["omarchy_shell"], config["primary_user"])
    shells = load_shell_names()
    with state_lock:
        CONFIG, COLORS, SHELL_NAMES = config, colors, shells
    return config["poll"]


CONFIG, COLORS = build_config({})


# ---------------------------------------------------------------- sysfs ---

def wake_backlight():
    """Raise a zero brightness to the lowest visible level (never lower it)."""
    try:
        with open(BRIGHTNESS_FILE, encoding="ascii") as f:
            if int(f.read().strip()) != 0:
                return
        with open(BRIGHTNESS_FILE, "w", encoding="ascii") as f:
            f.write("1\n")
    except (OSError, ValueError):
        pass


def write_rgb(rgb):
    """Write a static colour. Returns True on success.

    A failure is logged once, not on every retry, and so is the recovery.
    """
    global write_failing
    config = CONFIG
    rgb = tuple(rgb)
    value = "%d 0 %d %d %d 0\n" % ((1 if config["bios_save"] else 0,) + rgb)
    try:
        with open(MODE_FILE, "w", encoding="ascii") as f:
            f.write(value)
    except OSError as exc:
        if not write_failing:
            write_failing = True
            log("cannot write %s: %s (will keep retrying)" % (MODE_FILE, exc), error=True)
        return False
    if write_failing:
        write_failing = False
        log("writing %s works again" % MODE_FILE)
    if config["wake_backlight"] and rgb != (0, 0, 0):
        wake_backlight()
    return True


# ------------------------------------------------------------- sessions ---

def run_command(args, timeout=5, env=None):
    """Run a helper program; returns the CompletedProcess or None on failure."""
    try:
        return subprocess.run(
            args, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, check=False, env=env,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def list_session_ids():
    """Session ids known to logind, or None when loginctl cannot be used."""
    res = run_command(["loginctl", "list-sessions", "--no-legend"])
    if res is None or res.returncode != 0:
        return None
    return [line.split()[0] for line in res.stdout.splitlines() if line.strip()]


def parse_session_blocks(text):
    """Parse `loginctl show-session` output: Key=Value blocks, blank-line separated."""
    sessions, current = [], {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            if current:
                sessions.append(current)
                current = {}
            continue
        key, sep, value = line.partition("=")
        if sep:
            current[key] = value
    if current:
        sessions.append(current)
    return sessions


def show_sessions(ids):
    """Read the properties of the given sessions by name (one dict each)."""
    if not ids:
        return []
    props = []
    for name in SESSION_PROPERTIES:
        props += ["-p", name]
    res = run_command(["loginctl", "show-session"] + list(ids) + props)
    if res is not None and res.returncode == 0:
        sessions = parse_session_blocks(res.stdout)
        if len(sessions) == len(ids):
            return sessions
    # A session may have ended between the two calls: ask one at a time.
    sessions = []
    for sid in ids:
        res = run_command(["loginctl", "show-session", sid] + props)
        if res is not None and res.returncode == 0:
            sessions.extend(parse_session_blocks(res.stdout)[:1])
    return sessions


def evaluate_sessions(sessions, primary_user, primary_uid):
    """Return (locked, sorted names of other logged-in users)."""
    locked = False
    names = set()
    for session in sessions:
        if session.get("Class") != "user":
            continue  # greeter, manager, background ...
        if session.get("LockedHint") == "yes":
            locked = True
        state = session.get("State", "")
        if state and state not in ("active", "online", "opening"):
            continue
        name = session.get("Name", "")
        uid = session.get("User", "")
        if name in (primary_user, "root") or uid in (str(primary_uid), "0"):
            continue
        names.add(name or "uid %s" % uid)
    return locked, sorted(names)


def poll_logind():
    """One list + one show. Returns (locked, other users) or None on failure."""
    ids = list_session_ids()
    if ids is None:
        return None
    config = CONFIG
    return evaluate_sessions(show_sessions(ids), config["primary_user"], config["primary_uid"])


def shell_locked():
    """Omarchy uses the Wayland session-lock protocol, not loginctl."""
    config = CONFIG
    binary = config["omarchy_bin"]
    if not binary:
        return False  # not an Omarchy system: nothing to ask
    session_env = {
        "XDG_RUNTIME_DIR": config["runtime_dir"],
        "WAYLAND_DISPLAY": config["wayland_display"],
        "DISPLAY": config["display"],
    }
    env = dict(os.environ)
    env.update(session_env)
    res = run_command(
        [RUNUSER, "-u", config["primary_user"], "--", "env"]
        + ["%s=%s" % item for item in session_env.items()]
        + ["OMARCHY_PATH=" + config["omarchy_path"], binary, "lock", "status"],
        env=env,
    )
    if res is None:
        return False
    try:
        status = json.loads(res.stdout)
    except ValueError:
        return False
    if not isinstance(status, dict):
        return False
    return any(bool(status.get(key)) for key in
               ("locked", "sessionLocked", "secure", "requested"))


def sessions_due(now, next_lock, next_other):
    """Which checks are due: (lock check due, other-user check due)."""
    return now >= next_lock, now >= next_other


def follow_sessions():
    """Poll logind (and Omarchy) for 'locked' and 'other users' in one thread.

    Both answers come from the same loginctl calls, but each one keeps its own
    interval (lock_poll_seconds, other_user_poll_seconds): logind is asked when
    either is due, and only the due value is refreshed.
    """
    global cached_locked, cached_other_user, cached_other_users
    logind_lock, names = False, []
    next_lock = next_other = 0.0
    while not stop_event.is_set():
        config = CONFIG
        now = time.monotonic()
        lock_due, other_due = sessions_due(now, next_lock, next_other)
        try:
            if lock_due or other_due:
                result = poll_logind()
                if result is None:
                    log_limited("loginctl", "loginctl failed; keeping the last known "
                                "session state", 300.0)
                else:
                    if lock_due:
                        logind_lock = result[0]
                    if other_due:
                        names = result[1]
                with state_lock:
                    locked = cached_locked
                if lock_due:
                    locked = logind_lock or shell_locked()
                with state_lock:
                    changed = locked != cached_locked or names != cached_other_users
                    cached_locked = locked
                    cached_other_user = bool(names)
                    cached_other_users = names
                if changed:
                    wake_event.set()
        except Exception as exc:  # this thread must never die silently
            log_limited("sessions", "session poller error: %r" % (exc,))
        if lock_due:
            next_lock = now + config["lock_poll_seconds"]
        if other_due:
            next_other = now + config["other_user_poll_seconds"]
        # Wake for whichever check is due next (both deadlines are in the future).
        stop_event.wait(max(0.05, min(next_lock, next_other) - time.monotonic()))


# ------------------------------------------------------------ elevation ---

def is_interactive(tty):
    return tty.startswith("pts/") or tty.startswith("tty")


def is_privileged_shell(command):
    """True when the command's first word is `su` or an interactive shell."""
    fields = command.split()
    if not fields:
        return False
    name = posixpath.basename(fields[0]).lstrip("-")
    return name == "su" or name in SHELL_NAMES


def parse_sudo_line(line):
    """Classify one journald sudo message (any invoking user).

    Returns ("shell", pid), ("command", pid), ("close", pid) or None.
    """
    match = LINE_RE.search(line)
    if not match:
        return None
    pid, message = int(match.group(1)), match.group(2)
    command_match = CMD_RE.match(message)
    if command_match:
        tty, fields = command_match.group(1), command_match.group(2)
        if not is_interactive(tty):
            return None
        # sudo does not escape PWD, ENV or the arguments, so a crafted
        # directory or argument can carry a "COMMAND=" of its own and the real
        # field cannot be told apart. A root shell in any of them counts:
        # better red a moment too long than a root shell shown as green.
        commands = [fields[m.end():] for m in COMMAND_FIELD_RE.finditer(fields)]
        shell = any(is_privileged_shell(command) for command in commands)
        return ("shell" if shell else "command"), pid
    if CLOSE_RE.match(message):
        return "close", pid
    return None


def end_elevation_locked(now):
    """Last root shell is gone: fade from red. Caller holds state_lock."""
    global flash_until, fade_from, fade_start
    fade_from = COLORS["elevated"]
    fade_start = now
    flash_until = 0.0


def handle_sudo_line(line, replay_into=None):
    """Apply one journald sudo message.

    With `replay_into` (a set of pids) the line is only replayed into that
    set: old log lines must not flash, fade or touch the live state.
    """
    global flash_until, fade_from, fade_start
    event = parse_sudo_line(line)
    if event is None:
        return
    kind, pid = event
    if replay_into is not None:
        if kind == "shell":
            replay_into.add(pid)
        elif kind == "close":
            replay_into.discard(pid)
        return
    now = time.monotonic()
    with state_lock:
        if kind == "shell":
            # Root shell: stay red until its sudo session closes.
            shell_pids.add(pid)
            fade_from = None
            flash_until = 0.0
        elif kind == "command":
            if not shell_pids:
                # Single command: brief orange, then fade back to green.
                flash_until = now + CONFIG["flash_seconds"]
                fade_from = COLORS["flash"]
                fade_start = flash_until
        elif pid in shell_pids:
            shell_pids.discard(pid)
            if not shell_pids:
                end_elevation_locked(now)
    wake_event.set()


def sudo_pid_alive(pid):
    """Is this pid still the sudo process (or the shell it became)?"""
    try:
        with open("/proc/%d/comm" % pid, encoding="utf-8", errors="replace") as f:
            comm = f.read().strip()
    except (FileNotFoundError, ProcessLookupError):
        return False
    except OSError:
        return True  # cannot tell: keep showing red rather than a false all-clear
    # sudo normally stays as the parent of the shell; without a PAM session
    # it execs the shell directly, so the pid then is the shell itself.
    return comm == "sudo" or is_privileged_shell(comm)


def prune_stale_pids():
    """Drop tracked sudo pids whose process is gone (no close event seen)."""
    with state_lock:
        pids = list(shell_pids)
    dead = [pid for pid in pids if not sudo_pid_alive(pid)]
    if not dead:
        return
    with state_lock:
        was_elevated = bool(shell_pids)
        shell_pids.difference_update(dead)
        if was_elevated and not shell_pids:
            end_elevation_locked(time.monotonic())
    wake_event.set()


def read_boot_sudo_log():
    """This boot's sudo messages: (lines, cursor), or (None, None) on failure."""
    res = run_command([JOURNALCTL, "-b", "-t", "sudo", "-o", "short",
                       "--no-pager", "--show-cursor"], timeout=30)
    if res is None:
        return None, None
    lines, cursor = [], None
    for line in res.stdout.splitlines():
        if line.startswith(CURSOR_PREFIX):
            cursor = line[len(CURSOR_PREFIX):].strip() or None
        else:
            lines.append(line)
    if res.returncode != 0 and cursor is None and "-- No entries --" not in lines:
        return None, None
    return lines, cursor


def resync_sudo_state():
    """Rebuild the set of open root shells from this boot's journal.

    Returns the journal cursor to continue from (None if there is none).
    """
    lines, cursor = read_boot_sudo_log()
    if lines is None:
        return None
    pids = set()
    for line in lines:
        handle_sudo_line(line, replay_into=pids)
    alive = set(pid for pid in pids if sudo_pid_alive(pid))
    with state_lock:
        was_elevated = bool(shell_pids)
        shell_pids.clear()
        shell_pids.update(alive)
        if was_elevated and not shell_pids:
            end_elevation_locked(time.monotonic())
    wake_event.set()
    return cursor


def follow_sudo_once():
    """Resync, then follow new sudo messages until journalctl exits."""
    global journal_proc
    try:
        cursor = resync_sudo_state()
    finally:
        journal_synced.set()
    cmd = [JOURNALCTL, "-f", "-t", "sudo", "--no-pager", "-o", "short"]
    # Continue exactly after the replayed entries: nothing lost, nothing twice.
    cmd += ["--after-cursor=" + cursor] if cursor else ["-n", "0"]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf-8", errors="replace",
    )
    journal_proc = proc
    try:
        for line in proc.stdout:
            handle_sudo_line(line.rstrip("\n"))
    finally:
        journal_proc = None
        if proc.poll() is None:
            proc.terminate()
        proc.stdout.close()
        proc.wait()


def follow_sudo_events():
    while not stop_event.is_set():
        try:
            follow_sudo_once()
            if not stop_event.is_set():
                log_limited("journal-exit", "journalctl follower exited; restarting it")
        except Exception as exc:  # this thread must never die silently
            log_limited("journal", "sudo journal follower error: %r" % (exc,))
        stop_event.wait(2.0)


# ------------------------------------------------------ colour selection ---

def smoothstep(t):
    return t * t * (3.0 - 2.0 * t)


def override_is_active(rgb, until, now):
    return rgb is not None and (until is None or now < until)


def select_color(now, colors, fade_seconds, locked=False, elevated=False,
                 flash_until=0.0, other_user=False, override_rgb=None,
                 override_until=None, fade_from=None, fade_start=0.0):
    """Pick what to display. Pure function; returns (rgb, label).

    Priority: locked, elevated, flash, other_user, manual override, fade,
    normal. A manual override never hides a real security state.
    """
    if locked:
        return colors["locked"], "locked"
    if elevated:
        return colors["elevated"], "elevated"
    if now < flash_until:
        return colors["flash"], "flash"
    if other_user:
        return colors["other_user"], "other_user"
    if override_is_active(override_rgb, override_until, now):
        return tuple(override_rgb), "override"
    if fade_from is not None:
        t = (now - fade_start) / max(0.001, fade_seconds)
        if t <= 0.0:
            return tuple(fade_from), "fade 0%"
        if t < 1.0:
            k = smoothstep(t)
            rgb = tuple(round(a + (b - a) * k)
                        for a, b in zip(fade_from, colors["normal"]))
            return rgb, "fade %d%%" % int(t * 100)
    return colors["normal"], "normal"


def snapshot_state():
    """One consistent copy of everything the colour selection depends on."""
    with state_lock:
        return {
            "config": CONFIG,
            "colors": COLORS,
            "locked": cached_locked,
            "elevated": bool(shell_pids),
            "flash_until": flash_until,
            "other_user": cached_other_user,
            "other_users": list(cached_other_users),
            "override_rgb": override_rgb,
            "override_until": override_until,
            "fade_from": fade_from,
            "fade_start": fade_start,
        }


def pick_color(snap, now):
    return select_color(
        now, snap["colors"], snap["config"]["fade_seconds"],
        locked=snap["locked"], elevated=snap["elevated"],
        flash_until=snap["flash_until"], other_user=snap["other_user"],
        override_rgb=snap["override_rgb"], override_until=snap["override_until"],
        fade_from=snap["fade_from"], fade_start=snap["fade_start"],
    )


def retire_expired(snap, now):
    """Forget an expired override / a finished fade.

    Only what the snapshot saw is cleared: a command or sudo event that
    arrived after the snapshot was taken is left alone.
    """
    global override_rgb, override_until, fade_from
    with state_lock:
        if (override_rgb is not None and override_until is not None
                and override_rgb is snap["override_rgb"]
                and override_until == snap["override_until"]
                and now >= override_until):
            override_rgb = None
            override_until = None
        if (fade_from is not None
                and fade_from is snap["fade_from"]
                and fade_start == snap["fade_start"]
                and now - fade_start >= max(0.001, snap["config"]["fade_seconds"])):
            fade_from = None


def next_wait(snap, label, now):
    """How long the main loop may sleep before it has to look again."""
    config = snap["config"]
    timed_override = snap["override_rgb"] is not None and snap["override_until"] is not None
    animating = label.startswith("fade") or now < snap["flash_until"] or timed_override
    wait = config["step_seconds"] if animating else config["poll"]
    return max(0.05, min(MAX_WAIT_SECONDS, wait))


# -------------------------------------------------------------- commands ---

def build_status(now=None):
    """The STATUS document (plain JSON-safe values only)."""
    if now is None:
        now = time.monotonic()
    snap = snapshot_state()
    rgb, label = pick_color(snap, now)
    config = snap["config"]
    ov_rgb, ov_until = snap["override_rgb"], snap["override_until"]
    active = override_is_active(ov_rgb, ov_until, now)
    return {
        "state": label,
        "rgb": list(rgb),
        "locked": bool(snap["locked"]),
        "elevated": bool(snap["elevated"]),
        "other_user": bool(snap["other_user"]),
        "other_users": list(snap["other_users"]),
        "override_active": active,
        "override_rgb": list(ov_rgb) if active else None,
        "override_remaining": max(0.0, ov_until - now) if active and ov_until is not None else None,
        "fade_seconds": config["fade_seconds"],
        "flash_seconds": config["flash_seconds"],
        "poll": config["poll"],
        "listen_enabled": config["listen_enabled"],
        "listen_protocol": config["listen_protocol"],
        "listen_port": config["listen_port"],
        "listen_addr": config["listen_addr"],
    }


def status_json():
    return json.dumps(build_status(), separators=(",", ":"), allow_nan=False)


def parse_color_value(value):
    """An int, or a string holding one (line protocol), clamped to 0..255."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("not an integer")
    return clamp_byte(value)


def parse_duration(value):
    """Seconds as a finite float in 0..86400; None means 0 (= indefinite)."""
    if value is None:
        return 0.0
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("not a number")
    try:
        seconds = float(value)
    except OverflowError:
        raise ValueError("too large")
    if not math.isfinite(seconds) or not 0.0 <= seconds <= MAX_SECONDS:
        raise ValueError("out of range")
    return seconds


def set_override(rgb, seconds):
    global override_rgb, override_until
    now = time.monotonic()
    with state_lock:
        override_rgb = tuple(rgb)
        override_until = (now + seconds) if seconds > 0 else None
    wake_event.set()


def command_color(r, g, b, seconds=None):
    try:
        rgb = (parse_color_value(r), parse_color_value(g), parse_color_value(b))
    except ValueError:
        return "ERR bad color"
    try:
        seconds = parse_duration(seconds)
    except ValueError:
        return "ERR bad duration"
    set_override(rgb, seconds)
    return "OK color %d %d %d" % rgb


def command_state(name, seconds=None):
    colors = COLORS
    name = name.lower() if isinstance(name, str) else None
    if name not in colors:
        return "ERR unknown state"
    try:
        seconds = parse_duration(seconds)
    except ValueError:
        return "ERR bad duration"
    set_override(colors[name], seconds)
    return "OK state %s" % name


def command_clear():
    global override_rgb, override_until
    with state_lock:
        override_rgb = None
        override_until = None
    wake_event.set()
    return "OK cleared"


def command_reload():
    load_config()
    command_clear()
    return "OK reloaded"


def apply_command(cmd):
    """Apply one line-protocol command. Returns the response string."""
    parts = cmd.split() if cmd else []
    if not parts:
        return "ERR empty"
    op, args = parts[0].upper(), parts[1:]
    if op == "STATUS":
        return "OK " + status_json()
    if op == "RELOAD":
        return command_reload()
    if op == "CLEAR":
        return command_clear()
    if op == "COLOR":
        if len(args) < 3:
            return "ERR bad color"
        return command_color(args[0], args[1], args[2], args[3] if len(args) > 3 else None)
    if op == "STATE":
        if not args:
            return "ERR unknown state"
        return command_state(args[0], args[1] if len(args) > 1 else None)
    return "ERR unknown command"


def apply_json_command(path, raw):
    """Apply the JSON body of POST /color or POST /state (same commands)."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        return "ERR bad json"
    if not isinstance(data, dict):
        return "ERR bad request"
    seconds = data.get("seconds")
    seconds_ok = "seconds" not in data or (
        isinstance(seconds, (int, float)) and not isinstance(seconds, bool))
    if path == "/color":
        rgb = [data.get(key) for key in ("r", "g", "b")]
        if any(type(v) is not int for v in rgb):
            return "ERR bad color"
        if not seconds_ok:
            return "ERR bad duration"
        return command_color(rgb[0], rgb[1], rgb[2], seconds)
    name = data.get("name")
    if not isinstance(name, str):
        return "ERR unknown state"
    if not seconds_ok:
        return "ERR bad duration"
    return command_state(name, seconds)


def log_control(peer, resp):
    """Log state-changing commands and errors (not the frequent STATUS)."""
    if resp.startswith("OK {"):
        return
    where = "%s:%s" % tuple(peer[:2]) if peer else "local"
    log("control %s -> %s" % (where, resp))


def handle_control_message(data, addr=None):
    text = data.decode("utf-8", errors="replace").strip()
    resp = apply_command(text)
    log_control(addr, resp)
    return resp.encode("utf-8") + b"\n"


# -------------------------------------------------------------- listener ---

def address_family(addr):
    return socket.AF_INET6 if ":" in addr else socket.AF_INET


def is_loopback(addr):
    if addr.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return False


def host_header_allowed(value):
    """Accept only an IP literal or `localhost` (optional port) as Host.

    Any other name means a browser was pointed at us through DNS
    (DNS rebinding), so the request is refused.
    """
    host = value.strip()
    if host.startswith("["):
        end = host.find("]")
        if end < 0 or not re.fullmatch(r"(:[0-9]*)?", host[end + 1:]):
            return False
        host = host[1:end]
        if ":" not in host:
            return False
    elif host.count(":") == 1:
        host, port = host.split(":")
        if not re.fullmatch(r"[0-9]*", port):
            return False
    if host.lower() == "localhost":
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def bound_socket(addr, port, kind):
    sock = socket.socket(address_family(addr), kind)
    try:
        if kind == socket.SOCK_STREAM:
            # Only TCP needs this (rebinding during TIME_WAIT after a restart).
            # On a UDP socket it would let any other program bind the same
            # port as well: no bind error, and it could take over the port.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((addr, port))
    except BaseException:
        sock.close()
        raise
    return sock


def serve_socket(sock, name, step):
    """Call step() until shutdown. Errors are logged and the loop goes on."""
    def run():
        while not stop_event.is_set():
            try:
                step()
            except Exception as exc:  # this thread must never die silently
                if stop_event.is_set() or sock.fileno() < 0:
                    break
                log_limited(name, "%s listener error: %r" % (name, exc))
                stop_event.wait(0.2)
        sock.close()
    threading.Thread(target=run, daemon=True, name="kbd-" + name).start()


def start_udp_server(addr, port):
    sock = bound_socket(addr, port, socket.SOCK_DGRAM)

    def step():
        data, peer = sock.recvfrom(MAX_LINE)
        sock.sendto(handle_control_message(data, peer), peer)

    serve_socket(sock, "udp", step)
    return sock


def start_tcp_server(addr, port):
    sock = bound_socket(addr, port, socket.SOCK_STREAM)
    try:
        sock.listen(TCP_MAX_CONNECTIONS)
    except BaseException:
        sock.close()
        raise
    slots = threading.BoundedSemaphore(TCP_MAX_CONNECTIONS)

    def handle_conn(conn, peer):
        try:
            with conn:
                conn.settimeout(TCP_IDLE_SECONDS)
                buf = b""
                while not stop_event.is_set():
                    data = conn.recv(4096)
                    if not data:
                        break
                    buf += data
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        # A CR before the newline belongs to the line ending,
                        # not to the line: CRLF and LF have the same limit.
                        if line.endswith(b"\r"):
                            line = line[:-1]
                        if len(line) > MAX_LINE:
                            return
                        if HTTP_REQUEST_RE.match(line):
                            # A web page made a browser connect here. Drop it
                            # before any line of its request body is run.
                            log_limited("tcp-http", "TCP control: closed a connection "
                                        "from %s:%s that sent an HTTP request" % peer[:2])
                            return
                        # Every line gets one reply, an empty one "ERR empty".
                        conn.sendall(handle_control_message(line, peer))
                    if len(buf) > MAX_LINE + 1:  # + 1: a CR whose LF is still on the way
                        return  # over-long line: drop the connection
                if buf.strip():
                    conn.sendall(handle_control_message(buf, peer))
        except OSError:
            pass  # idle timeout or the peer went away
        except Exception as exc:
            log_limited("tcp-conn", "TCP handler error: %r" % (exc,))
        finally:
            slots.release()

    def step():
        conn, peer = sock.accept()
        if not slots.acquire(blocking=False):
            conn.close()  # too many connections
            return
        try:
            threading.Thread(target=handle_conn, args=(conn, peer), daemon=True).start()
        except BaseException:
            slots.release()
            conn.close()
            raise

    serve_socket(sock, "tcp", step)
    return sock


class DeadlineReader(io.RawIOBase):
    """Reads a socket against one deadline for everything that is read.

    A socket timeout alone starts again with every recv, so a client could
    keep a connection (thread and file descriptor) for as long as it likes
    by sending one byte now and then.
    """

    def __init__(self, sock, seconds):
        super().__init__()
        self._sock = sock
        self._seconds = seconds
        self._deadline = time.monotonic() + seconds

    def readable(self):
        return True

    def readinto(self, buffer):
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout("request took too long")
        self._sock.settimeout(remaining)
        try:
            return self._sock.recv_into(buffer)
        finally:
            self._sock.settimeout(self._seconds)  # for writing the reply


class ControlHandler(BaseHTTPRequestHandler):
    server_version = "security-kbd-asus"
    sys_version = ""
    # Socket timeout, and the time one whole request may take to arrive
    # (a connection carries one request: HTTP/1.0, no keep-alive).
    timeout = HTTP_TIMEOUT_SECONDS
    post_paths = ("/color", "/state", "/clear", "/reload")

    def setup(self):
        super().setup()
        self.rfile.close()
        self.rfile = io.BufferedReader(DeadlineReader(self.connection, self.timeout))

    def log_message(self, fmt, *args):
        return

    def parse_request(self):
        # The browser defences apply to every request, whatever its method
        # (also the ones answered with 501), so they are checked here, as
        # soon as the headers are known and before the method is looked up.
        return super().parse_request() and not self._refused()

    def _reply(self, code, body, headers=()):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _result(self, code, text, headers=()):
        self._reply(code, json.dumps({"result": text}) + "\n", headers)

    def send_error(self, code, message=None, explain=None):
        # Malformed requests and unsupported methods: answer in JSON too.
        self.close_connection = True
        self._result(code, "ERR %s" % (message or "error").lower())

    def _refused(self):
        """Browser / CSRF / DNS-rebinding defences (see parse_request)."""
        hosts = self.headers.get_all("Host") or []
        if (self.headers.get("Origin") is not None or len(hosts) > 1
                or (hosts and not host_header_allowed(hosts[0]))):
            self._result(403, "ERR forbidden")
            return True
        return False

    def _read_body(self):
        """Return the request body, or None after an error reply."""
        raw = self.headers.get("Content-Length")
        if raw is None:
            return b""
        if not re.fullmatch(r"[0-9]+", raw.strip()):
            self._result(400, "ERR bad content length")
            return None
        # Judge the number of digits first: int() raises ValueError for a
        # string of more than a few thousand digits.
        digits = raw.strip().lstrip("0") or "0"
        if len(digits) > len(str(MAX_BODY)) or int(digits) > MAX_BODY:
            self._result(413, "ERR body too large")
            return None
        length = int(digits)
        try:
            body = self.rfile.read(length)
        except OSError:
            self.close_connection = True  # timed out or reset
            return None
        if len(body) != length:
            self._result(400, "ERR incomplete body")
            return None
        return body

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/status":
            self._reply(200, status_json())
        elif path in self.post_paths:
            self._result(405, "ERR method not allowed", [("Allow", "POST")])
        else:
            self._result(404, "ERR not found")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/status":
            self._result(405, "ERR method not allowed", [("Allow", "GET")])
            return
        if path not in self.post_paths:
            self._result(404, "ERR not found")
            return
        body = self._read_body()
        if body is None:
            return
        if path == "/clear":
            resp = command_clear()
        elif path == "/reload":
            resp = command_reload()
        elif self.headers.get_content_type() != "application/json":
            self._result(415, "ERR content type must be application/json")
            return
        else:
            resp = apply_json_command(path, body)
        log_control(self.client_address, resp)
        self._result(200 if resp.startswith("OK") else 400, resp)


class ControlHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, port):
        self.address_family = address_family(addr)
        # One thread per connection, so the connections have to be limited
        # or a client could use up the daemon's threads and file descriptors.
        self.slots = threading.BoundedSemaphore(TCP_MAX_CONNECTIONS)
        super().__init__((addr, port), ControlHandler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)  # too many connections
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()  # the handler thread did not start
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def server_bind(self):
        # Like HTTPServer.server_bind, but without its reverse DNS lookup.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        log_limited("http", "HTTP handler error: %r" % (sys.exc_info()[1],))


def start_http_server(addr, port):
    server = ControlHTTPServer(addr, port)

    def run():
        while not stop_event.is_set():
            try:
                server.serve_forever()
                break  # shutdown() was called
            except Exception as exc:  # this thread must never die silently
                log_limited("http-serve", "HTTP listener error: %r" % (exc,))
                stop_event.wait(0.2)
        server.server_close()
    threading.Thread(target=run, daemon=True, name="kbd-http").start()
    return server


def start_control_listener():
    """Start the optional control listener. Returns it, or None."""
    config = CONFIG
    if not config["listen_enabled"]:
        return None
    proto, addr, port = config["listen_protocol"], config["listen_addr"], config["listen_port"]
    starters = {"udp": start_udp_server, "tcp": start_tcp_server, "http": start_http_server}
    if proto not in starters:
        log("unknown listen_protocol=%r (expected udp|tcp|http); control listener "
            "disabled" % proto, error=True)
        return None
    if not is_loopback(addr):
        log("WARNING: listen_addr=%s is not a loopback address: the unauthenticated "
            "control port %d is reachable from the network" % (addr, port), error=True)
    try:
        listener = starters[proto](addr, port)
    except (OSError, ValueError, OverflowError) as exc:
        log("cannot listen on %s %s:%d: %s; running without the control listener"
            % (proto, addr, port, exc), error=True)
        return None
    log("%s control listening on %s:%d" % (proto.upper(), addr, port))
    return listener


# ------------------------------------------------------------------ main ---

def main():
    global stopping
    stopping = False
    load_config()

    def stop(_signum, _frame):
        # Only a flag: the main loop wakes at least once a second to see it.
        global stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    if not os.path.exists(MODE_FILE):
        log("%s does not exist: this hardware/driver does not expose kbd_rgb_mode "
            "(ASUS TUF-style WMI RGB keyboard needed); will keep retrying in case "
            "the driver loads later" % MODE_FILE, error=True)

    threading.Thread(target=follow_sudo_events, daemon=True, name="kbd-journal").start()
    threading.Thread(target=follow_sessions, daemon=True, name="kbd-sessions").start()
    start_control_listener()
    # Let the journal replay finish first, so a root shell that was already
    # open before a restart is red from the first write on.
    journal_synced.wait(2.0)

    last_rgb = None
    last_kind = None
    next_prune = 0.0
    try:
        while not stopping:
            wake_event.clear()
            now = time.monotonic()
            if now >= next_prune:
                prune_stale_pids()
                next_prune = now + PRUNE_SECONDS

            snap = snapshot_state()
            rgb, label = pick_color(snap, now)
            retire_expired(snap, now)

            # last_rgb is only updated after a successful write, so a failed
            # write is retried on the next iteration.
            if rgb != last_rgb and write_rgb(rgb):
                last_rgb = rgb
                kind = label.split()[0]
                if kind != "fade" or last_kind != "fade":
                    log("%s -> %s" % (kind, rgb))
                last_kind = kind

            wake_event.wait(next_wait(snap, label, now))
    finally:
        stop_event.set()
        proc = journal_proc
        if proc is not None:
            try:
                proc.terminate()
            except OSError:
                pass
        if write_rgb(COLORS["stopped"]):
            log("stopped -> %s (daemon exiting)" % (COLORS["stopped"],))


if __name__ == "__main__":
    main()
