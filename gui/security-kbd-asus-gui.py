#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Security-Kbd-Asus — 100% Vibe Coded project.
"""Friendly GUI for security-kbd-asus.

Edits /etc/security-kbd-asus/kbd-color.conf, restarts the service, and can send
test color commands over the configured protocol/port.
"""
import json
import os
import socket
import subprocess
import urllib.parse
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
    "degraded": "1 0 180 0 255 0",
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
    "listen_enabled": "0",
    "listen_protocol": "udp",
    "listen_port": "7777",
    "listen_addr": "127.0.0.1",
}

STATE_KEYS = ["normal", "elevated", "flash", "locked", "other_user", "degraded"]
STATE_META = {
    "normal": ("Normal", "When no special security state is active.", "Default: green"),
    "elevated": ("Elevated / sudo shell", "When a root shell started with sudo is open (sudo su, sudo -i, sudo bash, ...).", "Default: red"),
    "flash": ("Sudo command flash", "Brief flash when a single sudo command runs.", "Default: orange"),
    "locked": ("Session locked", "When the desktop/session is locked.", "Default: off/black"),
    "other_user": ("Another user logged in", "When a different user has an active login session on this machine.", "Default: blue"),
    "degraded": ("Sudo events may be lost", "When the daemon cannot rely on the system log to see sudo, so green would be misleading.", "Default: purple"),
}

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


def parse_rgb_field(value, fallback):
    try:
        parts = [int(x) for x in value.split()]
        if len(parts) == 6:
            return parts[2], parts[3], parts[4]
    except Exception:
        pass
    parts = [int(x) for x in fallback.split()]
    return parts[2], parts[3], parts[4]


def rgb_to_field(r, g, b):
    return "1 0 %d %d %d 0" % (int(r), int(g), int(b))


def format_conf(data):
    order = [
        "normal", "elevated", "flash", "locked", "other_user", "degraded",
        "poll", "fade_seconds", "flash_seconds", "step_seconds", "lock_poll_seconds", "other_user_poll_seconds",
        "primary_user", "primary_uid", "wayland_display", "display",
        "listen_enabled", "listen_protocol", "listen_port", "listen_addr",
    ]
    lines = [
        "# Security-Kbd-Asus keyboard security color indicator configuration",
        "#",
        "# Color format: cmd mode red green blue speed",
        "#   mode 0 = static, speed 0 = no animation (current daemon uses static RGB).",
        "# Timings are in seconds.",
        "#",
        "# Network control (optional, for GUI/integrations):",
        "#   listen_enabled=1|0",
        "#   listen_protocol=udp|tcp|http",
        "#   listen_port=7777",
        "#   listen_addr=127.0.0.1   (recommended)",
        "# Commands: COLOR R G B [seconds] | STATE normal|elevated|flash|locked|other_user|degraded [seconds] | STATUS | RELOAD",
        "# Desktop identity used for Omarchy lock checks (adjust if needed):",
        "#   primary_user=desktopuser",
        "#   primary_uid=1000",
        "#   wayland_display=wayland-1",
        "#   display=:0",
        "",
    ]
    seen = set()
    for k in order:
        if k in data:
            lines.append(f"{k}={data[k]}")
            seen.add(k)
    for k, v in data.items():
        if k not in seen:
            lines.append(f"{k}={v}")
    return "\n".join(lines) + "\n"


def run_privileged_write(path, content):
    last_err = ""
    for cmd in (["pkexec", "tee", path], ["sudo", "-n", "tee", path], ["sudo", "tee", path]):
        try:
            proc = subprocess.run(cmd, input=content, text=True, capture_output=True)
        except FileNotFoundError:
            continue
        if proc.returncode == 0:
            return
        last_err = (proc.stderr or proc.stdout or "").strip()
    raise RuntimeError(last_err or "Could not save (need pkexec/sudo permission).")


def run_cmd(args, **kw):
    return subprocess.run(args, text=True, capture_output=True, **kw)


def run_privileged_cmd(args):
    last = None
    for cmd in (["pkexec"] + args, ["sudo", "-n"] + args, ["sudo"] + args):
        try:
            proc = subprocess.run(cmd, text=True, capture_output=True)
        except FileNotFoundError:
            continue
        if proc.returncode == 0:
            return proc
        last = proc
    return last or subprocess.CompletedProcess(args, 1, "", "command not found")


