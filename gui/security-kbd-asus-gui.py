#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Security-Kbd-Asus — 100% Vibe Coded project.
"""Friendly GUI for security-kbd-asus.

Edits /etc/security-kbd-asus/kbd-color.conf, restarts the service, and can send
test color commands over the configured protocol/port.

Nothing that can block (authorization prompts, systemctl, network I/O) runs on
the GTK main thread: that work is done in worker threads which hand their
result back with GLib.idle_add. Widgets are only touched from the main thread.
"""
import collections
import ipaddress
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib

CONF = "/etc/security-kbd-asus/kbd-color.conf"
SERVICE = "security-kbd-asus.service"
DEFAULTS = {
    "normal": "1 0 40 220 40 0",
    "elevated": "1 0 220 40 40 0",
    "flash": "1 0 255 150 20 0",
    "locked": "1 0 0 0 0 0",
    "other_user": "1 0 40 120 255 0",
    "stopped": "1 0 255 255 255 0",
    "bios_save": "0",
    "wake_backlight": "0",
    "poll": "1.0",
    "fade_seconds": "15.0",
    "flash_seconds": "1.0",
    "step_seconds": "0.2",
    "lock_poll_seconds": "1.0",
    "other_user_poll_seconds": "2.0",
    "primary_user": "desktopuser",
    "primary_uid": "1000",
    "wayland_display": "wayland-1",
    "display": ":0",
    "omarchy_shell": "",
    "listen_enabled": "0",
    "listen_protocol": "udp",
    "listen_port": "7777",
    "listen_addr": "127.0.0.1",
}

STATE_KEYS = ["normal", "elevated", "flash", "locked", "other_user", "stopped"]
STATE_META = {
    "normal": ("Normal", "When no special security state is active.", "Default: green"),
    "elevated": ("Elevated / sudo shell", "When a root shell started through sudo is open (sudo su, sudo -i, sudo -s, sudo bash, ...).", "Default: red"),
    "flash": ("Sudo command flash", "Brief flash when a single sudo command runs.", "Default: orange"),
    "locked": ("Session locked", "When the desktop/session is locked.", "Default: off/black"),
    "other_user": ("Another user logged in", "When a different user has an active login session on this machine.", "Default: blue"),
    "stopped": ("Daemon stopped", "Color left on the keyboard when the service stops.", "Default: white"),
}

# Check-box options: key -> (label, one-line hint).
FLAG_META = {
    "bios_save": (
        "Save to BIOS on every write",
        "Off (default) = set the color only. On = also save it to the BIOS on every write; "
        "enable only on hardware where set-only writes do not take effect.",
    ),
    "wake_backlight": (
        "Wake the backlight when it is off",
        "On = when a non-black color is written and brightness is 0, raise brightness to 1. "
        "Off (default) = never touch brightness.",
    ),
}

PROTOCOLS = ("udp", "tcp", "http")
TRUE_WORDS = ("1", "true", "yes", "on")
MAX_REPLY_BYTES = 65536

UI_CSS = """
window {
    background-color: #06121a;
    color: #d7eef2;
    font-family: "DejaVu Sans", sans-serif;
    font-size: 13px;
}

.top-rail {
    background-image: linear-gradient(90deg, #35d6e8 0%, #17657a 55%, #ffb454 100%);
}

.voyager-header {
    background-image: linear-gradient(90deg, #071722 0%, #0d2b38 55%, #071722 100%);
    border-bottom: 2px solid #2a7f92;
    padding: 14px;
}

.voyager-title {
    color: #b9f6ff;
    font-size: 26px;
    font-weight: bold;
    letter-spacing: 2px;
}

.voyager-subtitle {
    color: #8fb6c2;
    font-size: 12px;
}

.header-chip {
    background-color: #0a1f2a;
    color: #6fd8e8;
    border: 1px solid #235b6b;
    border-radius: 2px;
    padding: 2px 8px;
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 10px;
}

.telemetry-strip {
    background-color: #0a1d28;
    border-bottom: 1px solid #1f5d6d;
    padding: 8px 14px;
}

.status-led {
    color: #7defff;
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 13px;
    font-weight: bold;
}

.telemetry-text {
    color: #b8d4da;
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 11px;
}

.telemetry-label {
    color: #7fe4f2;
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 11px;
    font-weight: bold;
}

.telemetry-value {
    color: #d8f7ff;
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 11px;
}

.telemetry-header {
    color: #53c6dc;
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 10px;
    font-weight: bold;
}

.warning-text {
    color: #ffc46b;
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 11px;
}

.tech-notebook {
    background-color: #06121a;
}

.tech-notebook > .header {
    background-image: linear-gradient(90deg, #071722 0%, #0d2b38 70%, #071722 100%);
    border-bottom: 1px solid #2a7f92;
    padding: 2px 8px 0 8px;
}

.tech-notebook tab {
    background-color: #0a1d28;
    color: #89a9b3;
    border: 1px solid #235b6b;
    border-radius: 2px 2px 0 0;
    padding: 6px 16px;
}

.tech-notebook tab:checked {
    background-color: #123240;
    color: #7defff;
    border-color: #35d6e8;
}

.tab-label {
    color: #9fd8e2;
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 1px;
}

.tech-notebook tab:checked .tab-label {
    color: #b9f6ff;
}

.content-area {
    background-color: #06121a;
}

.tech-panel {
    background-color: #0a1a24;
    border: 1px solid #24586a;
    border-radius: 3px;
    padding: 12px;
}

.panel-title {
    color: #7defff;
    font-size: 13px;
    font-weight: bold;
    letter-spacing: 1.5px;
}

.panel-subtitle {
    color: #89a9b3;
    font-size: 11px;
}

button, .tech-button {
    background-color: #102b38;
    color: #c8f4ff;
    border: 1px solid #2b7386;
    border-radius: 2px;
    padding: 6px 10px;
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 11px;
}

button:hover {
    background-color: #174253;
    border-color: #59cfe4;
}

button:active {
    background-color: #0d3542;
}

.apply-button, .suggested-action {
    background-color: #165b58;
    color: #eafffb;
    border-color: #4fd6c6;
}

entry, spinbutton, combo {
    background-color: #071b25;
    color: #d8f7ff;
    border: 1px solid #23596b;
    border-radius: 2px;
    padding: 4px 6px;
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 11px;
}

colorbutton {
    border: 1px solid #2b7386;
    border-radius: 2px;
}

checkbutton {
    color: #bfe6ee;
    font-size: 12px;
}

.tech-check {
    color: #9fe9f5;
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 11px;
}

checkbutton:checked {
    color: #7defff;
}

scrollbar, scrollbar trough {
    background-color: #06121a;
    border: none;
}

scrollbar slider {
    background-color: #225665;
    border-radius: 4px;
    min-width: 8px;
}

.command-bar {
    background-image: linear-gradient(90deg, #071722 0%, #0d2b38 60%, #071722 100%);
    border-top: 2px solid #2a7f92;
    padding: 10px 14px;
}

.command-message {
    color: #9fd8e2;
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 11px;
}

.attribution {
    color: #4f9dab;
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 10px;
}
"""



