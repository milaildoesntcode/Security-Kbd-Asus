#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Security-Kbd-Asus — 100% Vibe Coded project.
"""Internal (built-in) keyboard RGB security indicator.

States (only the built-in ASUS keyboard backlight is ever written):
  elevated - a root shell started with sudo is still open (red):
             `sudo su`, `sudo -i`, `sudo -s`, `sudo bash`, ...
  flash    - a single sudo command just ran (orange, briefly)
  fade     - smooth transition from red/orange back to green
  locked   - the desktop session is locked (off)
  other_user - another user is logged in (blue by default)
  degraded - sudo events may be getting lost, so green cannot be trusted (purple)

Sudo events come from journald and are matched for any user with a terminal;
the session-close event of a root shell ends its red state.

The daemon checks that it can still see those events: it regularly logs a probe
message and expects to read it back, and it watches for journald's own notice
that it is dropping messages from a login session (sudo's included).
Colors live in /etc/security-kbd-asus/kbd-color.conf.

Optional network control (for GUI / integrations):
  listen_enabled=1
  listen_protocol=udp|tcp|http
  listen_port=7777
  listen_addr=127.0.0.1

Commands:
  UDP/TCP line: COLOR R G B [seconds]
                STATE normal|elevated|flash|locked|other_user|degraded [seconds]
                RELOAD
                STATUS
  HTTP: GET /status
        GET /color?r=R&g=G&b=B&seconds=S
        POST /color  (json or form: r,g,b,seconds)
        POST /reload
"""
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

SYSFS = "/sys/class/leds/asus::kbd_backlight"
MODE_FILE = SYSFS + "/kbd_rgb_mode"
BRIGHTNESS_FILE = SYSFS + "/brightness"
CONF = "/etc/security-kbd-asus/kbd-color.conf"

# The desktop lock check still follows the logged-in user's Wayland session.
# These can be overridden in the config file for non-default setups.
UID = 1000
USERNAME = "desktopuser"
RUNTIME = "/run/user/%d" % UID
WAYLAND = "wayland-1"
DISPLAY = ":0"

DEFAULTS = {
    "normal": "1 0 40 220 40 0",     # static green
    "elevated": "1 0 220 40 40 0",   # static red
    "flash": "1 0 255 150 20 0",     # static orange
    "locked": "1 0 0 0 0 0",         # static black/off
    "other_user": "1 0 40 120 255 0", # static blue when another user is logged in
    "degraded": "1 0 180 0 255 0",   # static purple when sudo events may be lost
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
    "listen_enabled": "0",
    "listen_protocol": "udp",
    "listen_port": "7777",
    "listen_addr": "127.0.0.1",
}

COLORS = {}
CONFIG = {}
GLOBALS = {}
shell_pids = set()
flash_until = 0.0
fade_from = None
fade_start = 0.0
stopping = False
journal_proc = None
cached_locked = False
cached_other_user = False
cached_other_users = []
state_lock = threading.Lock()
override_rgb = None
override_until = 0.0
last_status = {"state": "normal", "rgb": [40, 220, 40], "locked": False, "elevated": False, "other_user": False}

LINE_RE = re.compile(r"\bsudo\[(\d+)\]:\s*(.*)$")
CMD_RE = re.compile(r"^\s*\S+\s*:\s*TTY=(\S+)\s*;.*\bCOMMAND=(.*)$")
# `sudo -i` uses the PAM service "sudo-i" on some distributions.
CLOSE_RE = re.compile(r"^pam_unix\(sudo(?:-i)?:session\): session closed for user ")

# `sudo <one of these>` opens a root shell. `sudo -i` and `sudo -s` are logged
# with the shell they start, so they are covered as well.
ROOT_SHELLS = frozenset((
    "su", "bash", "sh", "zsh", "fish", "dash", "ksh", "mksh", "tcsh", "csh",
    "nu", "xonsh", "elvish", "pwsh",
))