class KbdColorGui(Gtk.Window):
    def __init__(self):
        super().__init__(title="Security-Kbd-Asus")
        self.set_default_size(980, 820)
        self.set_border_width(0)

        self.data = self.load_conf()
        self.color_buttons = {}
        self.spin_buttons = {}
        self.text_entries = {}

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
        refresh_btn.connect("clicked", lambda *_: self.refresh_status())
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

        btn_reload = add_class(Gtk.Button(label="Reload"), "tech-button")
        btn_reload.set_tooltip_text("Reload values from /etc/security-kbd-asus/kbd-color.conf")
        btn_reload.connect("clicked", self.on_reload)
        action.pack_end(btn_reload, False, False, 0)

        btn_save = add_class(Gtk.Button(label="Save"), "tech-button")
        btn_save.set_tooltip_text("Save config to disk (does not restart the service)")
        btn_save.connect("clicked", self.on_save)
        action.pack_end(btn_save, False, False, 0)

        btn_apply = add_class(Gtk.Button(label="Save && Apply"), "tech-button", "apply-button")
        btn_apply.set_tooltip_text("Save config and restart the background service so changes take effect now")
        btn_apply.connect("clicked", self.on_apply)
        action.pack_end(btn_apply, False, False, 0)

        self.refresh_status()
        GLib.timeout_add_seconds(2, self._status_tick)

    def load_conf(self):
        try:
            with open(CONF, "r", encoding="utf-8") as f:
                return parse_conf(f.read())
        except Exception:
            return dict(DEFAULTS)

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
            adj = Gtk.Adjustment(value=float(self.data.get(key, DEFAULTS.get(key, "1"))), lower=lo, upper=hi, step_increment=step, page_increment=step * 10)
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
        ]
        for i, (key, label, tip) in enumerate(rows):
            grid.attach(self._label(label, True), 0, i, 1, 1)
            entry = Gtk.Entry()
            entry.set_text(str(self.data.get(key, DEFAULTS.get(key, ""))))
            entry.set_tooltip_text(tip)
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
        self.listen_enabled.set_active(str(self.data.get("listen_enabled", "0")).lower() in ("1", "true", "yes", "on"))
        self.listen_enabled.set_tooltip_text("When enabled, the daemon listens for simple color commands on the address/port below.")
        grid.attach(self.listen_enabled, 0, 0, 3, 1)

        grid.attach(self._label("Protocol", True), 0, 1, 1, 1)
        self.proto_combo = Gtk.ComboBoxText()
        for p in ["udp", "tcp", "http"]:
            self.proto_combo.append(p, p.upper())
        cur_proto = str(self.data.get("listen_protocol", "udp")).lower()
        if cur_proto not in ("udp", "tcp", "http"):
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
        port_adj = Gtk.Adjustment(value=int(float(self.data.get("listen_port", "7777"))), lower=1, upper=65535, step_increment=1, page_increment=100)
        self.port_spin = Gtk.SpinButton(adjustment=port_adj, digits=0)
        grid.attach(self.port_spin, 1, 3, 1, 1)
        grid.attach(self._hint("Port number the daemon listens on (1-65535)."), 2, 3, 1, 1)

        examples = add_class(Gtk.Label(xalign=0), "telemetry-text")
        examples.set_selectable(True)
        examples.set_line_wrap(True)
        examples.set_markup(
            "<small><b>Examples</b>\n"
            "<tt>UDP/TCP:</tt> <tt>COLOR 255 0 128 5</tt>  (set RGB for 5 seconds)\n"
            "<tt>UDP/TCP:</tt> <tt>STATE other_user 10</tt> | <tt>STATUS</tt> | <tt>RELOAD</tt>\n"
            "<tt>HTTP:</tt> <tt>curl 'http://127.0.0.1:7777/status'</tt>\n"
            "<tt>HTTP:</tt> <tt>curl 'http://127.0.0.1:7777/color?r=40&amp;g=120&amp;b=255&amp;seconds=5'</tt></small>"
        )
        box.pack_start(examples, False, False, 0)

        sec = add_class(Gtk.Label(xalign=0), "warning-text")
        sec.set_line_wrap(True)
        sec.set_markup("<small><span foreground='#ffb454'><b>Security note:</b></span> This only controls keyboard LED color, but any network listener is an exposure. Keep it local (<tt>127.0.0.1</tt>) unless you really need remote access.</small>")
        box.pack_start(sec, False, False, 0)
        return frame

    def section_test(self):
        frame, box = self._frame("Diagnostics", "Send a temporary color to confirm daemon and uplink settings are working.")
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
        grid.attach(self._hint("0 = keep override until you send RELOAD/clear."), 2, 1, 1, 1)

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

        add_btn("Send test color", self.on_send_test, "Send the chosen color using the configured protocol/port")
        add_btn("Preview normal", lambda *_: self._send_command("STATE normal 5"))
        add_btn("Preview elevated", lambda *_: self._send_command("STATE elevated 5"))
        add_btn("Preview flash", lambda *_: self._send_command("STATE flash 5"))
        add_btn("Preview locked", lambda *_: self._send_command("STATE locked 5"))
        add_btn("Preview other user", lambda *_: self._send_command("STATE other_user 5"))
        add_btn("Preview degraded", lambda *_: self._send_command("STATE degraded 5"))
        add_btn("Clear override / Reload", self.on_send_reload, "Tell daemon to reload config and clear temporary override")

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
            "<b>Priority (highest wins):</b> manual override/test → locked → elevated sudo shell → sudo flash → other user logged in → degraded → normal.\n"
            "<b>Locked:</b> desktop/session lock detected (logind/Omarchy lock).\n"
            "<b>Elevated:</b> a root shell started with sudo is open (<tt>sudo su</tt>, <tt>sudo -i</tt>, <tt>sudo bash</tt>, ...).\n"
            "<b>Flash:</b> a one-off sudo command was detected; it fades back after the flash/fade timings.\n"
            "<b>Other user:</b> another non-root user session is active (local/remote login). Default is blue.\n"
            "<b>Degraded:</b> sudo events may be getting lost (system log unreadable or dropping messages), so green cannot be trusted. Default is purple.\n"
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
        data = dict(self.data)
        for key, btn in self.color_buttons.items():
            r, g, b = self._rgb_from_button(btn)
            data[key] = rgb_to_field(r, g, b)
        for key, spin in self.spin_buttons.items():
            val = spin.get_value()
            data[key] = ("%.2f" % val).rstrip('0').rstrip('.')
        for key, entry in self.text_entries.items():
            data[key] = entry.get_text().strip() or DEFAULTS[key]
        data["listen_enabled"] = "1" if self.listen_enabled.get_active() else "0"
        data["listen_protocol"] = self.proto_combo.get_active_id() or "udp"
        data["listen_addr"] = self.addr_entry.get_text().strip() or "127.0.0.1"
        data["listen_port"] = str(int(self.port_spin.get_value()))
        return data

    def on_reload(self, *_):
        self.data = self.load_conf()
        for key, btn in self.color_buttons.items():
            r, g, b = parse_rgb_field(self.data.get(key, DEFAULTS[key]), DEFAULTS[key])
            btn.set_rgba(self._rgba(r, g, b))
        for key, spin in self.spin_buttons.items():
            spin.set_value(float(self.data.get(key, DEFAULTS.get(key, "1"))))
        for key, entry in self.text_entries.items():
            entry.set_text(str(self.data.get(key, DEFAULTS.get(key, ""))))
        self.listen_enabled.set_active(str(self.data.get("listen_enabled", "0")).lower() in ("1", "true", "yes", "on"))
        proto = str(self.data.get("listen_protocol", "udp")).lower()
        self.proto_combo.set_active_id(proto if proto in ("udp", "tcp", "http") else "udp")
        self.addr_entry.set_text(str(self.data.get("listen_addr", "127.0.0.1")))
        self.port_spin.set_value(int(float(self.data.get("listen_port", "7777"))))
        self.set_status("Reloaded settings from disk.")

    def on_save(self, *_):
        try:
            data = self.collect()
            run_privileged_write(CONF, format_conf(data))
            self.data = data
            self.set_status(f"Saved to {CONF}. (Restart service to apply if it's already running.)")
        except Exception as e:
            self.error(f"Save failed: {e}")

    def on_apply(self, *_):
        try:
            data = self.collect()
            run_privileged_write(CONF, format_conf(data))
            self.data = data
            r = run_privileged_cmd(["systemctl", "restart", SERVICE])
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout or "restart failed").strip())
            self.set_status(f"Saved and applied. {SERVICE} restarted.")
            self.refresh_status()
        except Exception as e:
            self.error(f"Apply failed: {e}")

    def _target(self):
        data = self.collect()
        return data.get("listen_addr", "127.0.0.1"), int(float(data.get("listen_port", "7777"))), data.get("listen_protocol", "udp"), data.get("listen_enabled", "0") == "1"

    def on_send_test(self, *_):
        r, g, b = self._rgb_from_button(self.test_color)
        seconds = int(self.test_seconds.get_value())
        self._send_command(f"COLOR {r} {g} {b} {seconds}")

    def on_send_reload(self, *_):
        self._send_command("RELOAD")

    def _send_command(self, cmd):
        addr, port, proto, enabled = self._target()
        if not enabled:
            self.error("Network listener is disabled. Turn on 'Enable network control listener', then click Save & Apply first.")
            return
        try:
            if proto == "udp":
                resp = self._send_udp(addr, port, cmd)
            elif proto == "tcp":
                resp = self._send_tcp(addr, port, cmd)
            elif proto == "http":
                resp = self._send_http(addr, port, cmd)
            else:
                resp = "Unknown protocol"
            self.set_status(f"Sent [{proto.upper()} {addr}:{port}] {cmd}\nResponse: {resp}")
        except Exception as e:
            self.error(f"Send failed ({proto} {addr}:{port}): {e}")

    def _send_udp(self, addr, port, cmd):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1.5)
        try:
            s.sendto((cmd + "\n").encode("utf-8"), (addr, port))
            data, _ = s.recvfrom(4096)
            return data.decode("utf-8", errors="replace").strip()
        finally:
            s.close()

    def _send_tcp(self, addr, port, cmd):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1.5)
        try:
            s.connect((addr, port))
            s.sendall((cmd + "\n").encode("utf-8"))
            data = b""
            while b"\n" not in data:
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
            return data.decode("utf-8", errors="replace").strip()
        finally:
            s.close()

    def _send_http(self, addr, port, cmd):
        parts = cmd.strip().split()
        op = parts[0].upper()
        base = f"http://{addr}:{port}"
        if op == "STATUS":
            url = base + "/status"
            with urllib.request.urlopen(url, timeout=2) as r:
                return r.read().decode("utf-8", errors="replace").strip()
        if op == "RELOAD":
            req = urllib.request.Request(base + "/reload", data=b"", method="POST")
            with urllib.request.urlopen(req, timeout=2) as r:
                return r.read().decode("utf-8", errors="replace").strip()
        if op in ("COLOR", "STATE"):
            if op == "STATE":
                name = parts[1].lower()
                r, g, b = parse_rgb_field(self.data.get(name, DEFAULTS.get(name, DEFAULTS['normal'])), DEFAULTS.get(name, DEFAULTS['normal']))
                seconds = parts[2] if len(parts) > 2 else "0"
            else:
                r, g, b = parts[1], parts[2], parts[3]
                seconds = parts[4] if len(parts) > 4 else "0"
            q = urllib.parse.urlencode({"r": r, "g": g, "b": b, "seconds": seconds})
            url = base + "/color?" + q
            with urllib.request.urlopen(url, timeout=2) as r:
                return r.read().decode("utf-8", errors="replace").strip()
        return "Unsupported HTTP command"

    def refresh_status(self):
        try:
            active = run_cmd(["systemctl", "is-active", SERVICE]).stdout.strip() or "unknown"
            show = run_cmd(["systemctl", "show", SERVICE, "--property=ActiveState,SubState,MainPID,ExecMainStatus", "--no-pager"]).stdout.strip()
            show = "  ".join([x for x in show.splitlines() if x])
            online = active == "active"
            color = "#67f6c8" if online else "#ff6b6b"
            label = "ONLINE" if online else "OFFLINE"
            self.service_badge.set_markup(
                f"<span foreground='{color}' weight='bold'>● {label}</span>  "
                f"<span foreground='#7f9eaa' size='small'>/ {GLib.markup_escape_text(active)}</span>"
            )
            self.service_status.set_text(f"{active} ({show})")

            # also try local status endpoint if enabled
            data = self.collect()
            if str(data.get('listen_enabled','0')) == '1':
                addr, port, proto, _ = self._target()
                if proto == 'http':
                    try:
                        with urllib.request.urlopen(f"http://{addr}:{port}/status", timeout=0.5) as r:
                            st = r.read().decode('utf-8', errors='replace').strip()
                        self.live_status.set_text(f"TELEMETRY // {st}")
                        return
                    except Exception:
                        pass
            self.live_status.set_text("LINK IDLE // enable the HTTP uplink for live daemon telemetry; service state shown at left.")
        except Exception as e:
            self.service_status.set_text(f"Status unavailable: {e}")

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