def install_css():
    provider = Gtk.CssProvider()
    provider.load_from_data(UI_CSS.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def add_class(widget, *classes):
    ctx = widget.get_style_context()
    for name in classes:
        ctx.add_class(name)
    return widget


# --------------------------------------------------------------------------
# Config file helpers (pure: no GTK, no I/O except read_conf_file)
# --------------------------------------------------------------------------

def parse_conf(text):
    data = dict(DEFAULTS)
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k:
            data[k] = v.strip()
    return data


def read_conf_file(path=CONF):
    """Return (data, None) or (None, error text). Never raises.

    Decoded exactly like the daemon reads it (BOM skipped, bad bytes
    replaced), so a file the daemon accepts is never shown, and then saved,
    as the defaults.
    """
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            return parse_conf(f.read()), None
    except Exception as exc:
        return None, str(exc) or exc.__class__.__name__


def safe_float(value, default, lo=None, hi=None):
    """float(value), or `default` when value is not a finite number.

    The result is clamped to [lo, hi] (the daemon clamps the same way). Never
    raises for a bad `value`, whatever its type.
    """
    try:
        result = float(str(value).strip())
        if not math.isfinite(result):
            raise ValueError("not a finite number")
    except (TypeError, ValueError, OverflowError):
        result = float(default)
    if lo is not None:
        result = max(float(lo), result)
    if hi is not None:
        result = min(float(hi), result)
    return result


def safe_int(value, default, lo=None, hi=None):
    """int(float(value)), or `default` when value is not a finite number."""
    try:
        number = float(str(value).strip())
        if not math.isfinite(number):
            raise ValueError("not a finite number")
        result = int(number)
    except (TypeError, ValueError, OverflowError):
        result = int(float(default))
    if lo is not None:
        result = max(int(lo), result)
    if hi is not None:
        result = min(int(hi), result)
    return result


def conf_float(data, key, lo=None, hi=None):
    """Numeric config value for `key`, falling back to that key's default."""
    return safe_float(data.get(key), DEFAULTS[key], lo, hi)


def conf_int(data, key, lo=None, hi=None):
    """Integer config value for `key`, falling back to that key's default."""
    return safe_int(data.get(key), DEFAULTS[key], lo, hi)


def conf_bool(data, key):
    return str(data.get(key, DEFAULTS.get(key, "0"))).strip().lower() in TRUE_WORDS


def format_number(value):
    """Spin-button value as written to the config file (max 2 decimals)."""
    return ("%.2f" % value).rstrip("0").rstrip(".")


def parse_rgb_field(value, fallback):
    """R, G, B out of a 6-field 'cmd mode R G B speed' value (else fallback)."""
    for candidate in (value, fallback):
        try:
            parts = [int(x) for x in str(candidate).split()]
        except (TypeError, ValueError):
            continue
        if len(parts) == 6:
            return tuple(max(0, min(255, p)) for p in parts[2:5])
    return (0, 0, 0)


def rgb_to_field(r, g, b):
    return "1 0 %d %d %d 0" % (int(r), int(g), int(b))


def format_conf(data):
    order = [
        "normal", "elevated", "flash", "locked", "other_user", "stopped",
        "bios_save", "wake_backlight",
        "poll", "fade_seconds", "flash_seconds", "step_seconds", "lock_poll_seconds", "other_user_poll_seconds",
        "primary_user", "primary_uid", "wayland_display", "display", "omarchy_shell",
        "listen_enabled", "listen_protocol", "listen_port", "listen_addr",
    ]
    lines = [
        "# Security-Kbd-Asus keyboard security color indicator configuration",
        "#",
        "# Color format: cmd mode red green blue speed",
        "#   Only red, green and blue are used. cmd, mode and speed are accepted and",
        "#   ignored (a static color is always written).",
        "# States: normal elevated flash locked other_user stopped",
        "#   stopped=1 0 255 255 255 0   color written when the daemon exits. Default white:",
        "#                               deliberately not the green 'normal' color, so a",
        "#                               stopped daemon never looks like 'all clear'.",
        "# Priority (highest first): locked, elevated, flash, other_user, manual override,",
        "#   fade, normal. A manual override (COLOR/STATE) never hides a real security state.",
        "#",
        "# Hardware behavior:",
        "#   bios_save=0        0 = write with sysfs cmd 0 (set only, default).",
        "#                      1 = write with cmd 1 (save to BIOS on every write), for",
        "#                      hardware where set-only writes do not take effect.",
        "#   wake_backlight=0   1 = when writing a non-black color and brightness is 0,",
        "#                      raise brightness to 1. 0 (default) = never touch brightness.",
        "#",
        "# Timings are in seconds.",
        "#",
        "# Network control (optional, for GUI/integrations):",
        "#   listen_enabled=1|0",
        "#   listen_protocol=udp|tcp|http",
        "#   listen_port=7777",
        "#   listen_addr=127.0.0.1   (recommended: the control port is not authenticated)",
        "# Commands: COLOR R G B [seconds] | STATE <state> [seconds] | CLEAR | STATUS | RELOAD",
        "#   seconds: optional, 0..86400. 0 or omitted = until CLEAR, RELOAD or a restart.",
        "# Desktop identity used for Omarchy lock checks (adjust if needed):",
        "#   primary_user=desktopuser",
        "#   primary_uid=1000",
        "#   wayland_display=wayland-1",
        "#   display=:0",
        "#   omarchy_shell=          optional explicit path to the omarchy-shell binary; empty = auto-detect",
        "",
    ]

    def one_line(value):
        # A value can never be allowed to start a new config line.
        return " ".join(str(value).replace("\r", "\n").split("\n")).strip()

    seen = set()
    for k in order:
        if k in data:
            lines.append(f"{k}={one_line(data[k])}")
            seen.add(k)
    for k, v in data.items():
        if k not in seen:
            lines.append(f"{one_line(k)}={one_line(v)}")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# Privileged save (decision logic is pure and takes an injectable runner)
# --------------------------------------------------------------------------

PrivResult = collections.namedtuple("PrivResult", "status detail method")
PRIV_OK = "ok"
PRIV_CANCELLED = "cancelled"
PRIV_ERROR = "error"

INSTALL_AND_RESTART = 'install -m 0644 -o root -g root -- "$1" "$2" && systemctl restart "$3"'

# pkexec exit status 127 covers "not authorized" as well as "nobody could be
# asked". Only the second kind may fall through to sudo: pkexec says so with
# one of the messages below, or fails the authorization check with a D-Bus
# error meaning that the polkit service itself is not there.
#
# Without a registered polkit agent pkexec first tries its own textual agent
# on the controlling terminal. A program started from a desktop launcher has
# no such terminal, so pkexec gives up with "Error creating textual
# authentication agent" (or "Error registering local authentication agent")
# before it could ever print "No authentication agent found". In all of these
# cases nobody was asked, so nobody declined.
PKEXEC_NO_AGENT_MARKERS = (
    "no authentication agent",
    "error getting authority",
    "error creating textual authentication agent",
    "error registering local authentication agent",
)
PKEXEC_CHECK_FAILED = "error checking for authorization"
PKEXEC_NO_AUTHORITY_ERRORS = (
    "org.freedesktop.dbus.error.serviceunknown",
    "org.freedesktop.dbus.error.namehasnoowner",
    "org.freedesktop.dbus.error.spawn.",
)


def build_privileged_argv(tmp_path, apply, conf=CONF, service=SERVICE):
    """Root command that installs tmp_path as the config (and restarts)."""
    if apply:
        return ["sh", "-c", INSTALL_AND_RESTART, "sh", tmp_path, conf, service]
    return ["install", "-m", "0644", "-o", "root", "-g", "root", "--", tmp_path, conf]


def interpret_pkexec(returncode, stderr=""):
    """Classify a pkexec result: 'ok', 'cancelled', 'fallback' or 'error'.

    0   -> the command ran and succeeded.
    126 -> the user dismissed the authentication prompt.
    127 -> authorization failed, or (only then is sudo worth trying) there is
           no polkit authentication agent / authority to ask.
    """
    if returncode == 0:
        return PRIV_OK
    if returncode == 126:
        return PRIV_CANCELLED
    if returncode == 127:
        text = (stderr or "").lower()
        if any(marker in text for marker in PKEXEC_NO_AGENT_MARKERS):
            return "fallback"
        if PKEXEC_CHECK_FAILED in text and any(name in text for name in PKEXEC_NO_AUTHORITY_ERRORS):
            return "fallback"
    return PRIV_ERROR


def sudo_refused(stderr):
    """True when sudo itself declined to run the command (e.g. it needs a
    password under -n), as opposed to the command running and failing.
    sudo prefixes its own messages with its program name in every locale."""
    for line in (stderr or "").splitlines():
        if line.strip().lower().startswith(("sudo:", "sudo-rs:")):
            return True
    return False


def _failure_detail(returncode, stdout, stderr):
    text = (stderr or stdout or "").strip()
    if not text:
        return "exit status %s" % returncode
    return text[-800:]


def _run_capture(cmd):
    # errors="replace": odd bytes in a tool's output must never turn a command
    # that ran into an exception.
    proc = subprocess.run(cmd, text=True, errors="replace", capture_output=True)
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _stdin_is_tty():
    try:
        return bool(sys.stdin is not None and sys.stdin.isatty())
    except Exception:
        return False


def run_privileged(argv, runner=None, which=None, stdin_isatty=None):
    """Run argv as root with exactly one authorization attempt.

    runner(cmd) -> (returncode, stdout, stderr). Returns a PrivResult.

    pkexec, when installed, is asked first and its answer is final, unless it
    reports that there is no polkit agent/authority to ask. In that case, or
    without pkexec, `sudo -n` is tried (never prompts), then plain `sudo`, but
    only with a terminal to prompt on and only if sudo -n itself refused.
    Nothing is retried after the user declined or failed to authenticate.
    """
    runner = runner or _run_capture
    which = which or shutil.which
    if stdin_isatty is None:
        stdin_isatty = _stdin_is_tty()
    argv = list(argv)
    notes = []

    if which("pkexec"):
        try:
            rc, out, err = runner(["pkexec"] + argv)
        except OSError as exc:
            notes.append("pkexec could not be started (%s)." % exc)
        else:
            verdict = interpret_pkexec(rc, err)
            if verdict == PRIV_OK:
                return PrivResult(PRIV_OK, "", "pkexec")
            if verdict == PRIV_CANCELLED:
                return PrivResult(PRIV_CANCELLED, "Authorization was dismissed.", "pkexec")
            if verdict == PRIV_ERROR:
                return PrivResult(PRIV_ERROR, _failure_detail(rc, out, err), "pkexec")
            notes.append("No polkit authentication agent is available.")

    if not which("sudo"):
        notes.append("sudo is not installed." if notes else "Neither pkexec nor sudo is installed.")
        return PrivResult(PRIV_ERROR, " ".join(notes), "")

    try:
        rc, out, err = runner(["sudo", "-n"] + argv)
    except OSError as exc:
        notes.append("sudo could not be started (%s)." % exc)
        return PrivResult(PRIV_ERROR, " ".join(notes), "sudo")
    if rc == 0:
        return PrivResult(PRIV_OK, "", "sudo")
    if not sudo_refused(err):
        # sudo ran the command and the command failed: asking again is pointless.
        return PrivResult(PRIV_ERROR, _failure_detail(rc, out, err), "sudo")
    if not stdin_isatty:
        notes.append("sudo needs a password and there is no terminal to ask on (%s)."
                     % _failure_detail(rc, out, err))
        notes.append("Start a polkit authentication agent, or run this program from a terminal.")
        return PrivResult(PRIV_ERROR, " ".join(notes), "sudo")

    try:
        rc, out, err = runner(["sudo"] + argv)
    except OSError as exc:
        return PrivResult(PRIV_ERROR, "sudo could not be started (%s)." % exc, "sudo")
    if rc == 0:
        return PrivResult(PRIV_OK, "", "sudo")
    return PrivResult(PRIV_ERROR, _failure_detail(rc, out, err), "sudo")


def privileged_save(content, apply, run=None, conf=CONF, service=SERVICE):
    """Write `content` to the config file as root (and restart when `apply`).

    The text goes to a private temp file (0600) which one root command then
    installs, so a single authorization covers the whole action. The temp
    file is always removed. Blocks: call it from a worker thread.
    """
    fd, tmp = tempfile.mkstemp(prefix="security-kbd-asus-", suffix=".conf")
    try:
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            f = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        except Exception:
            os.close(fd)
            raise
        with f:
            f.write(content)
        return (run or run_privileged)(build_privileged_argv(tmp, apply, conf, service))
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


# --------------------------------------------------------------------------
# Talking to the daemon (all blocking: call from worker threads)
# --------------------------------------------------------------------------

Target = collections.namedtuple("Target", "addr port proto enabled")


def saved_target(data):
    """Where the daemon listens according to a config dict. Never raises."""
    addr = str(data.get("listen_addr") or "").strip() or DEFAULTS["listen_addr"]
    proto = str(data.get("listen_protocol") or DEFAULTS["listen_protocol"]).strip().lower()
    return Target(addr, conf_int(data, "listen_port", 1, 65535), proto, conf_bool(data, "listen_enabled"))


def connect_host(addr):
    """Host to contact for a daemon that listens on `addr`.

    A wildcard listen address is not a destination: 0.0.0.0 (or an empty
    value) is contacted as 127.0.0.1 and :: as ::1. Brackets around an IPv6
    literal are removed.
    """
    host = str(addr or "").strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1].strip()
    if host in ("", "*"):
        return "127.0.0.1"
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return host  # a host name
    if ip.is_unspecified:
        return "::1" if ip.version == 6 else "127.0.0.1"
    return host