# Checking that sudo events still arrive (see watch_sudo_events).
JOURNAL_SOCKET = "/run/systemd/journal/socket"
PROBE_ID = "security-kbd-asus-probe"
PROBE_SECONDS = 30.0        # time between two checks
PROBE_DEADLINE = 10.0       # a probe not read back by then counts as lost
DROPPED_HOLD_SECONDS = 90.0 # journald repeats its notice about every 30 s
JOURNAL_DROPPED_ID = "a596d6fe7bfa4994828e72309e95d61e"  # SD_MESSAGE_JOURNAL_DROPPED
PROBE_RE = re.compile(r"\b" + PROBE_ID + r"(?:\[\d+\])?: ([0-9a-f]+)$")
# journald limits messages per unit, and sudo run in a terminal belongs to one
# of these. Noise from any other unit cannot push sudo's messages out.
DROPPED_RE = re.compile(
    r"\bSuppressed \d+ messages from (user@\d+\.service|session-\S+\.scope)")

probe_token = None          # probe that has not been read back yet
probe_lost = False
dropped_until = 0.0


def clamp_byte(v):
    return max(0, min(255, int(v)))


def parse_rgb_triplet(text):
    parts = [p for p in re.split(r"[\s,;]+", text.strip()) if p]
    if len(parts) != 3:
        raise ValueError("expected R G B")
    return tuple(clamp_byte(p) for p in parts)


def load_config():
    values = dict(DEFAULTS)
    try:
        with open(CONF, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                if key in values:
                    values[key] = val.strip()
                else:
                    # preserve unknown-but-maybe-future keys in memory
                    values[key] = val.strip()
    except OSError:
        pass
    for name in ("normal", "elevated", "flash", "locked", "other_user", "degraded"):
        try:
            parts = [int(x) for x in values.get(name, DEFAULTS[name]).split()]
            if len(parts) != 6:
                raise ValueError("expected 6 fields")
            COLORS[name] = tuple(clamp_byte(x) for x in parts[2:5])
            # keep full mode/speed fields
            values[name + "_mode"] = str(parts[0])
            values[name + "_speed"] = str(parts[5])
            values[name + "_extra"] = str(parts[1])
        except ValueError:
            parts = [int(x) for x in DEFAULTS[name].split()]
            COLORS[name] = tuple(parts[2:5])
            values[name + "_mode"] = str(parts[0])
            values[name + "_speed"] = str(parts[5])
            values[name + "_extra"] = str(parts[1])

    def ffloat(key, default, lo=0.0, hi=3600.0):
        try:
            return max(lo, min(hi, float(values.get(key, default))))
        except ValueError:
            return float(default)

    def fint(key, default, lo=0, hi=65535):
        try:
            return max(lo, min(hi, int(float(values.get(key, default)))))
        except ValueError:
            return int(default)

    CONFIG.clear()
    CONFIG.update(values)
    CONFIG["poll"] = ffloat("poll", DEFAULTS["poll"], 0.2, 60.0)
    CONFIG["fade_seconds"] = ffloat("fade_seconds", DEFAULTS["fade_seconds"], 0.0, 300.0)
    CONFIG["flash_seconds"] = ffloat("flash_seconds", DEFAULTS["flash_seconds"], 0.0, 60.0)
    CONFIG["step_seconds"] = ffloat("step_seconds", DEFAULTS["step_seconds"], 0.02, 5.0)
    CONFIG["lock_poll_seconds"] = ffloat("lock_poll_seconds", DEFAULTS["lock_poll_seconds"], 0.2, 60.0)
    CONFIG["other_user_poll_seconds"] = ffloat("other_user_poll_seconds", DEFAULTS["other_user_poll_seconds"], 0.5, 120.0)
    CONFIG["primary_user"] = str(values.get("primary_user", USERNAME)).strip() or USERNAME
    CONFIG["primary_uid"] = fint("primary_uid", UID, 0, 65534)
    GLOBALS["RUNTIME"] = "/run/user/%d" % CONFIG["primary_uid"]
    CONFIG["wayland_display"] = str(values.get("wayland_display", WAYLAND)).strip() or WAYLAND
    CONFIG["display"] = str(values.get("display", DISPLAY)).strip() or DISPLAY
    CONFIG["listen_enabled"] = str(values.get("listen_enabled", "0")).strip().lower() in ("1", "true", "yes", "on")
    CONFIG["listen_protocol"] = str(values.get("listen_protocol", "udp")).strip().lower()
    CONFIG["listen_port"] = fint("listen_port", DEFAULTS["listen_port"], 1, 65535)
    CONFIG["listen_addr"] = str(values.get("listen_addr", "127.0.0.1")).strip() or "127.0.0.1"
    return CONFIG["poll"]


def write_rgb(rgb):
    # First field: 0 = set the color, 1 = also save it to the BIOS. A fade is
    # dozens of writes, so never save.
    value = "0 0 %d %d %d 0\n" % rgb
    try:
        with open(MODE_FILE, "w", encoding="ascii") as f:
            f.write(value)
        # A color is useless if the backlight is physically off. Raise a
        # zero brightness to the lowest visible level, but never lower a
        # user-selected brightness.
        if rgb != COLORS.get("locked", (0, 0, 0)):
            try:
                with open(BRIGHTNESS_FILE, encoding="ascii") as f:
                    if int(f.read().strip()) == 0:
                        with open(BRIGHTNESS_FILE, "w", encoding="ascii") as g:
                            g.write("1\n")
            except (OSError, ValueError):
                pass
        return True
    except OSError as exc:
        print("security-kbd-asus: cannot write %s: %s" % (MODE_FILE, exc), file=sys.stderr)
        return False


def logind_locked():
    try:
        out = subprocess.run(
            ["loginctl", "list-sessions", "--no-legend"],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 6 or parts[5] != "user":
            continue
        try:
            res = subprocess.run(
                ["loginctl", "show-session", parts[0], "-p", "LockedHint", "--value"],
                capture_output=True, text=True, timeout=5, check=False,
            )
            if res.stdout.strip() == "yes":
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def shell_locked():
    """Omarchy uses the Wayland session-lock protocol, not loginctl."""
    try:
        env = dict(os.environ)
        env.update({
            "XDG_RUNTIME_DIR": GLOBALS.get("RUNTIME", RUNTIME),
            "WAYLAND_DISPLAY": CONFIG.get("wayland_display", WAYLAND),
            "DISPLAY": CONFIG.get("display", DISPLAY),
        })
        res = subprocess.run(
            ["/usr/bin/runuser", "-u", CONFIG.get("primary_user", USERNAME), "--", "env",
             "XDG_RUNTIME_DIR=" + GLOBALS.get("RUNTIME", RUNTIME),
             "WAYLAND_DISPLAY=" + CONFIG.get("wayland_display", WAYLAND),
             "DISPLAY=" + CONFIG.get("display", DISPLAY),
             "OMARCHY_PATH=/usr/share/omarchy",
             "/usr/bin/omarchy-shell", "lock", "status"],
            capture_output=True, text=True, timeout=5, check=False, env=env,
        )
        status = json.loads(res.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    return any(bool(status.get(key)) for key in
               ("locked", "sessionLocked", "secure", "requested"))


def session_locked():
    return logind_locked() or shell_locked()


def other_users_logged_in():
    """Return (active, names) for non-primary interactive/local/remote users."""
    names = set()
    try:
        out = subprocess.run(
            ["loginctl", "list-sessions", "--no-legend"],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False, []
    for line in out.splitlines():
        parts = line.split()
        # session uid user seat leader class tty ...
        if len(parts) < 6:
            continue
        session_id, uid, user, seat, _leader, cls = parts[:6]
        primary_user = CONFIG.get("primary_user", USERNAME)
        primary_uid = str(CONFIG.get("primary_uid", UID))
        if user in (primary_user, "root") or uid in (primary_uid, "0"):
            continue
        # count real user sessions (local/remote), ignore greeter etc.
        if cls not in ("user",):
            continue
        # Optional: confirm active/online state where available
        try:
            res = subprocess.run(
                ["loginctl", "show-session", session_id, "-p", "State", "--value"],
                capture_output=True, text=True, timeout=5, check=False,
            )
            state = res.stdout.strip()
            if state and state not in ("active", "online", "opening"):
                continue
        except (OSError, subprocess.SubprocessError):
            pass
        names.add(user)
    return (len(names) > 0), sorted(names)


def is_interactive(tty):
    return tty.startswith("pts/") or tty.startswith("tty")


def is_privileged_shell(command):
    fields = command.split()
    return bool(fields) and os.path.basename(fields[0]) in ROOT_SHELLS


def handle_sudo_line(line):
    """Interpret one journald sudo message (any invoking user)."""
    global shell_pids, flash_until, fade_from, fade_start
    match = LINE_RE.search(line)
    if not match:
        return
    pid, message = int(match.group(1)), match.group(2)

    command_match = CMD_RE.match(message)
    if command_match:
        tty, command = command_match.group(1), command_match.group(2)
        if not is_interactive(tty):
            return
        now = time.monotonic()
        with state_lock:
            if is_privileged_shell(command):
                # Root shell: stay red until its session closes.
                shell_pids.add(pid)
                fade_from = None
                flash_until = 0.0
            elif not shell_pids:
                # Single command: brief orange, then fade back to green.
                flash_until = now + CONFIG["flash_seconds"]
                fade_from = COLORS["flash"]
                fade_start = flash_until
        return

    if CLOSE_RE.match(message):
        with state_lock:
            if pid in shell_pids:
                shell_pids.discard(pid)
                if not shell_pids:
                    fade_from = COLORS["elevated"]
                    fade_start = time.monotonic()
                    flash_until = 0.0


def handle_journal_line(line):
    """Sort one line of the follower: sudo message, probe or dropped notice."""
    global probe_token, dropped_until
    if LINE_RE.search(line):
        handle_sudo_line(line)
        return
    match = PROBE_RE.search(line)
    if match:
        with state_lock:
            if match.group(1) == probe_token:
                probe_token = None
        return
    match = DROPPED_RE.search(line)
    if match:
        now = time.monotonic()
        with state_lock:
            is_new = now >= dropped_until
            dropped_until = now + DROPPED_HOLD_SECONDS
        if is_new:
            print("security-kbd-asus: journald is dropping messages from %s; "
                  "sudo events may be missed" % match.group(1), file=sys.stderr, flush=True)


def degraded_reason(now):
    """Why sudo events may be getting lost, or None. Caller holds state_lock."""
    if probe_lost:
        return "journal not readable"
    if now < dropped_until:
        return "journal dropping messages"
    return None


def send_probe(token):
    """Log a probe message through journald's native socket."""
    # Same priority as sudo's own command messages (notice), so a journal that
    # is configured to discard those discards the probe too.
    data = "SYSLOG_IDENTIFIER=%s\nPRIORITY=5\nMESSAGE=%s\n" % (PROBE_ID, token)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1.0)
            sock.sendto(data.encode("ascii"), JOURNAL_SOCKET)
    except OSError:
        pass  # not sent means not read back, which is what gets reported


def check_sudo_events():
    """Send one probe and wait for the follower to read it back."""
    global probe_token, probe_lost
    token = secrets.token_hex(8)
    with state_lock:
        probe_token = token
    deadline = time.monotonic() + PROBE_DEADLINE
    next_send = 0.0
    seen = False
    while not stopping and not seen and time.monotonic() < deadline:
        # Repeated, because the follower may only just be (re)starting.
        if time.monotonic() >= next_send:
            send_probe(token)
            next_send = time.monotonic() + 2.0
        time.sleep(0.1)
        with state_lock:
            seen = probe_token is None
    if stopping:
        return True
    with state_lock:
        changed = probe_lost == seen
        probe_lost = not seen
    if changed and seen:
        print("security-kbd-asus: sudo events are visible again", flush=True)
    elif changed:
        print("security-kbd-asus: cannot read back a test message from the journal; "
              "sudo events may be missed", file=sys.stderr, flush=True)
    return seen


def watch_sudo_events():
    """Never show green while the sudo event stream is broken."""
    while not stopping:
        if check_sudo_events():
            time.sleep(PROBE_SECONDS)
            continue
        # A follower that is stuck does not recover by itself: replace it.
        proc = journal_proc
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass
        time.sleep(2)


def follow_sudo_events():
    global journal_proc
    # "+" is journalctl's OR between groups of matches.
    cmd = ["/usr/bin/journalctl", "-f", "-n", "0", "--no-pager", "-o", "short",
           "SYSLOG_IDENTIFIER=sudo",
           "+", "SYSLOG_IDENTIFIER=" + PROBE_ID, "_UID=0",
           "+", "_TRANSPORT=driver", "MESSAGE_ID=" + JOURNAL_DROPPED_ID]
    while not stopping:
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace",
            )
        except OSError:
            time.sleep(2)
            continue
        journal_proc = proc
        for line in proc.stdout:
            handle_journal_line(line.rstrip("\n"))
        proc.wait()
        journal_proc = None
        if not stopping:
            time.sleep(1)


def follow_lock_state():
    """Poll the desktop lock without blocking the fade loop."""
    global cached_locked
    while not stopping:
        cached_locked = session_locked()
        time.sleep(CONFIG.get("lock_poll_seconds", 1.0))


def follow_other_users():
    """Poll for other logged-in users without blocking the fade loop."""
    global cached_other_user, cached_other_users
    while not stopping:
        active, names = other_users_logged_in()
        cached_other_user = active
        cached_other_users = names
        time.sleep(CONFIG.get("other_user_poll_seconds", 2.0))


def smoothstep(t):
    return t * t * (3.0 - 2.0 * t)


def apply_command(cmd):
    """Apply a control command. Returns response string."""
    global override_rgb, override_until, fade_from, flash_until
    if not cmd:
        return "ERR empty"
    parts = cmd.strip().split()
    op = parts[0].upper()
    now = time.monotonic()
    if op == "STATUS":
        with state_lock:
            st = dict(last_status)
            st["override_active"] = bool(override_until and now < override_until)
            # null = no time limit; JSON has no Infinity.
            st["override_remaining"] = (
                None if override_until == float("inf") else max(0.0, override_until - now))
        return "OK " + json.dumps(st, separators=(",", ":"))
    if op == "RELOAD":
        load_config()
        with state_lock:
            override_rgb = None
            override_until = 0.0
        return "OK reloaded"
    if op == "COLOR" and len(parts) >= 4:
        try:
            rgb = (clamp_byte(parts[1]), clamp_byte(parts[2]), clamp_byte(parts[3]))
            seconds = float(parts[4]) if len(parts) >= 5 else 0.0
        except ValueError:
            return "ERR bad color"
        with state_lock:
            override_rgb = rgb
            override_until = (now + seconds) if seconds > 0 else float("inf")
            fade_from = None
            flash_until = 0.0
        return "OK color %d %d %d" % rgb
    if op == "STATE" and len(parts) >= 2:
        name = parts[1].lower()
        seconds = float(parts[2]) if len(parts) >= 3 else 0.0
        if name not in COLORS:
            return "ERR unknown state"
        rgb = COLORS[name]
        with state_lock:
            override_rgb = rgb
            override_until = (now + seconds) if seconds > 0 else float("inf")
            fade_from = None
            flash_until = 0.0
        return "OK state %s" % name
    return "ERR unknown command"


def handle_control_message(data, addr=None):
    text = data.decode("utf-8", errors="replace").strip()
    resp = apply_command(text)
    if addr:
        print("security-kbd-asus: control %s -> %s" % (addr, resp), flush=True)
    else:
        print("security-kbd-asus: control -> %s" % (resp,), flush=True)
    return resp.encode("utf-8") + b"\n"


def start_udp_server(addr, port):
    def run():
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((addr, port))
        print("security-kbd-asus: UDP control listening on %s:%d" % (addr, port), flush=True)
        while not stopping:
            try:
                data, peer = sock.recvfrom(4096)
            except OSError:
                break
            try:
                resp = handle_control_message(data, peer)
                sock.sendto(resp, peer)
            except Exception as exc:
                print("security-kbd-asus: UDP handler error: %s" % exc, file=sys.stderr)
        sock.close()
    threading.Thread(target=run, daemon=True, name="kbd-udp").start()


def start_tcp_server(addr, port):
    def handle_conn(conn, peer):
        with conn:
            buf = b""
            while not stopping:
                data = conn.recv(4096)
                if not data:
                    break
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    conn.sendall(handle_control_message(line, peer))
            if buf.strip():
                conn.sendall(handle_control_message(buf, peer))

    def run():
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((addr, port))
        sock.listen(16)
        print("security-kbd-asus: TCP control listening on %s:%d" % (addr, port), flush=True)
        while not stopping:
            try:
                conn, peer = sock.accept()
            except OSError:
                break
            threading.Thread(target=handle_conn, args=(conn, peer), daemon=True).start()
        sock.close()
    threading.Thread(target=run, daemon=True, name="kbd-tcp").start()


def start_http_server(addr, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send(self, code, body, content_type="application/json"):
            data = body if isinstance(body, (bytes, bytearray)) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            p = urlparse(self.path)
            if p.path == "/status":
                resp = apply_command("STATUS")
                body = resp[3:] if resp.startswith("OK ") else json.dumps({"error": resp})
                self._send(200, body)
                return
            if p.path == "/color":
                q = parse_qs(p.query)
                try:
                    r = q.get("r", [None])[0]
                    g = q.get("g", [None])[0]
                    b = q.get("b", [None])[0]
                    seconds = q.get("seconds", ["0"])[0]
                    resp = apply_command("COLOR %s %s %s %s" % (r, g, b, seconds))
                except Exception:
                    resp = "ERR bad request"
                self._send(200 if resp.startswith("OK") else 400, json.dumps({"result": resp}) + "\n")
                return
            self._send(404, '{"error":"not found"}\n')

        def do_POST(self):
            p = urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length else b""
            if p.path == "/reload":
                self._send(200, json.dumps({"result": apply_command("RELOAD")}) + "\n")
                return
            if p.path == "/color":
                try:
                    data = {}
                    if raw:
                        try:
                            data = json.loads(raw.decode("utf-8"))
                        except Exception:
                            data = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", errors="replace")).items()}
                    resp = apply_command("COLOR %s %s %s %s" % (data.get("r"), data.get("g"), data.get("b"), data.get("seconds", 0)))
                except Exception:
                    resp = "ERR bad request"
                self._send(200 if resp.startswith("OK") else 400, json.dumps({"result": resp}) + "\n")
                return
            self._send(404, '{"error":"not found"}\n')

    def run():
        server = ThreadingHTTPServer((addr, port), Handler)
        print("security-kbd-asus: HTTP control listening on %s:%d" % (addr, port), flush=True)
        while not stopping:
            server.handle_request()
        server.server_close()
    threading.Thread(target=run, daemon=True, name="kbd-http").start()


def start_control_listener():
    if not CONFIG.get("listen_enabled"):
        return
    proto = CONFIG.get("listen_protocol", "udp")
    addr = CONFIG.get("listen_addr", "127.0.0.1")
    port = int(CONFIG.get("listen_port", 7777))
    if proto == "udp":
        start_udp_server(addr, port)
    elif proto == "tcp":
        start_tcp_server(addr, port)
    elif proto == "http":
        start_http_server(addr, port)
    else:
        print("security-kbd-asus: unknown listen_protocol=%r (expected udp|tcp|http)" % proto, file=sys.stderr)


def main():
    global stopping, flash_until, fade_from, fade_start, override_rgb, override_until, last_status
    load_config()
    last_rgb = None
    stopping = False

    def stop(_signum, _frame):
        global stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    threading.Thread(target=follow_sudo_events, daemon=True).start()
    threading.Thread(target=watch_sudo_events, daemon=True).start()
    threading.Thread(target=follow_lock_state, daemon=True).start()
    threading.Thread(target=follow_other_users, daemon=True).start()
    start_control_listener()

    while not stopping:
        now = time.monotonic()

        with state_lock:
            shell_active = bool(shell_pids)
            fl_until = flash_until
            fd_from = fade_from
            fd_start = fade_start
            ov_rgb = override_rgb
            ov_until = override_until
            degraded = degraded_reason(now)

        if ov_until and now >= ov_until:
            with state_lock:
                override_rgb = None
                override_until = 0.0
            ov_rgb = None
            ov_until = 0.0

        fading = False
        if ov_rgb is not None:
            rgb = ov_rgb
            label = "override"
        elif cached_locked:
            rgb = COLORS["locked"]
            label = "locked"
        elif shell_active:
            rgb = COLORS["elevated"]
            label = "elevated"
        elif now < fl_until:
            rgb = COLORS["flash"]
            label = "flash"
        elif cached_other_user:
            rgb = COLORS["other_user"]
            label = "other_user"
        elif degraded:
            # Instead of fade/normal: green would claim that all is clear.
            rgb = COLORS["degraded"]
            label = "degraded"
        elif fd_from is not None:
            fading = True
            fade_seconds = max(0.001, float(CONFIG.get("fade_seconds", 15.0)))
            t = (now - fd_start) / fade_seconds
            if t <= 0.0:
                rgb = fd_from
                label = "fade"
            elif t >= 1.0:
                rgb = COLORS["normal"]
                label = "normal"
                with state_lock:
                    fade_from = None
                    flash_until = 0.0
            else:
                k = smoothstep(t)
                rgb = tuple(round(a + (b - a) * k)
                            for a, b in zip(fd_from, COLORS["normal"]))
                label = "fade %d%%" % int(t * 100)
        else:
            rgb = COLORS["normal"]
            label = "normal"

        with state_lock:
            last_status = {
                "state": label,
                "rgb": list(rgb),
                "locked": bool(cached_locked),
                "elevated": bool(shell_active),
                "other_user": bool(cached_other_user),
                "other_users": list(cached_other_users),
                "degraded": bool(degraded),
                "degraded_reason": degraded,
                "fade_seconds": CONFIG.get("fade_seconds"),
                "flash_seconds": CONFIG.get("flash_seconds"),
                "poll": CONFIG.get("poll"),
                "listen_enabled": CONFIG.get("listen_enabled"),
                "listen_protocol": CONFIG.get("listen_protocol"),
                "listen_port": CONFIG.get("listen_port"),
                "listen_addr": CONFIG.get("listen_addr"),
            }

        if rgb != last_rgb:
            if write_rgb(rgb):
                print("security-kbd-asus: %s -> %s" % (label, rgb), flush=True)
            last_rgb = rgb

        sleep_for = CONFIG.get("step_seconds", 0.2) if (fading or now < fl_until or ov_rgb is not None) else CONFIG.get("poll", 1.0)
        time.sleep(max(0.05, float(sleep_for)))

    if journal_proc is not None:
        journal_proc.terminate()
    if last_rgb is not None:
        write_rgb(COLORS["normal"])
        print("security-kbd-asus: restored normal color on exit", flush=True)


if __name__ == "__main__":
    main()