def _url_form(host):
    if ":" in host:
        return "[" + host.replace("%", "%25") + "]"
    return host


def url_host(addr):
    """connect_host(addr) in URL form: IPv6 literals are wrapped in brackets."""
    return _url_form(connect_host(addr))


def http_host_is_accepted(host):
    """True when the daemon accepts `host` in a Host header: its HTTP listener
    answers 403 to every Host that is not an IP literal or 'localhost'."""
    if host.lower() == "localhost":
        return True
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return True


def resolve_host(host, port, getaddrinfo=None):
    """First address `host` resolves to, or None when it does not resolve.

    IPv4 is asked for first: that is what the daemon binds when its
    listen_addr is a host name. Blocking (name lookup).
    """
    getaddrinfo = getaddrinfo or socket.getaddrinfo
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            infos = getaddrinfo(host, port, family, socket.SOCK_STREAM)
        except (OSError, ValueError):  # ValueError: a name IDNA cannot encode
            continue
        for info in infos:
            return str(info[4][0])
    return None


def http_base_url(addr, port, resolve=None):
    """Base URL of the daemon's HTTP listener.

    urllib copies the URL's host into the Host header, and the daemon refuses
    host names other than 'localhost' there. A listen address that is such a
    name is therefore resolved here and contacted by address; if it does not
    resolve the name is kept, and the request then fails with the resolver's
    own message. IP literals and 'localhost' are never looked up.
    resolve(host, port) -> address or None. May block: worker threads only.
    """
    port = int(port)
    host = connect_host(addr)
    if not http_host_is_accepted(host):
        host = (resolve or resolve_host)(host, port) or host
    return "http://%s:%d" % (_url_form(host), port)


def _json_seconds(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("bad duration: %s" % text)
    return int(value) if value == int(value) else value


def build_http_request(cmd):
    """Translate a line command into (method, path, json_body_or_None)."""
    parts = str(cmd).split()
    op = parts[0].upper() if parts else ""
    if op == "STATUS" and len(parts) == 1:
        return "GET", "/status", None
    if op == "CLEAR" and len(parts) == 1:
        return "POST", "/clear", None
    if op == "RELOAD" and len(parts) == 1:
        return "POST", "/reload", None
    if op == "COLOR" and len(parts) in (4, 5):
        body = {"r": int(parts[1]), "g": int(parts[2]), "b": int(parts[3])}
        if len(parts) == 5:
            body["seconds"] = _json_seconds(parts[4])
        return "POST", "/color", body
    if op == "STATE" and len(parts) in (2, 3):
        body = {"name": parts[1].lower()}
        if len(parts) == 3:
            body["seconds"] = _json_seconds(parts[2])
        return "POST", "/state", body
    raise ValueError("Unsupported HTTP command: %s" % (str(cmd).strip() or "(empty)"))


def _decode(raw):
    return raw.decode("utf-8", errors="replace").strip()


def http_request(method, url, body=None, timeout=2.0):
    """Return (status, body text). HTTP error statuses are returned, with the
    body the daemon sent, instead of being raised. Every POST carries
    Content-Type: application/json. Proxy settings are ignored: the daemon is
    always contacted directly."""
    method = method.upper()
    headers = {"Accept": "application/json"}
    data = None
    if method == "POST":
        data = b"" if body is None else json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, _decode(resp.read(MAX_REPLY_BYTES))
    except urllib.error.HTTPError as exc:
        try:
            text = _decode(exc.read(MAX_REPLY_BYTES))
        except Exception:
            text = ""
        finally:
            exc.close()
        return exc.code, text or str(exc.reason)


def _family(host):
    return socket.AF_INET6 if ":" in host else socket.AF_INET


def send_udp(host, port, cmd, timeout=1.5):
    s = socket.socket(_family(host), socket.SOCK_DGRAM)
    try:
        s.settimeout(timeout)
        s.connect((host, port))
        s.send((cmd + "\n").encode("utf-8"))
        return _decode(s.recv(MAX_REPLY_BYTES))
    finally:
        s.close()


def send_tcp(host, port, cmd, timeout=1.5):
    s = socket.create_connection((host, port), timeout=timeout)
    try:
        s.sendall((cmd + "\n").encode("utf-8"))
        data = b""
        while b"\n" not in data and len(data) < MAX_REPLY_BYTES:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        return _decode(data.split(b"\n", 1)[0])
    finally:
        s.close()


def send_control_command(proto, addr, port, cmd):
    """Send one control command. Returns (ok, reply text)."""
    host = connect_host(addr)
    if proto == "udp":
        return True, send_udp(host, port, cmd)
    if proto == "tcp":
        return True, send_tcp(host, port, cmd)
    if proto == "http":
        method, path, body = build_http_request(cmd)
        status, text = http_request(method, http_base_url(addr, port) + path, body)
        if 200 <= status < 300:
            return True, text
        return False, "HTTP %d: %s" % (status, text)
    raise ValueError("unknown listen_protocol %r in the saved configuration (expected udp, tcp or http)" % proto)


def run_cmd(args, **kw):
    return subprocess.run(args, text=True, errors="replace", capture_output=True, **kw)


def gather_status(target, run=None, http=None):
    """Service state plus, for an enabled HTTP listener, the daemon's /status."""
    run = run or run_cmd
    http = http or http_request
    active = run(["systemctl", "is-active", SERVICE], timeout=5).stdout.strip() or "unknown"
    show = run(["systemctl", "show", SERVICE, "--property=ActiveState,SubState,MainPID,ExecMainStatus", "--no-pager"],
               timeout=5).stdout.strip()
    show = "  ".join([x for x in show.splitlines() if x])
    telemetry = None
    if target.enabled and target.proto == "http":
        try:
            status, text = http("GET", http_base_url(target.addr, target.port) + "/status", None, 1.0)
            # Only the daemon's status object is telemetry; anything else that
            # happens to answer on that port is not shown.
            if status == 200 and isinstance(json.loads(text), dict):
                telemetry = text
        except Exception:
            telemetry = None
    return {"active": active, "show": show, "telemetry": telemetry}


class KbdColorGui(Gtk.Window):
    def __init__(self):
        super().__init__(title="Security-Kbd-Asus")
        self.set_default_size(980, 820)
        self.set_border_width(0)

        self._conf_error = None
        self._busy = False             # a privileged save/apply is running
        self._status_inflight = False  # a status refresh worker is running
        self._status_again = False     # a refresh was requested meanwhile

        # self.data is the SAVED configuration: what is on disk and therefore
        # what the daemon runs with. Widgets may hold unsaved edits.
        self.data = self.load_conf()
        self.color_buttons = {}
        self.color_labels = {}
        self.spin_buttons = {}
        self.text_entries = {}
        self.check_buttons = {}

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(root)

        top_rail = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        add_class(top_rail, "top-rail")
        top_rail.set_size_request(-1, 3)
        root.pack_start(top_rail, False, False, 0)

        header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        add_class(header, "voyager-header")
        root.pack_start(header, False, False, 0)

        title = add_class(Gtk.Label(xalign=0), "voyager-title")
        title.set_markup("SECURITY-KBD-ASUS")
        header.pack_start(title, False, False, 0)
        subtitle = add_class(Gtk.Label(xalign=0), "voyager-subtitle")
        subtitle.set_line_wrap(True)
        subtitle.set_text("Tactical keyboard backlight control // security telemetry, session state, and local uplink configuration.")
        header.pack_start(subtitle, False, False, 0)

        header_meta = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header.pack_start(header_meta, False, False, 0)
        for chip_text in ("SECURITY RGB", "LOCAL UPLINK", "VIBE CODED // GPL-3.0+"):
            chip = add_class(Gtk.Label(label=chip_text), "header-chip")
            header_meta.pack_start(chip, False, False, 0)

        # top telemetry strip
        status_strip = add_class(
            Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10),
            "telemetry-strip",
        )
        root.pack_start(status_strip, False, False, 0)
        self.service_badge = add_class(Gtk.Label(xalign=0), "status-led")
        status_strip.pack_start(self.service_badge, False, False, 0)
        self.live_status = add_class(Gtk.Label(xalign=0), "telemetry-text")
        self.live_status.set_line_wrap(True)
        status_strip.pack_start(self.live_status, True, True, 0)
        refresh_btn = add_class(Gtk.Button(label="Refresh status"), "tech-button")
        refresh_btn.connect("clicked", lambda *_: self.refresh_status(force=True))
        status_strip.pack_end(refresh_btn, False, False, 0)

        notebook = add_class(Gtk.Notebook(), "tech-notebook")
        notebook.set_scrollable(True)
        notebook.set_tab_pos(Gtk.PositionType.TOP)
        root.pack_start(notebook, True, True, 0)

        def add_page(title, sections):
            scroller = Gtk.ScrolledWindow()
            scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            content = add_class(
                Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14),
                "content-area",
            )
            content.set_border_width(16)
            scroller.add(content)
            for section in sections:
                content.pack_start(section(), False, False, 0)
            label = add_class(Gtk.Label(label=title), "tab-label")
            notebook.append_page(scroller, label)

        add_page(
            "CONFIGURATION",
            [
                self.section_colors,
                self.section_hardware,
                self.section_timing,
                self.section_environment,
                self.section_network,
            ],
        )
        add_page("DIAGNOSTICS", [self.section_test])
        add_page("REFERENCE", [self.section_help])

        # bottom command bar
        action = add_class(
            Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8),
            "command-bar",
        )
        root.pack_end(action, False, False, 0)

        self.msg = add_class(Gtk.Label(xalign=0), "command-message")
        self.msg.set_line_wrap(True)
        self.msg.set_selectable(True)
        action.pack_start(self.msg, True, True, 0)

        attribution = add_class(Gtk.Label(label="100% VIBE CODED"), "attribution")
        action.pack_end(attribution, False, False, 0)

        self.btn_reload = add_class(Gtk.Button(label="Reload"), "tech-button")
        self.btn_reload.set_tooltip_text("Reload values from /etc/security-kbd-asus/kbd-color.conf")
        self.btn_reload.connect("clicked", self.on_reload)
        action.pack_end(self.btn_reload, False, False, 0)

        self.btn_save = add_class(Gtk.Button(label="Save"), "tech-button")
        self.btn_save.set_tooltip_text("Save config to disk (does not restart the service)")
        self.btn_save.connect("clicked", self.on_save)
        action.pack_end(self.btn_save, False, False, 0)

        # A plain button label is not markup and has no mnemonic: "&" is literal.
        self.btn_apply = add_class(Gtk.Button(label="Save & Apply"), "tech-button", "apply-button")
        self.btn_apply.set_tooltip_text("Save config and restart the background service so changes take effect now")
        self.btn_apply.connect("clicked", self.on_apply)
        action.pack_end(self.btn_apply, False, False, 0)

        if self._conf_error:
            self.set_status(f"Could not read {CONF} ({self._conf_error}). Showing defaults.")

        self.refresh_status()
        GLib.timeout_add_seconds(2, self._status_tick)

    def load_conf(self):
        data, err = read_conf_file()
        self._conf_error = err
        return data if data is not None else dict(DEFAULTS)

    def _frame(self, title_text, subtitle_text=None):
        frame = add_class(Gtk.Frame(), "tech-panel")
        frame.set_shadow_type(Gtk.ShadowType.ETCHED_IN)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        outer.set_border_width(4)
        frame.add(outer)
        title = add_class(Gtk.Label(xalign=0), "panel-title")
        title.set_text(title_text.upper())
        outer.pack_start(title, False, False, 0)
        if subtitle_text:
            sub = add_class(Gtk.Label(xalign=0), "panel-subtitle")
            sub.set_line_wrap(True)
            sub.set_text(subtitle_text)
            outer.pack_start(sub, False, False, 0)
        return frame, outer

    def section_colors(self):
        frame, box = self._frame("State Color Matrix", "Assign the backlight color for each security state. The daemon selects the highest-priority active state.")
        grid = Gtk.Grid(column_spacing=12, row_spacing=10)
        box.pack_start(grid, False, False, 0)

        hdr_state = add_class(Gtk.Label(xalign=0), "telemetry-header")
        hdr_state.set_text("STATE")
        hdr_color = add_class(Gtk.Label(xalign=0), "telemetry-header")
        hdr_color.set_text("COLOR")
        hdr_desc = add_class(Gtk.Label(xalign=0), "telemetry-header")
        hdr_desc.set_text("WHEN IT IS USED")
        grid.attach(hdr_state, 0, 0, 1, 1)
        grid.attach(hdr_color, 1, 0, 1, 1)
        grid.attach(hdr_desc, 2, 0, 1, 1)

        for i, key in enumerate(STATE_KEYS, start=1):
            name, desc, hint = STATE_META[key]
            name_lbl = add_class(Gtk.Label(xalign=0), "telemetry-label")
            name_lbl.set_markup(f"<b>{GLib.markup_escape_text(name)}</b>")
            grid.attach(name_lbl, 0, i, 1, 1)

            btn = Gtk.ColorButton()
            btn.set_title(f"Choose color for: {name}")
            btn.set_use_alpha(False)
            r, g, b = parse_rgb_field(self.data.get(key, DEFAULTS[key]), DEFAULTS[key])
            btn.set_rgba(self._rgba(r, g, b))
            self.color_buttons[key] = btn
            color_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            color_box.pack_start(btn, False, False, 0)
            rgb_lbl = add_class(Gtk.Label(xalign=0), "telemetry-value")
            rgb_lbl.set_markup(f"<small><tt>{r}, {g}, {b}</tt></small>")
            color_box.pack_start(rgb_lbl, False, False, 0)
            self.color_labels[key] = rgb_lbl
            btn.connect("color-set", self._on_color_changed, rgb_lbl)
            grid.attach(color_box, 1, i, 1, 1)

            desc_lbl = add_class(Gtk.Label(xalign=0), "telemetry-text")
            desc_lbl.set_line_wrap(True)
            desc_lbl.set_markup(f"{GLib.markup_escape_text(desc)}\n<small><span foreground='#89a9b3'>{GLib.markup_escape_text(hint)}</span></small>")
            grid.attach(desc_lbl, 2, i, 1, 1)

        return frame

    def _on_color_changed(self, btn, rgb_lbl):
        r, g, b = self._rgb_from_button(btn)
        rgb_lbl.set_markup(f"<small><tt>{r}, {g}, {b}</tt></small>")

    def section_hardware(self):
        frame, box = self._frame("Keyboard Hardware", "How colors are written to the keyboard. Leave both off unless your keyboard needs them.")
        grid = Gtk.Grid(column_spacing=12, row_spacing=10)
        box.pack_start(grid, False, False, 0)
        for i, (key, (label, tip)) in enumerate(FLAG_META.items()):
            check = add_class(Gtk.CheckButton(label=label), "tech-check")
            check.set_active(conf_bool(self.data, key))
            check.set_tooltip_text(tip)
            self.check_buttons[key] = check
            grid.attach(check, 0, i, 1, 1)
            grid.attach(self._hint(tip), 1, i, 1, 1)
        return frame

    def section_timing(self):
        frame, box = self._frame("Timing & Response", "Control how quickly the indicator reacts and how transitions behave. Defaults are safe.")
        grid = Gtk.Grid(column_spacing=12, row_spacing=10)
        box.pack_start(grid, False, False, 0)

        rows = [
            ("poll", "Idle check interval", 0.2, 60.0, 0.1, "How often to update when nothing is animating. Lower = more responsive, slightly more CPU."),
            ("fade_seconds", "Fade back duration", 0.0, 300.0, 0.5, "How long the color fades back to normal after elevation/flash ends."),
            ("flash_seconds", "Sudo flash duration", 0.0, 60.0, 0.1, "How long the keyboard stays in the flash color after a single sudo command."),
            ("step_seconds", "Animation smoothness", 0.02, 5.0, 0.01, "Update interval during fades/flashes. Smaller values look smoother."),
            ("lock_poll_seconds", "Lock check interval", 0.2, 60.0, 0.1, "How often to check whether the desktop session is locked."),
            ("other_user_poll_seconds", "Other-user check interval", 0.5, 120.0, 0.5, "How often to check if another user is logged in."),
        ]
        for i, (key, label, lo, hi, step, tip) in enumerate(rows):
            lbl = add_class(Gtk.Label(xalign=0), "telemetry-label")
            lbl.set_markup(f"<b>{GLib.markup_escape_text(label)}</b>")
            grid.attach(lbl, 0, i, 1, 1)
            adj = Gtk.Adjustment(value=conf_float(self.data, key, lo, hi), lower=lo, upper=hi, step_increment=step, page_increment=step * 10)
            spin = Gtk.SpinButton(adjustment=adj, digits=2, climb_rate=step)
            spin.set_tooltip_text(tip)
            spin.set_hexpand(False)
            self.spin_buttons[key] = spin
            grid.attach(spin, 1, i, 1, 1)
            help_lbl = add_class(Gtk.Label(xalign=0), "telemetry-text")
            help_lbl.set_line_wrap(True)
            help_lbl.set_markup(f"<small><span foreground='#89a9b3'>{GLib.markup_escape_text(tip)}</span></small>")
            grid.attach(help_lbl, 2, i, 1, 1)
        return frame

    def section_environment(self):
        frame, box = self._frame("Desktop Identity", "Used for Omarchy lock checks. Defaults work on the machine where this was installed; change only if your desktop session differs.")
        grid = Gtk.Grid(column_spacing=12, row_spacing=10)
        box.pack_start(grid, False, False, 0)

        rows = [
            ("primary_user", "Primary user", "Username of the logged-in desktop user (e.g. alex)."),
            ("primary_uid", "Primary UID", "Numeric UID of that user (usually 1000)."),
            ("wayland_display", "Wayland display", "Usually wayland-1."),
            ("display", "X display", "Usually :0."),
            ("omarchy_shell", "Omarchy shell path", "Optional explicit path to the omarchy-shell binary. Leave empty to auto-detect."),
        ]
        for i, (key, label, tip) in enumerate(rows):
            grid.attach(self._label(label, True), 0, i, 1, 1)
            entry = Gtk.Entry()
            entry.set_text(str(self.data.get(key, DEFAULTS.get(key, ""))))
            entry.set_tooltip_text(tip)
            if not DEFAULTS.get(key):
                entry.set_placeholder_text("auto-detect")
            self.text_entries[key] = entry
            grid.attach(entry, 1, i, 1, 1)
            grid.attach(self._hint(tip), 2, i, 1, 1)
        return frame

    def section_network(self):
        frame, box = self._frame("Network Uplink (Optional)", "Lets local tools change keyboard color over a port. Leave disabled unless you need it.")
        grid = Gtk.Grid(column_spacing=12, row_spacing=10)
        box.pack_start(grid, False, False, 0)

        self.listen_enabled = add_class(
            Gtk.CheckButton(label="Enable network control listener"), "tech-check"
        )
        self.listen_enabled.set_active(conf_bool(self.data, "listen_enabled"))
        self.listen_enabled.set_tooltip_text("When enabled, the daemon listens for simple color commands on the address/port below.")
        grid.attach(self.listen_enabled, 0, 0, 3, 1)

        grid.attach(self._label("Protocol", True), 0, 1, 1, 1)
        self.proto_combo = Gtk.ComboBoxText()
        for p in PROTOCOLS:
            self.proto_combo.append(p, p.upper())
        cur_proto = str(self.data.get("listen_protocol", "udp")).lower()
        if cur_proto not in PROTOCOLS:
            cur_proto = "udp"
        self.proto_combo.set_active_id(cur_proto)
        grid.attach(self.proto_combo, 1, 1, 1, 1)
        grid.attach(self._hint("UDP = simple/fire-and-forget. TCP = reliable line commands. HTTP = easy for scripts/curl."), 2, 1, 1, 1)

        grid.attach(self._label("Listen address", True), 0, 2, 1, 1)
        self.addr_entry = Gtk.Entry()
        self.addr_entry.set_text(str(self.data.get("listen_addr", "127.0.0.1")))
        self.addr_entry.set_placeholder_text("127.0.0.1")
        grid.attach(self.addr_entry, 1, 2, 1, 1)
        grid.attach(self._hint("Use 127.0.0.1 for local-only (recommended). Use 0.0.0.0 only if you understand the risk."), 2, 2, 1, 1)

        grid.attach(self._label("Port", True), 0, 3, 1, 1)
        port_adj = Gtk.Adjustment(value=conf_int(self.data, "listen_port", 1, 65535), lower=1, upper=65535, step_increment=1, page_increment=100)
        self.port_spin = Gtk.SpinButton(adjustment=port_adj, digits=0)
        grid.attach(self.port_spin, 1, 3, 1, 1)
        grid.attach(self._hint("Port number the daemon listens on (1-65535)."), 2, 3, 1, 1)

        def tt(text):
            # Escaped here, so the commands below are written as plain text.
            return "<tt>%s</tt>" % GLib.markup_escape_text(text)

        base = "http://127.0.0.1:7777"
        json_post = "curl -X POST -H 'Content-Type: application/json' -d "
        examples = add_class(Gtk.Label(xalign=0), "telemetry-text")
        examples.set_selectable(True)
        examples.set_line_wrap(True)
        examples.set_markup(
            "<small><b>Examples</b>\n"
            + tt("UDP/TCP:") + " " + tt("COLOR 255 0 128 5") + "  (set RGB for 5 seconds)\n"
            + tt("UDP/TCP:") + " " + tt("STATE other_user 10") + " | " + tt("CLEAR") + " | " + tt("STATUS") + " | " + tt("RELOAD") + "\n"
            + tt("HTTP:") + " " + tt("curl '%s/status'" % base) + "\n"
            + tt("HTTP:") + " " + tt(json_post + "'{\"r\":40,\"g\":120,\"b\":255,\"seconds\":5}' '%s/color'" % base) + "\n"
            + tt("HTTP:") + " " + tt(json_post + "'{\"name\":\"other_user\",\"seconds\":10}' '%s/state'" % base) + "\n"
            + tt("HTTP:") + " " + tt("curl -X POST '%s/clear'" % base) + " | " + tt("curl -X POST '%s/reload'" % base)
            + "</small>"
        )
        box.pack_start(examples, False, False, 0)

        sec = add_class(Gtk.Label(xalign=0), "warning-text")
        sec.set_line_wrap(True)
        sec.set_markup("<small><span foreground='#ffb454'><b>Security note:</b></span> This only controls keyboard LED color, but any network listener is an exposure. Keep it local (<tt>127.0.0.1</tt>) unless you really need remote access.</small>")
        box.pack_start(sec, False, False, 0)
        return frame

    def section_test(self):
        frame, box = self._frame("Diagnostics", "Send a temporary color to confirm daemon and uplink settings are working. Tests use the saved configuration, not unsaved edits.")
        grid = Gtk.Grid(column_spacing=12, row_spacing=10)
        box.pack_start(grid, False, False, 0)

        grid.attach(self._label("Test color", True), 0, 0, 1, 1)
        self.test_color = Gtk.ColorButton()
        self.test_color.set_use_alpha(False)
        self.test_color.set_rgba(self._rgba(40, 120, 255))
        grid.attach(self.test_color, 1, 0, 1, 1)
        grid.attach(self._hint("Pick a color to send as a temporary override."), 2, 0, 1, 1)

        grid.attach(self._label("Duration (seconds)", True), 0, 1, 1, 1)
        test_adj = Gtk.Adjustment(value=5, lower=0, upper=3600, step_increment=1, page_increment=10)
        self.test_seconds = Gtk.SpinButton(adjustment=test_adj, digits=0)
        grid.attach(self.test_seconds, 1, 1, 1, 1)
        grid.attach(self._hint("0 = until Clear override."), 2, 1, 1, 1)

        btn_box = Gtk.FlowBox()
        btn_box.set_selection_mode(Gtk.SelectionMode.NONE)
        btn_box.set_max_children_per_line(6)
        grid.attach(btn_box, 0, 2, 3, 1)

        def add_btn(label, cb, tip=None):
            b = add_class(Gtk.Button(label=label), "tech-button")
            if tip:
                b.set_tooltip_text(tip)
            b.connect("clicked", cb)
            btn_box.add(b)

        add_btn("Send test color", self.on_send_test, "Send the chosen color using the saved protocol/port")
        add_btn("Preview normal", lambda *_: self._send_command("STATE normal 5"))
        add_btn("Preview elevated", lambda *_: self._send_command("STATE elevated 5"))
        add_btn("Preview flash", lambda *_: self._send_command("STATE flash 5"))
        add_btn("Preview locked", lambda *_: self._send_command("STATE locked 5"))
        add_btn("Preview other user", lambda *_: self._send_command("STATE other_user 5"))
        add_btn("Preview stopped", lambda *_: self._send_command("STATE stopped 5"))
        add_btn("Clear override", self.on_send_clear, "Drop the temporary override now")
        add_btn("Reload daemon config", self.on_send_reload, "Tell the daemon to re-read its config file (this also drops any override)")

        grid.attach(self._label("Service status", True), 0, 3, 1, 1)
        self.service_status = add_class(Gtk.Label(xalign=0), "telemetry-value")
        self.service_status.set_selectable(True)
        self.service_status.set_line_wrap(True)
        grid.attach(self.service_status, 1, 3, 2, 1)
        return frame

    def section_help(self):
        frame, box = self._frame("System Priority", "Quick reference for how the daemon resolves competing states.")
        help_lbl = add_class(Gtk.Label(xalign=0), "telemetry-text")
        help_lbl.set_line_wrap(True)
        help_lbl.set_markup(
            "<small>"
            "<b>Priority (highest wins):</b> locked → elevated sudo shell → sudo flash → other user logged in → manual override/test → fade → normal.\n"
            "<b>Manual override:</b> a test color or previewed state (COLOR/STATE) never hides a real security state. It is only displayed while the keyboard would otherwise be fading or normal; its timer keeps running while it is hidden.\n"
            "<b>Locked:</b> desktop/session lock detected (logind/Omarchy lock).\n"
            "<b>Elevated:</b> a root shell started through sudo is open (<tt>sudo su</tt>, <tt>sudo -i</tt>, <tt>sudo -s</tt>, <tt>sudo bash</tt>, ...).\n"
            "<b>Flash:</b> a one-off sudo command was detected; it fades back after the flash/fade timings.\n"
            "<b>Other user:</b> another non-root user session is active (local/remote login). Default is blue.\n"
            "<b>Stopped:</b> the color left on the keyboard when the service stops. Default is white, deliberately not the green normal color, so a stopped daemon never looks like all clear.\n"
            "<b>Apply:</b> saving writes <tt>/etc/security-kbd-asus/kbd-color.conf</tt>. Restarting the service makes the daemon read the new settings."
            "</small>"
        )
        box.pack_start(help_lbl, False, False, 0)
        return frame

    def _label(self, text, bold=False):
        l = Gtk.Label(xalign=0)
        add_class(l, "telemetry-label" if bold else "telemetry-text")
        if bold:
            l.set_markup(f"<b>{GLib.markup_escape_text(text)}</b>")
        else:
            l.set_text(text)
        return l

    def _hint(self, text):
        l = add_class(Gtk.Label(xalign=0), "telemetry-text")
        l.set_line_wrap(True)
        l.set_text(text)
        return l

    def _rgba(self, r, g, b):
        rgba = Gdk.RGBA()
        rgba.red = max(0, min(255, int(r))) / 255.0
        rgba.green = max(0, min(255, int(g))) / 255.0
        rgba.blue = max(0, min(255, int(b))) / 255.0
        rgba.alpha = 1.0
        return rgba

    def _rgb_from_button(self, btn):
        rgba = btn.get_rgba()
        return int(round(rgba.red * 255)), int(round(rgba.green * 255)), int(round(rgba.blue * 255))

    def collect(self):
        """Config dict from the widgets. Main thread only."""
        data = dict(self.data)
        for key, btn in self.color_buttons.items():
            r, g, b = self._rgb_from_button(btn)
            data[key] = rgb_to_field(r, g, b)
        for key, check in self.check_buttons.items():
            data[key] = "1" if check.get_active() else "0"
        for key, spin in self.spin_buttons.items():
            data[key] = format_number(spin.get_value())
        for key, entry in self.text_entries.items():
            # Keys with an empty default (omarchy_shell) may stay empty.
            data[key] = entry.get_text().strip() or DEFAULTS.get(key, "")
        data["listen_enabled"] = "1" if self.listen_enabled.get_active() else "0"
        data["listen_protocol"] = self.proto_combo.get_active_id() or "udp"
        data["listen_addr"] = self.addr_entry.get_text().strip() or "127.0.0.1"
        data["listen_port"] = str(int(self.port_spin.get_value()))
        return data

    def on_reload(self, *_):
        if self._busy:
            return
        self.data = self.load_conf()
        for key, btn in self.color_buttons.items():
            r, g, b = parse_rgb_field(self.data.get(key, DEFAULTS[key]), DEFAULTS[key])
            btn.set_rgba(self._rgba(r, g, b))
            # set_rgba does not emit "color-set": refresh the R, G, B text too.
            self._on_color_changed(btn, self.color_labels[key])
        for key, check in self.check_buttons.items():
            check.set_active(conf_bool(self.data, key))
        for key, spin in self.spin_buttons.items():
            # The adjustment clamps to the spin button's own range.
            spin.set_value(conf_float(self.data, key))
        for key, entry in self.text_entries.items():
            entry.set_text(str(self.data.get(key, DEFAULTS.get(key, ""))))
        self.listen_enabled.set_active(conf_bool(self.data, "listen_enabled"))
        proto = str(self.data.get("listen_protocol", "udp")).lower()
        self.proto_combo.set_active_id(proto if proto in PROTOCOLS else "udp")
        self.addr_entry.set_text(str(self.data.get("listen_addr", "127.0.0.1")))
        self.port_spin.set_value(conf_int(self.data, "listen_port", 1, 65535))
        if self._conf_error:
            self.set_status(f"Could not read {CONF} ({self._conf_error}). Showing defaults.")
        else:
            self.set_status("Reloaded settings from disk.")

    def on_save(self, *_):
        self._start_save(apply=False)

    def on_apply(self, *_):
        self._start_save(apply=True)

    def _set_busy(self, busy):
        self._busy = busy
        for btn in (self.btn_save, self.btn_apply, self.btn_reload):
            btn.set_sensitive(not busy)

    def _start_save(self, apply):
        """Collect on the main thread, then save (and restart) in a worker."""
        if self._busy:
            return
        what = "Apply" if apply else "Save"
        try:
            data = self.collect()
            content = format_conf(data)
        except Exception as e:
            self.error(f"{what} failed: {e}")
            return
        self._set_busy(True)
        self.set_status("Waiting for authorization...")

        def work():
            try:
                result = privileged_save(content, apply)
            except Exception as e:
                result = PrivResult(PRIV_ERROR, str(e) or e.__class__.__name__, "")
            GLib.idle_add(self._save_done, result, data, content, apply)

        try:
            # Not a daemon thread: if the window is closed while the prompt is
            # still open, the process waits so the temp file is removed.
            threading.Thread(target=work, name="kbd-gui-save").start()
        except Exception as e:
            self._set_busy(False)
            self.error(f"{what} failed: {e}")

    def _save_done(self, result, data, content, apply):
        """Main thread (GLib.idle_add): show the outcome of a save/apply."""
        self._set_busy(False)
        what = "Apply" if apply else "Save"
        if result.status == PRIV_OK:
            self.data = data
            if apply:
                self.set_status(f"Saved and applied. {SERVICE} restarted.")
                self.refresh_status(force=True)
            else:
                self.set_status(f"Saved to {CONF}. (Restart service to apply if it's already running.)")
        elif result.status == PRIV_CANCELLED:
            self.set_status(f"{what} cancelled: authorization was dismissed. Nothing was changed.")
        else:
            detail = result.detail
            if apply:
                # One root command installs the file and then restarts the
                # service, so the file may be in place although it failed.
                disk, _err = read_conf_file()
                if disk is not None:
                    self.data = disk
                    if disk == parse_conf(content):
                        detail = ("the configuration on disk matches these settings, "
                                  "but the service was not restarted: " + detail)
                self.refresh_status(force=True)
            self.error(f"{what} failed: {detail}")
        return False

    def on_send_test(self, *_):
        r, g, b = self._rgb_from_button(self.test_color)
        seconds = int(self.test_seconds.get_value())
        self._send_command(f"COLOR {r} {g} {b} {seconds}")

    def on_send_clear(self, *_):
        self._send_command("CLEAR")

    def on_send_reload(self, *_):
        self._send_command("RELOAD")

    def _send_command(self, cmd):
        """Send a test command to the daemon from a worker thread.

        The destination is the SAVED configuration (what the daemon is running
        with), not whatever is currently typed into the widgets.
        """
        target = saved_target(self.data)
        if not target.enabled:
            self.error("Network listener is disabled. Turn on 'Enable network control listener', then click Save & Apply first.")
            return
        self.set_status(f"Sending [{target.proto.upper()} {connect_host(target.addr)}:{target.port}] {cmd} ...")

        def work():
            try:
                ok, text = send_control_command(target.proto, target.addr, target.port, cmd)
            except Exception as e:
                ok, text = False, str(e) or e.__class__.__name__
            GLib.idle_add(self._send_done, target, cmd, ok, text)

        threading.Thread(target=work, daemon=True, name="kbd-gui-send").start()

    def _send_done(self, target, cmd, ok, text):
        """Main thread (GLib.idle_add): show the reply to a test command."""
        host = connect_host(target.addr)
        if ok:
            self.set_status(f"Sent [{target.proto.upper()} {host}:{target.port}] {cmd}\nResponse: {text}")
        else:
            self.error(f"Send failed ({target.proto} {host}:{target.port}): {text}")
        return False

    def refresh_status(self, force=False):
        """Start a status refresh in a worker thread; never blocks.

        Only one refresh runs at a time. A timer tick that finds one still in
        flight is dropped; an explicit request (force) is repeated once the
        running one has finished, so it never shows older information.
        """
        if self._status_inflight:
            if force:
                self._status_again = True
            return
        self._status_inflight = True
        target = saved_target(self.data)

        def work():
            try:
                result = gather_status(target)
            except Exception as e:
                result = {"error": str(e) or e.__class__.__name__}
            GLib.idle_add(self._status_done, result)

        try:
            threading.Thread(target=work, daemon=True, name="kbd-gui-status").start()
        except Exception:
            self._status_inflight = False

    def _status_done(self, result):
        """Main thread (GLib.idle_add): show the gathered status."""
        self._status_inflight = False
        if "error" in result:
            self.service_badge.set_markup(
                "<span foreground='#ff6b6b' weight='bold'>● UNKNOWN</span>"
            )
            self.service_status.set_text(f"Status unavailable: {result['error']}")
        else:
            active = result["active"]
            online = active == "active"
            color = "#67f6c8" if online else "#ff6b6b"
            label = "ONLINE" if online else "OFFLINE"
            self.service_badge.set_markup(
                f"<span foreground='{color}' weight='bold'>● {label}</span>  "
                f"<span foreground='#7f9eaa' size='small'>/ {GLib.markup_escape_text(active)}</span>"
            )
            self.service_status.set_text(f"{active} ({result['show']})")
            if result.get("telemetry"):
                self.live_status.set_text(f"TELEMETRY // {result['telemetry']}")
            else:
                self.live_status.set_text("LINK IDLE // enable the HTTP uplink for live daemon telemetry; service state shown at left.")
        if self._status_again:
            self._status_again = False
            self.refresh_status()
        return False

    def _status_tick(self):
        self.refresh_status()
        return True

    def set_status(self, msg):
        self.msg.set_text(f"SYS // {msg}")

    def error(self, msg):
        self.msg.set_text(msg)
        dlg = Gtk.MessageDialog(transient_for=self, flags=0, message_type=Gtk.MessageType.ERROR,
                                buttons=Gtk.ButtonsType.OK, text="Something went wrong")
        dlg.format_secondary_text(msg)
        dlg.run()
        dlg.destroy()


def main():
    install_css()
    win = KbdColorGui()
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
