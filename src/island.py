#!/usr/bin/python3
"""pynoth - Dynamic Island notch for Hyprland (Wayland layer-shell).

Copyright (c) 2026 Drfox119
Licensed under CC BY-NC 4.0 (Attribution-NonCommercial 4.0 International).
You may share and adapt this work with attribution, but you may not sell it
or use it for commercial purposes.
https://creativecommons.org/licenses/by-nc/4.0/

Run:
    pynoth
"""

import hashlib
import html
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

try:
    from jeepney import DBusAddress, HeaderFields, MessageType, new_method_call
    from jeepney.io.blocking import open_dbus_connection
except Exception:  # noqa: BLE001
    DBusAddress = None
    HeaderFields = None
    MessageType = None
    new_method_call = None
    open_dbus_connection = None

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("GtkLayerShell", "0.1")
gi.require_version("Pango", "1.0")

from gi.repository import (  # noqa: E402
    Gdk,
    GdkPixbuf,
    GLib,
    Gtk,
    GtkLayerShell,
    Pango,
)

HERE = os.path.dirname(os.path.abspath(__file__))
CSS_PATH = os.environ.get("PYNOTH_CSS", os.path.join(HERE, "style.css"))
WEATHER_SCRIPT = os.environ.get("PYNOTH_WEATHER_SCRIPT", "")
SSH_PORT = os.environ.get("PYNOTH_SSH_PORT", "22")
EYE_SCRIPT = os.environ.get(
    "PYNOTH_EYE_SCRIPT",
    os.path.expanduser("~/.config/hypr/scripts/Hyprsunset.sh"),
)
EXPANDED_MAX_WIDTH = int(os.environ.get("PYNOTH_EXPANDED_MAX_WIDTH", "920"))
SETTINGS_PATH = os.path.expanduser(
    os.environ.get("PYNOTH_SETTINGS", "~/.config/pynoth/settings.json")
)
OFFSET_X_MIN, OFFSET_X_MAX = -400, 400
OFFSET_Y_MIN, OFFSET_Y_MAX = 0, 80

CLOCK_FMT = "%I:%M %p"
EXPANDED_MIN_WIDTH = 280
ANIM_MS = 240
FLASH_MS = 2200
HOVER_COLLAPSE_MS = 600
IDLE_COLLAPSE_MS = 2200

PILL_H = 38
DISC_SMALL = 22
DISC_BIG = 36
ART_CACHE_DIR = os.path.expanduser(os.environ.get("PYNOTH_CACHE_DIR", "~/.cache/pynoth"))


def run_cmd(args, timeout=2.0):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as exc:  # noqa: BLE001
        return 1, "", str(exc)


def spawn_cmd(args):
    try:
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001
        pass


_TAG_RE = re.compile(r"<[^>]+>")


def strip_markup(text):
    if not text:
        return ""
    return html.unescape(_TAG_RE.sub("", str(text))).strip()


def hint_string(hints, *keys):
    if not isinstance(hints, dict):
        return ""
    for key in keys:
        value = hints.get(key)
        if isinstance(value, tuple) and len(value) == 2:
            value = value[1]
        if isinstance(value, str) and value:
            return value
    return ""


class DynamicIsland:
    def __init__(self):
        self.hovering = False
        self.expanded = False
        self.auto_timer = None
        self.hover_timer = None
        self.anim_timer = None
        self.cur_w = 160
        self.cur_h = PILL_H
        self.screen_w = 1920

        self.prev_media = None
        self.prev_volume = None
        self.prev_notif = None
        self.dnd = False
        self.weather_text = "󰖐 --"
        self.media_status = "Stopped"
        self.has_media = False
        self.art_url = None
        self.art_pixbuf = None
        self.angle = 0.0
        self.notif_monitor_ready = False
        self.fullscreen_hidden = False
        self.swaync_open = False
        self.ssh_connected = False
        self.ssh_peers = []
        self.eye_on = False
        self._apps_signature = None
        self._app_entries = {}
        self._apps_name_shown = set()
        self._desktop_icons = None
        self._volume_sync = False
        self._cpu_prev = None
        self._gpu_busy = False
        self._settings_sync = False
        self._save_timer = None
        self.offset_x, self.offset_y = self._load_offsets()

        # Bluetooth file send (drag & drop)
        self.send_active = False
        self.send_files = []
        self.send_mac = None

        self._load_css()
        self._build_ui()

    # ---------------------------------------------------------------- UI ----
    def _load_css(self):
        provider = Gtk.CssProvider()
        provider.load_from_path(CSS_PATH)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _build_ui(self):
        self.win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.win.set_decorated(False)
        self.win.set_resizable(False)
        self.win.set_skip_taskbar_hint(True)
        self.win.set_skip_pager_hint(True)
        self.win.set_app_paintable(True)

        screen = self.win.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            self.win.set_visual(visual)

        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        if monitor is not None:
            self.screen_w = monitor.get_geometry().width

        GtkLayerShell.init_for_window(self.win)
        GtkLayerShell.set_namespace(self.win, "dynamic-island")
        GtkLayerShell.set_layer(self.win, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_keyboard_mode(self.win, GtkLayerShell.KeyboardMode.NONE)
        GtkLayerShell.set_exclusive_zone(self.win, -1)
        GtkLayerShell.set_anchor(self.win, GtkLayerShell.Edge.TOP, True)
        GtkLayerShell.set_anchor(self.win, GtkLayerShell.Edge.LEFT, True)
        GtkLayerShell.set_anchor(self.win, GtkLayerShell.Edge.RIGHT, True)
        GtkLayerShell.set_margin(
            self.win, GtkLayerShell.Edge.TOP, 3 + self.offset_y
        )
        GtkLayerShell.set_margin(
            self.win,
            GtkLayerShell.Edge.LEFT,
            max(0, (self.screen_w - self.cur_w) // 2),
        )
        GtkLayerShell.set_margin(
            self.win,
            GtkLayerShell.Edge.RIGHT,
            max(0, (self.screen_w - self.cur_w) // 2),
        )
        if monitor is not None:
            GtkLayerShell.set_monitor(self.win, monitor)

        self.win.add_events(
            Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.win.connect("enter-notify-event", self._on_enter)
        self.win.connect("leave-notify-event", self._on_leave)

        # outer pill container
        self.outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.outer.get_style_context().add_class("island")
        self.win.add(self.outer)

        # ---- collapsed ----
        self.collapsed = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.collapsed.set_size_request(140, -1)
        self.collapsed.get_style_context().add_class("collapsed")

        self.disc_small = self._make_disc(DISC_SMALL)
        self.disc_small.hide()

        self.clock = Gtk.Label(label="--:--")
        self.clock.get_style_context().add_class("clock")
        self.clock.set_xalign(0)

        self.collapsed_notif = Gtk.Label(label="󰂚 0")
        self.collapsed_notif.get_style_context().add_class("notif-dot")
        self.collapsed_notif.set_xalign(1)

        self.collapsed_notif_box = Gtk.EventBox()
        self.collapsed_notif_box.set_visible_window(False)
        self.collapsed_notif_box.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.collapsed_notif_box.connect("button-press-event", self._on_notif_click)
        self.collapsed_notif_box.set_tooltip_text("Notifications")
        self.collapsed_notif_box.connect("realize", self._pointer_cursor)
        self.collapsed_notif_box.add(self.collapsed_notif)

        self.ssh_dot = Gtk.Label(label="●")
        self.ssh_dot.get_style_context().add_class("ssh-dot")
        self.ssh_dot.set_no_show_all(True)
        self.ssh_dot.hide()

        collapsed_right = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        collapsed_right.pack_start(self.ssh_dot, False, False, 0)
        collapsed_right.pack_start(self.collapsed_notif_box, False, False, 0)

        self.collapsed.pack_start(self.disc_small, False, False, 2)
        self.collapsed.pack_start(self.clock, True, True, 0)
        self.collapsed.pack_end(collapsed_right, False, False, 4)
        self.outer.pack_start(self.collapsed, False, False, 0)

        # ---- expanded ----
        self.expanded_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.expanded_box.set_size_request(EXPANDED_MIN_WIDTH, -1)
        self.expanded_box.get_style_context().add_class("expanded")

        # ---- bluetooth send panel (built first so it sits on top) ----
        self.send_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)

        self.send_header = Gtk.Label(label="Send via Bluetooth")
        self.send_header.get_style_context().add_class("send-header")
        self.send_header.set_xalign(0)
        self.send_header.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.send_header.set_max_width_chars(34)

        self.send_devices = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        self.send_status_label = Gtk.Label(label="")
        self.send_status_label.get_style_context().add_class("send-status")
        self.send_status_label.set_xalign(0)
        self.send_status_label.set_line_wrap(True)
        self.send_status_label.set_max_width_chars(36)

        send_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.send_cancel = self._media_button("Cancel", self._on_send_cancel)
        send_actions.pack_end(self.send_cancel, False, False, 0)

        self.send_box.pack_start(self.send_header, False, False, 0)
        self.send_box.pack_start(self.send_devices, False, False, 0)
        self.send_box.pack_start(self.send_status_label, False, False, 0)
        self.send_box.pack_start(send_actions, False, False, 0)
        self.expanded_box.pack_start(self.send_box, False, False, 0)

        self.media_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        media_row = self.media_row
        media_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        media_text.set_valign(Gtk.Align.CENTER)

        self.media_title = Gtk.Label(label="No media")
        self.media_title.get_style_context().add_class("media-title")
        self.media_title.set_xalign(0)
        self.media_title.set_ellipsize(Pango.EllipsizeMode.END)
        self.media_title.set_max_width_chars(12)

        self.media_artist = Gtk.Label(label="")
        self.media_artist.get_style_context().add_class("media-artist")
        self.media_artist.set_xalign(0)
        self.media_artist.set_ellipsize(Pango.EllipsizeMode.END)
        self.media_artist.set_max_width_chars(12)

        media_text.pack_start(self.media_title, False, False, 0)
        media_text.pack_start(self.media_artist, False, False, 0)

        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        controls.set_valign(Gtk.Align.CENTER)

        self.btn_prev = self._media_button("󰒮", lambda *_: spawn_cmd(["playerctl", "previous"]))
        self.btn_play = self._media_button("󰐊", lambda *_: spawn_cmd(["playerctl", "play-pause"]))
        self.btn_next = self._media_button("󰒭", lambda *_: spawn_cmd(["playerctl", "next"]))

        controls.pack_start(self.btn_prev, False, False, 0)
        controls.pack_start(self.btn_play, False, False, 0)
        controls.pack_start(self.btn_next, False, False, 0)

        self.disc_big = self._make_disc(DISC_BIG)
        self.disc_big.hide()

        media_row.pack_start(self.disc_big, False, False, 4)
        media_row.pack_start(media_text, True, True, 0)
        media_row.pack_end(controls, False, False, 0)

        info_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.info_row = info_row

        self.weather_chip = Gtk.Label(label=self.weather_text)
        self.weather_chip.get_style_context().add_class("chip")
        self.weather_chip.set_xalign(0)

        self.notif_chip = Gtk.Label(label="󰂚 0")
        self.notif_chip.get_style_context().add_class("chip")
        self.notif_chip.set_xalign(1)

        self.notif_chip_box = Gtk.EventBox()
        self.notif_chip_box.set_visible_window(False)
        self.notif_chip_box.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.notif_chip_box.connect("button-press-event", self._on_notif_click)
        self.notif_chip_box.set_tooltip_text("Notifications")
        self.notif_chip_box.connect("realize", self._pointer_cursor)
        self.notif_chip_box.add(self.notif_chip)

        self.volume_chip = Gtk.Label(label="󰕾 --%")
        self.volume_chip.get_style_context().add_class("chip")

        self.volume_box = Gtk.EventBox()
        self.volume_box.set_visible_window(False)
        self.volume_box.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.SCROLL_MASK
        )
        self.volume_box.connect("button-press-event", self._on_volume_click)
        self.volume_box.connect("scroll-event", self._on_volume_scroll)
        self.volume_box.set_tooltip_text(
            "Click: mute · Scroll: volume · Right-click: mixer"
        )
        self.volume_box.connect("realize", self._pointer_cursor)
        self.volume_box.add(self.volume_chip)

        self.bt_chip = Gtk.Label(label="󰂯")
        self.bt_chip.get_style_context().add_class("chip")
        self.bt_chip.set_tooltip_text("Bluetooth")

        self.bt_box = Gtk.EventBox()
        self.bt_box.set_visible_window(False)
        self.bt_box.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.bt_box.connect("button-press-event", self._on_bt_click)
        self.bt_box.set_tooltip_text("Bluetooth")
        self.bt_box.connect("realize", self._pointer_cursor)
        self.bt_box.add(self.bt_chip)

        self.ssh_chip = Gtk.Label(label="●")
        self.ssh_chip.get_style_context().add_class("ssh-dot")
        self.ssh_chip.set_no_show_all(True)
        self.ssh_chip.hide()

        notif_group = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        notif_group.pack_start(self.ssh_chip, False, False, 0)
        notif_group.pack_start(self.notif_chip_box, False, False, 0)

        info_row.pack_start(self.weather_chip, False, False, 0)
        info_row.pack_start(notif_group, False, False, 0)
        info_row.pack_start(self.bt_box, False, False, 0)

        self.notif_icon = Gtk.Image()
        self.notif_icon.set_size_request(26, 26)
        self.notif_icon.set_valign(Gtk.Align.START)
        self.notif_icon.set_from_icon_name(
            "dialog-information-symbolic", Gtk.IconSize.DND
        )
        self.notif_icon.set_pixel_size(24)

        notif_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        notif_text.set_valign(Gtk.Align.CENTER)

        self.notif_app = Gtk.Label()
        self.notif_app.get_style_context().add_class("notif-app")
        self.notif_app.set_xalign(0)
        self.notif_app.set_ellipsize(Pango.EllipsizeMode.END)
        self.notif_app.set_max_width_chars(24)

        self.notif_title = Gtk.Label()
        self.notif_title.get_style_context().add_class("notif-title")
        self.notif_title.set_xalign(0)
        self.notif_title.set_ellipsize(Pango.EllipsizeMode.END)
        self.notif_title.set_max_width_chars(42)

        self.notif_body = Gtk.Label()
        self.notif_body.get_style_context().add_class("notif-body")
        self.notif_body.set_xalign(0)
        self.notif_body.set_line_wrap(True)
        self.notif_body.set_lines(2)
        self.notif_body.set_ellipsize(Pango.EllipsizeMode.END)
        self.notif_body.set_max_width_chars(32)

        notif_text.pack_start(self.notif_app, False, False, 0)
        notif_text.pack_start(self.notif_title, False, False, 0)
        notif_text.pack_start(self.notif_body, False, False, 0)

        notif_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        notif_card.set_size_request(400, -1)
        notif_card.get_style_context().add_class("notif-card")
        notif_card.pack_start(self.notif_icon, False, False, 0)
        notif_card.pack_start(notif_text, True, True, 0)

        self.notif_box = Gtk.EventBox()
        self.notif_box.set_halign(Gtk.Align.CENTER)
        self.notif_box.set_visible_window(False)
        self.notif_box.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.notif_box.connect("button-press-event", self._on_notif_click)
        self.notif_box.set_tooltip_text("Open notifications")
        self.notif_box.connect("realize", self._pointer_cursor)
        self.notif_box.add(notif_card)

        left_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        left_box.set_valign(Gtk.Align.CENTER)

        self.power_btn = self._media_button(
            "󰐥", lambda *_: spawn_cmd(["wlogout"])
        )
        self.power_btn.set_tooltip_text("Power menu")

        self.gear_btn = self._media_button("󰒓", self._on_gear_click)
        self.gear_btn.set_tooltip_text("Notch settings")

        volume_adj = Gtk.Adjustment(
            value=0, lower=0, upper=100, step_increment=1, page_increment=5
        )
        self.volume_scale = Gtk.Scale(
            orientation=Gtk.Orientation.HORIZONTAL, adjustment=volume_adj
        )
        self.volume_scale.set_draw_value(False)
        self.volume_scale.set_size_request(60, -1)
        self.volume_scale.get_style_context().add_class("volume-slider")
        self.volume_scale.set_tooltip_text("Volume")
        self.volume_scale.connect("value-changed", self._on_volume_slider)

        self.eye_btn = self._media_button("󰈈", self._on_eye_click)
        self.eye_btn.set_tooltip_text("Eye protection")

        left_box.pack_start(self.power_btn, False, False, 0)
        left_box.pack_start(self.gear_btn, False, False, 0)
        left_box.pack_start(self.volume_box, False, False, 0)
        left_box.pack_start(self.volume_scale, False, False, 0)
        left_box.pack_start(self.eye_btn, False, False, 0)

        right_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        right_box.set_valign(Gtk.Align.CENTER)

        self.apps_btn = Gtk.EventBox()
        self.apps_btn.set_visible_window(False)
        self.apps_btn.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.apps_btn.set_tooltip_text("Background apps")
        self.apps_btn.connect("button-press-event", self._on_apps_btn_click)
        self.apps_btn.connect("realize", self._pointer_cursor)
        apps_btn_inner = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=3
        )
        apps_btn_inner.set_valign(Gtk.Align.CENTER)
        apps_btn_inner.pack_start(self._default_apps_image(), False, False, 0)
        self.apps_count = Gtk.Label(label="0")
        self.apps_count.get_style_context().add_class("chip")
        apps_btn_inner.pack_start(self.apps_count, False, False, 0)
        self.apps_btn.add(apps_btn_inner)

        self.cpu_chip = Gtk.Label(label="CPU --%")
        self.cpu_chip.get_style_context().add_class("chip")
        self.cpu_chip.set_tooltip_text("CPU usage")

        self.gpu_chip = Gtk.Label(label="GPU --%")
        self.gpu_chip.get_style_context().add_class("chip")
        self.gpu_chip.set_tooltip_text("GPU usage")

        right_box.pack_start(self.apps_btn, False, False, 0)
        right_box.pack_start(self.cpu_chip, False, False, 0)
        right_box.pack_start(self.gpu_chip, False, False, 0)

        self.bar_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.bar_row.pack_start(left_box, False, False, 0)
        self.bar_row.pack_start(media_row, True, True, 0)
        self.bar_row.pack_start(info_row, False, False, 0)
        self.bar_row.pack_start(right_box, False, False, 0)

        self.apps_panel = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=4
        )
        self.apps_panel.set_no_show_all(True)
        self.apps_icon_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=8
        )
        self.apps_icon_row.set_halign(Gtk.Align.START)
        self.apps_panel.pack_start(self.apps_icon_row, False, False, 0)
        self.apps_panel.hide()

        self.settings_panel = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=4
        )
        self.settings_panel.set_no_show_all(True)
        self.settings_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=6
        )
        self.settings_row.set_halign(Gtk.Align.START)

        settings_title = Gtk.Label(label="Position")
        settings_title.get_style_context().add_class("media-title")
        self.settings_row.pack_start(settings_title, False, False, 0)

        x_label_head = Gtk.Label(label="X")
        x_label_head.get_style_context().add_class("chip")
        self.settings_row.pack_start(x_label_head, False, False, 0)

        offset_x_adj = Gtk.Adjustment(
            value=self.offset_x,
            lower=OFFSET_X_MIN,
            upper=OFFSET_X_MAX,
            step_increment=1,
            page_increment=25,
        )
        self.offset_x_scale = Gtk.Scale(
            orientation=Gtk.Orientation.HORIZONTAL, adjustment=offset_x_adj
        )
        self.offset_x_scale.set_draw_value(False)
        self.offset_x_scale.set_size_request(130, -1)
        self.offset_x_scale.get_style_context().add_class("volume-slider")
        self.offset_x_scale.set_tooltip_text("X offset from centre")
        self.offset_x_scale.connect("value-changed", self._on_offset_x)
        self.settings_row.pack_start(self.offset_x_scale, False, False, 0)

        self.offset_x_label = Gtk.Label(label=f"{self.offset_x}px")
        self.offset_x_label.get_style_context().add_class("chip")
        self.offset_x_label.set_size_request(44, -1)
        self.settings_row.pack_start(self.offset_x_label, False, False, 0)

        y_label_head = Gtk.Label(label="Y")
        y_label_head.get_style_context().add_class("chip")
        self.settings_row.pack_start(y_label_head, False, False, 0)

        offset_y_adj = Gtk.Adjustment(
            value=self.offset_y,
            lower=OFFSET_Y_MIN,
            upper=OFFSET_Y_MAX,
            step_increment=1,
            page_increment=5,
        )
        self.offset_y_scale = Gtk.Scale(
            orientation=Gtk.Orientation.HORIZONTAL, adjustment=offset_y_adj
        )
        self.offset_y_scale.set_draw_value(False)
        self.offset_y_scale.set_size_request(90, -1)
        self.offset_y_scale.get_style_context().add_class("volume-slider")
        self.offset_y_scale.set_tooltip_text("Y offset from top")
        self.offset_y_scale.connect("value-changed", self._on_offset_y)
        self.settings_row.pack_start(self.offset_y_scale, False, False, 0)

        self.offset_y_label = Gtk.Label(label=f"{self.offset_y}px")
        self.offset_y_label.get_style_context().add_class("chip")
        self.offset_y_label.set_size_request(44, -1)
        self.settings_row.pack_start(self.offset_y_label, False, False, 0)

        self.offsets_reset_btn = self._media_button(
            "Reset", self._on_offsets_reset
        )
        self.offsets_reset_btn.set_tooltip_text("Reset position to centre")
        self.settings_row.pack_start(self.offsets_reset_btn, False, False, 0)

        self.settings_panel.pack_start(self.settings_row, False, False, 0)
        self.settings_panel.hide()

        self.expanded_box.pack_start(self.bar_row, False, False, 0)
        self.expanded_box.pack_start(self.apps_panel, False, False, 0)
        self.expanded_box.pack_start(self.settings_panel, False, False, 0)
        self.expanded_box.pack_start(self.notif_box, False, False, 0)
        self.outer.pack_start(self.expanded_box, False, False, 0)

        self.win.connect("destroy", Gtk.main_quit)
        self.win.show_all()
        self.notif_box.hide()
        self.send_box.hide()
        self.expanded_box.hide()

        self._setup_dnd()

        GLib.idle_add(self._initial_layout)

    def _pointer_cursor(self, widget):
        window = widget.get_window()
        if window is not None:
            window.set_cursor(
                Gdk.Cursor.new_from_name(Gdk.Display.get_default(), "pointer")
            )

    def _media_button(self, glyph, handler):
        btn = Gtk.Button(label=glyph)
        btn.set_size_request(36, -1)
        btn.set_relief(Gtk.ReliefStyle.NONE)
        btn.get_style_context().add_class("media-btn")
        btn.connect("clicked", handler)
        return btn

    # ------------------------------------------------------ bluetooth send ----
    def _setup_dnd(self):
        self.win.drag_dest_set(
            Gtk.DestDefaults.ALL,
            [Gtk.TargetEntry.new("text/uri-list", 0, 0)],
            Gdk.DragAction.COPY,
        )
        self.win.connect("drag-motion", self._on_drag_motion)
        self.win.connect("drag-leave", self._on_drag_leave)
        self.win.connect("drag-data-received", self._on_drag_data)

    def _on_drag_motion(self, _widget, context, _x, _y, time):
        if self.fullscreen_hidden:
            return False
        Gdk.drag_status(context, Gdk.DragAction.COPY, time)
        if not self.send_active:
            self._show_send_panel(hint=True)
            self._expand()
        return True

    def _on_drag_leave(self, *_args):
        if not self.send_files:
            self._hide_send_panel()
            self._collapse()
        return False

    def _on_drag_data(self, _widget, _context, _x, _y, data, _info, _time):
        try:
            uris = data.get_uris() or []
        except Exception:  # noqa: BLE001
            uris = []
        files = []
        for uri in uris:
            if not uri.startswith("file://"):
                continue
            path = urllib.parse.unquote(uri[7:])
            if os.path.isfile(path):
                files.append(path)
        if files:
            self._begin_send(files)
        else:
            self._set_send_status("Only local files can be sent")
        return True

    def _paired_devices(self):
        devices = []
        seen = set()
        for query in ("Paired", "Bonded", "Trusted", "Connected"):
            rc, out, _err = run_cmd(["bluetoothctl", "devices", query], timeout=3)
            if rc != 0:
                continue
            for line in out.splitlines():
                match = re.match(r"Device\s+([0-9A-Fa-f:]{17})\s+(.*)", line)
                if not match:
                    continue
                mac = match.group(1).upper()
                if mac in seen:
                    continue
                seen.add(mac)
                name = match.group(2).strip() or mac
                devices.append((name, mac))
        return devices

    def _clear_send_devices(self):
        for child in self.send_devices.get_children():
            self.send_devices.remove(child)

    def _show_send_panel(self, hint=False):
        self.send_active = True
        self.notif_box.hide()
        self.bar_row.hide()
        self.apps_panel.hide()
        self.settings_panel.hide()
        self.media_row.hide()
        self.info_row.hide()
        self.send_header.set_text("Drop files to send via Bluetooth")
        if hint:
            self._clear_send_devices()
        self.send_status_label.set_text("")
        self.send_status_label.hide()
        self.send_cancel.show()
        self.send_box.show_all()
        if hint:
            self.send_status_label.hide()
        self._resize_expanded()

    def _hide_send_panel(self):
        if not self.send_active:
            return
        self.send_active = False
        self.send_files = []
        self.send_mac = None
        self.send_box.hide()
        self._restore_expanded_content()

    def _restore_expanded_content(self):
        self.bar_row.show()
        self.info_row.show_all()
        if self.has_media:
            self.media_row.show_all()
        else:
            self.media_row.hide()
        if self.dnd or (self.prev_notif or 0) > 0:
            self.notif_box.show_all()

    def _set_send_status(self, text):
        self.send_status_label.set_text(text)
        self.send_status_label.set_visible(bool(text))
        self._resize_expanded()

    def _begin_send(self, files):
        self.send_files = files
        if len(files) == 1:
            title = os.path.basename(files[0])
        else:
            title = f"{len(files)} files"
        self.send_header.set_text(title)
        self._clear_send_devices()
        self.send_status_label.set_text("Choose a device")
        self.send_status_label.show()

        devices = self._paired_devices()
        if not devices:
            label = Gtk.Label(label="No paired devices")
            label.get_style_context().add_class("send-status")
            label.set_xalign(0)
            self.send_devices.pack_start(label, False, False, 0)
            open_btn = self._media_button(
                "Open Bluetooth settings", self._on_open_bt_settings
            )
            self.send_devices.pack_start(open_btn, False, False, 0)
        else:
            for name, mac in devices:
                btn = Gtk.Button(label=f"{name}  ·  {mac}")
                btn.set_relief(Gtk.ReliefStyle.NONE)
                btn.get_style_context().add_class("send-device")
                btn.connect(
                    "clicked",
                    lambda _b, m=mac, n=name: self._send_to(m, n),
                )
                self.send_devices.pack_start(btn, False, False, 0)

        self.send_devices.show_all()
        self._show_send_panel()
        self.send_header.set_text(title)
        self._set_send_status("Choose a device")
        self._resize_expanded()

    def _on_open_bt_settings(self, *_args):
        spawn_cmd(["blueman-manager"])
        self._hide_send_panel()
        self._collapse()

    def _on_send_cancel(self, *_args):
        self._hide_send_panel()
        self._collapse()

    def _send_to(self, mac, name):
        self.send_mac = mac
        self._clear_send_devices()
        self.send_header.set_text(f"Sending to {name}")
        self._set_send_status("Sending…")
        files = list(self.send_files)

        def work():
            rc, _out, err = run_cmd(
                ["blueman-sendto", "-d", mac, *files], timeout=1800
            )
            GLib.idle_add(self._send_done, rc, err)

        threading.Thread(target=work, daemon=True).start()

    def _send_done(self, rc, err):
        if rc == 0:
            self._set_send_status("Sent")
        else:
            message = "Send failed"
            if err:
                message = "Send failed: " + err.splitlines()[-1][:60]
            self._set_send_status(message)
        self.auto_timer = GLib.timeout_add(FLASH_MS, self._send_finished)
        return False

    def _send_finished(self):
        self.auto_timer = None
        self._hide_send_panel()
        self._collapse()
        return False

    def _resize_expanded(self):
        if self.expanded:
            tw, th = self._target_size(expanded=True)
            self._animate_to(tw, th)


    # ------------------------------------------------------------- disc ----
    def _make_disc(self, size):
        area = Gtk.DrawingArea()
        area.set_size_request(size, size)
        area.connect("draw", self._draw_disc)
        return area

    def _draw_disc(self, widget, cr):
        width = widget.get_allocated_width()
        height = widget.get_allocated_height()
        radius = max(1.0, min(width, height) / 2.0 - 1.0)

        cr.save()
        cr.translate(width / 2.0, height / 2.0)
        cr.arc(0, 0, radius, 0, 2 * math.pi)
        cr.clip()

        pb = self.art_pixbuf
        if pb is not None:
            pw = pb.get_width()
            ph = pb.get_height()
            scale = (2.0 * radius) / min(pw, ph)
            cr.save()
            cr.rotate(self.angle)
            cr.scale(scale, scale)
            Gdk.cairo_set_source_pixbuf(cr, pb, -pw / 2.0, -ph / 2.0)
            cr.paint()
            cr.restore()
        else:
            cr.set_source_rgb(0.09, 0.09, 0.12)
            cr.arc(0, 0, radius, 0, 2 * math.pi)
            cr.fill()
            for frac in (0.88, 0.72, 0.56, 0.40):
                cr.arc(0, 0, radius * frac, 0, 2 * math.pi)
                cr.set_source_rgba(0.65, 0.65, 0.78, 0.22)
                cr.set_line_width(0.8)
                cr.stroke()

        # center hole
        cr.set_source_rgba(0.06, 0.06, 0.08, 0.95)
        cr.arc(0, 0, radius * 0.20, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgba(0.75, 0.75, 0.85, 0.35)
        cr.arc(0, 0, radius * 0.20, 0, 2 * math.pi)
        cr.set_line_width(0.8)
        cr.stroke()

        # outer rim
        cr.set_source_rgba(0.75, 0.42, 0.65, 0.75)
        cr.arc(0, 0, radius - 0.6, 0, 2 * math.pi)
        cr.set_line_width(1.1)
        cr.stroke()
        cr.restore()

    def _spin_tick(self):
        if self.media_status == "Playing" and self.has_media:
            self.angle = (self.angle + 0.05) % (2 * math.pi)
            if self.disc_small.get_visible():
                self.disc_small.queue_draw()
            if self.disc_big.get_visible():
                self.disc_big.queue_draw()
        return True

    def _set_art(self, pixbuf):
        try:
            w = pixbuf.get_width()
            h = pixbuf.get_height()
            side = min(w, h)
            pixbuf = pixbuf.new_subpixbuf((w - side) // 2, (h - side) // 2, side, side)
            pixbuf = pixbuf.scale_simple(128, 128, GdkPixbuf.InterpType.BILINEAR)
        except Exception:  # noqa: BLE001
            return False
        self.art_pixbuf = pixbuf
        self.disc_small.queue_draw()
        self.disc_big.queue_draw()
        return False

    def _load_art(self, url):
        self.art_pixbuf = None
        self.disc_small.queue_draw()
        self.disc_big.queue_draw()
        if not url:
            return
        if url.startswith("file://"):
            path = urllib.parse.unquote(url[7:])
            try:
                self._set_art(GdkPixbuf.Pixbuf.new_from_file(path))
            except Exception:  # noqa: BLE001
                pass
            return

        def work():
            try:
                os.makedirs(ART_CACHE_DIR, exist_ok=True)
                digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
                path = os.path.join(ART_CACHE_DIR, digest + ".img")
                if not os.path.exists(path):
                    urllib.request.urlretrieve(url, path)
                pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
                GLib.idle_add(self._set_art, pixbuf)
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=work, daemon=True).start()

    def _resize_collapsed(self):
        if not self.expanded:
            tw, th = self._target_size(expanded=False)
            self._animate_to(tw, th)
        return False

    def _initial_layout(self):
        self.controls_done = True
        w, h = self._target_size(expanded=False)
        self._apply_size(w, h)
        self._refresh_clock()
        self._poll_media()
        self._poll_volume()
        self._poll_bluetooth()
        self._poll_notifications()
        self._poll_ssh()
        self._poll_stats()
        self._start_weather_thread()
        self._start_notif_monitor()
        self._watch_fullscreen()

        GLib.timeout_add_seconds(1, self._tick)
        GLib.timeout_add(300, self._watch_fullscreen)
        GLib.timeout_add_seconds(1, self._poll_notifications)
        GLib.timeout_add_seconds(2, self._poll_stats)
        GLib.timeout_add_seconds(8, self._poll_bluetooth)
        GLib.timeout_add(1500, self._media_loop)
        GLib.timeout_add_seconds(900, self._start_weather_thread)
        GLib.timeout_add(20, self._spin_tick)
        return False

    # ------------------------------------------------------------ geometry ----
    def _natural_size(self, widget):
        _min, nat = widget.get_preferred_size()
        return nat.width, nat.height

    def _target_size(self, expanded):
        widget = self.expanded_box if expanded else self.collapsed
        if expanded and not widget.get_visible():
            widget.show()
            w, h = self._natural_size(widget)
            widget.hide()
        else:
            w, h = self._natural_size(widget)
        if not expanded:
            w = max(w, 140)
            h = max(h, PILL_H)
        else:
            w = max(w, EXPANDED_MIN_WIDTH)
            if EXPANDED_MAX_WIDTH > 0:
                w = min(w, EXPANDED_MAX_WIDTH)
        # small safety margin around the measured content
        return int(w + 8), int(h + 4)

    def _clamp_offsets(self, x, y):
        return (
            max(OFFSET_X_MIN, min(OFFSET_X_MAX, int(x))),
            max(OFFSET_Y_MIN, min(OFFSET_Y_MAX, int(y))),
        )

    def _load_offsets(self):
        def env_int(name):
            try:
                return int(os.environ.get(name, "0"))
            except ValueError:
                return 0

        x = env_int("PYNOTH_OFFSET_X")
        y = env_int("PYNOTH_OFFSET_Y")
        try:
            with open(SETTINGS_PATH) as fh:
                data = json.load(fh)
            x = int(data.get("offset_x", x))
            y = int(data.get("offset_y", y))
        except Exception:
            pass
        return self._clamp_offsets(x, y)

    def _save_settings(self):
        self._save_timer = None
        try:
            os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
            with open(SETTINGS_PATH, "w") as fh:
                json.dump(
                    {"offset_x": self.offset_x, "offset_y": self.offset_y}, fh
                )
        except OSError:
            pass
        return False

    def _schedule_save_settings(self):
        if self._save_timer is not None:
            GLib.source_remove(self._save_timer)
        self._save_timer = GLib.timeout_add(400, self._save_settings)

    def _on_gear_click(self, *_args):
        if self.settings_panel.get_visible():
            self.settings_panel.hide()
        else:
            self.settings_panel.show()
            self.settings_row.show_all()
        GLib.idle_add(self._resize_expanded)

    def _on_offset_x(self, _scale):
        if self._settings_sync:
            return
        self.offset_x = int(round(self.offset_x_scale.get_value()))
        self.offset_x_label.set_text(f"{self.offset_x}px")
        self._apply_size(self.cur_w, self.cur_h)
        self._schedule_save_settings()

    def _on_offset_y(self, _scale):
        if self._settings_sync:
            return
        self.offset_y = int(round(self.offset_y_scale.get_value()))
        self.offset_y_label.set_text(f"{self.offset_y}px")
        self._apply_size(self.cur_w, self.cur_h)
        self._schedule_save_settings()

    def _on_offsets_reset(self, *_args):
        self._settings_sync = True
        self.offset_x_scale.set_value(0)
        self.offset_y_scale.set_value(0)
        self._settings_sync = False
        self.offset_x = 0
        self.offset_y = 0
        self.offset_x_label.set_text("0px")
        self.offset_y_label.set_text("0px")
        self._apply_size(self.cur_w, self.cur_h)
        self._save_settings()

    def _apply_size(self, w, h):
        w = max(int(w), 1)
        h = max(int(h), 1)
        self.cur_w, self.cur_h = w, h
        self.win.resize(w, h)
        left = (self.screen_w - w) // 2 + self.offset_x
        left = max(0, min(left, max(0, self.screen_w - w)))
        right = max(0, self.screen_w - left - w)
        GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.LEFT, left)
        GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.RIGHT, right)
        GtkLayerShell.set_margin(
            self.win, GtkLayerShell.Edge.TOP, 3 + self.offset_y
        )

    def _animate_to(self, tw, th, done=None):
        if self.anim_timer is not None:
            GLib.source_remove(self.anim_timer)
            self.anim_timer = None
        sw, sh = self.cur_w, self.cur_h
        start = time.monotonic()
        dur = ANIM_MS / 1000.0

        def step():
            t = min(1.0, (time.monotonic() - start) / dur)
            e = 1.0 - (1.0 - t) ** 3
            self._apply_size(sw + (tw - sw) * e, sh + (th - sh) * e)
            if t >= 1.0:
                self.anim_timer = None
                if done is not None:
                    done()
                return False
            return True

        self.anim_timer = GLib.timeout_add(15, step)

    # ----------------------------------------------------------- fullscreen ----
    def _watch_fullscreen(self):
        rc, out, _err = run_cmd(["hyprctl", "-j", "activeworkspace"], timeout=1.5)
        hidden = self.fullscreen_hidden
        if rc == 0 and out:
            try:
                hidden = bool(json.loads(out).get("hasfullscreen", False))
            except (ValueError, TypeError):
                hidden = self.fullscreen_hidden
        rc2, out2, _err2 = run_cmd(["hyprctl", "layers"], timeout=1.0)
        was_open = self.swaync_open
        if rc2 == 0 and out2:
            self.swaync_open = (
                "swaync-control-center" in out2
                or "swaync-notification-window" in out2
            )
        if self.swaync_open:
            hidden = False
        self._set_fullscreen_hidden(hidden)
        if (
            was_open
            and not self.swaync_open
            and self.expanded
            and not self.hovering
            and not self.send_active
            and self.auto_timer is None
        ):
            self._collapse()
        elif self.swaync_open and not self.expanded and not self.fullscreen_hidden:
            self._cancel_auto()
            self._expand()
        return True

    def _set_fullscreen_hidden(self, hidden):
        if hidden == self.fullscreen_hidden:
            return
        self.fullscreen_hidden = hidden
        if hidden:
            self.hovering = False
            self._cancel_auto()
            if self.hover_timer is not None:
                GLib.source_remove(self.hover_timer)
                self.hover_timer = None
            if self.anim_timer is not None:
                GLib.source_remove(self.anim_timer)
                self.anim_timer = None
            self.expanded = False
            self.expanded_box.hide()
            self.collapsed.show()
            w, h = self._target_size(expanded=False)
            self._apply_size(w, h)
            self.win.hide()
        else:
            self.expanded = False
            self.expanded_box.hide()
            self.collapsed.show()
            w, h = self._target_size(expanded=False)
            self._apply_size(w, h)
            self.win.show()

    # -------------------------------------------------------------- expand ----
    def _expand(self):
        if self.expanded or self.fullscreen_hidden:
            return
        self.expanded = True
        tw, th = self._target_size(expanded=True)

        def reveal():
            self.collapsed.hide()
            self.expanded_box.show()

        self._animate_to(tw, th, reveal)

    def _collapse(self):
        if not self.expanded:
            return
        self.expanded = False
        self.apps_panel.hide()
        self.settings_panel.hide()
        self._apps_name_shown = set()
        for entry in self._app_entries.values():
            entry["name"].hide()
        self.expanded_box.hide()
        self.collapsed.show()
        tw, th = self._target_size(expanded=False)
        self._animate_to(tw, th)

    def _flash(self, ms=None):
        if self.fullscreen_hidden:
            return
        if ms is None:
            ms = FLASH_MS
        self._cancel_auto()
        self._expand()
        self.auto_timer = GLib.timeout_add(ms, self._auto_collapse)

    def _auto_collapse(self):
        self.auto_timer = None
        if self.send_active or self.swaync_open:
            return False
        self._collapse()
        return False

    def _cancel_auto(self):
        if self.auto_timer is not None:
            GLib.source_remove(self.auto_timer)
            self.auto_timer = None

    def _on_enter(self, *_args):
        self.hovering = True
        self._cancel_auto()
        if self.hover_timer is not None:
            GLib.source_remove(self.hover_timer)
            self.hover_timer = None
        self._expand()
        return False

    def _on_leave(self, _widget, event):
        if event.detail == Gdk.NotifyType.INFERIOR:
            return False
        self.hovering = False
        if self.hover_timer is not None:
            GLib.source_remove(self.hover_timer)
        self.hover_timer = GLib.timeout_add(HOVER_COLLAPSE_MS, self._hover_collapse)
        return False

    def _hover_collapse(self):
        self.hover_timer = None
        if not self.hovering and not self.send_active and not self.swaync_open:
            self._collapse()
        return False

    def _on_notif_click(self, _widget, event):
        if event.button == 1:
            spawn_cmd(["swaync-client", "-op"])
            return True
        return False

    def _on_volume_click(self, _widget, event):
        if event.button == 1:
            spawn_cmd(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"])
            GLib.timeout_add(120, self._refresh_volume)
            return True
        if event.button == 3:
            spawn_cmd(["pavucontrol"])
            return True
        return False

    def _on_volume_scroll(self, _widget, event):
        step = None
        if event.direction == Gdk.ScrollDirection.UP:
            step = "5%+"
        elif event.direction == Gdk.ScrollDirection.DOWN:
            step = "5%-"
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            delta = getattr(event, "delta_y", 0.0)
            if delta < 0:
                step = "5%+"
            elif delta > 0:
                step = "5%-"
        if step is None:
            return False
        spawn_cmd(
            [
                "wpctl",
                "set-volume",
                "-l",
                "1.0",
                "@DEFAULT_AUDIO_SINK@",
                step,
            ]
        )
        GLib.timeout_add(120, self._refresh_volume)
        return True

    def _on_bt_click(self, _widget, event):
        if event.button != 1:
            return False
        if not self._bt_powered():
            spawn_cmd(["bluetoothctl", "power", "on"])
            GLib.timeout_add(300, self._refresh_bt)
        else:
            spawn_cmd(["blueman-manager"])
        return True

    def _refresh_volume(self):
        self._poll_volume()
        return False

    def _bt_powered(self):
        rc, out, _err = run_cmd(["bluetoothctl", "show"], timeout=1.0)
        return rc == 0 and bool(re.search(r"Powered:\s+yes\b", out))

    def _poll_bluetooth(self):
        rc, out, _err = run_cmd(["bluetoothctl", "show"], timeout=1.0)
        if rc != 0 or "Powered:" not in out:
            icon = "󰂲"
            tip = "Bluetooth unavailable"
        elif "Powered: yes" in out:
            connected = (
                run_cmd(["bluetoothctl", "devices", "Connected"], timeout=1.0)[1]
                .strip()
            )
            icon = "󰂱" if connected else "󰂯"
            tip = "Bluetooth connected" if connected else "Bluetooth on"
        else:
            icon = "󰂲"
            tip = "Bluetooth off"
        self.bt_chip.set_text(icon)
        self.bt_chip.set_tooltip_text(tip)
        self.bt_box.set_tooltip_text(tip)
        return True

    def _refresh_bt(self):
        self._poll_bluetooth()
        return False

    # ---------------------------------------------------------------- data ----
    def _tick(self):
        self._refresh_clock()
        self._poll_ssh()
        return True

    def _poll_ssh(self):
        rc, out, _err = run_cmd(
            ["ss", "-Htn", "state", "established", f"( sport = :{SSH_PORT} )"],
            timeout=1.0,
        )
        peers = []
        if rc == 0 and out:
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 4:
                    peers.append(parts[-1])
        connected = bool(peers)
        if connected:
            tip = "SSH connected · " + ", ".join(peers[:3])
            if len(peers) > 3:
                tip += f" +{len(peers) - 3} more"
        else:
            tip = "No SSH connections"
        changed = connected != self.ssh_connected or peers != self.ssh_peers
        self.ssh_connected = connected
        self.ssh_peers = peers
        for widget in (self.ssh_dot, self.ssh_chip):
            widget.set_tooltip_text(tip)
            widget.set_visible(connected)
        if changed:
            if self.expanded:
                GLib.idle_add(self._resize_expanded)
            else:
                GLib.idle_add(self._resize_collapsed)
        return True

    def _refresh_clock(self):
        self.clock.set_text(time.strftime(CLOCK_FMT).lstrip("0"))

    def _media_loop(self):
        self._poll_media()
        self._poll_volume()
        return True

    def _poll_media(self):
        rc, out, _err = run_cmd(
            [
                "playerctl",
                "metadata",
                "--format",
                "{{status}}\n{{artist}}\n{{title}}\n{{mpris:artUrl}}",
            ]
        )
        if rc != 0 or not out:
            status, artist, title, art_url = "Stopped", "", "", ""
        else:
            lines = out.splitlines()
            status = lines[0].strip() if len(lines) > 0 else "Stopped"
            artist = lines[1].strip() if len(lines) > 1 else ""
            title = lines[2].strip() if len(lines) > 2 else ""
            art_url = lines[3].strip() if len(lines) > 3 else ""

        self.media_status = status
        self.has_media = bool(title)

        was_visible = self.disc_small.get_visible()
        if title:
            self.media_title.set_text(
                title if len(title) <= 12 else title[:11] + "…"
            )
            artist_text = artist or "Unknown artist"
            self.media_artist.set_text(
                artist_text
                if len(artist_text) <= 12
                else artist_text[:11] + "…"
            )
            if not self.send_active:
                self.media_row.show()
            self.disc_small.show()
            self.disc_big.show()
        else:
            self.media_title.set_text("No media")
            self.media_artist.set_text("")
            if not self.send_active:
                self.media_row.hide()
            self.disc_small.hide()
            self.disc_big.hide()
            self.media_status = "Stopped"
            self.art_url = None
            if self.art_pixbuf is not None:
                self.art_pixbuf = None
                self.disc_small.queue_draw()
                self.disc_big.queue_draw()

        if art_url != (self.art_url or ""):
            self.art_url = art_url
            self._load_art(art_url)

        if was_visible != self.disc_small.get_visible():
            GLib.idle_add(self._resize_collapsed)

        self.btn_play.set_label("󰏤" if status == "Playing" else "󰐊")

        # Media changes never expand the island; only new notifications do.
        self.prev_media = (status, artist, title, art_url)

    def _on_volume_slider(self, _scale):
        if self._volume_sync:
            return
        value = int(round(self.volume_scale.get_value()))
        spawn_cmd(
            [
                "wpctl",
                "set-volume",
                "-l",
                "1.0",
                "@DEFAULT_AUDIO_SINK@",
                f"{value}%",
            ]
        )

    def _on_eye_click(self, *_args):
        if os.path.exists(EYE_SCRIPT):
            spawn_cmd([EYE_SCRIPT, "toggle"])
        elif self.eye_on:
            spawn_cmd(
                [
                    "bash",
                    "-c",
                    "hyprsunset -i >/dev/null 2>&1 & sleep 0.3; pkill -x hyprsunset",
                ]
            )
        else:
            spawn_cmd(["hyprsunset", "-t", "4500"])
        GLib.timeout_add(400, self._refresh_eye)

    def _refresh_eye(self):
        self._poll_eye()
        return False

    def _read_text(self, path):
        try:
            with open(path) as fh:
                return fh.read().strip()
        except OSError:
            return ""

    def _poll_stats(self):
        self._poll_cpu()
        self._poll_apps()
        self._poll_eye()
        self._poll_gpu_async()
        return True

    def _poll_cpu(self):
        current = None
        for line in self._read_text("/proc/stat").splitlines():
            if line.startswith("cpu "):
                try:
                    values = [int(x) for x in line.split()[1:]]
                except ValueError:
                    return
                if len(values) >= 5:
                    current = (sum(values), sum(values) - values[3] - values[4])
                break
        if current is None:
            return
        pct_text = "--%"
        if self._cpu_prev is not None:
            d_total = current[0] - self._cpu_prev[0]
            d_busy = current[1] - self._cpu_prev[1]
            if d_total > 0:
                pct_text = f"{round(100 * d_busy / d_total)}%"
        self._cpu_prev = current
        text = f"CPU{pct_text}"
        tip = f"CPU usage {pct_text}"
        temp = self._read_cpu_temp()
        if temp is not None:
            text += f" {temp}°"
            tip += f" · package {temp}°C"
        self.cpu_chip.set_text(text)
        self.cpu_chip.set_tooltip_text(tip)

    def _read_cpu_temp(self):
        try:
            hwmon_root = "/sys/class/hwmon"
            for entry in sorted(os.listdir(hwmon_root)):
                base = os.path.join(hwmon_root, entry)
                if self._read_text(os.path.join(base, "name")) != "coretemp":
                    continue
                fallback = ""
                for name in sorted(os.listdir(base)):
                    if not (name.startswith("temp") and name.endswith("_label")):
                        continue
                    label = self._read_text(os.path.join(base, name))
                    raw = self._read_text(
                        os.path.join(base, name[: -len("_label")] + "_input")
                    )
                    if not raw:
                        continue
                    if "Package" in label:
                        return round(int(raw) / 1000)
                    if not fallback:
                        fallback = raw
                if fallback:
                    return round(int(fallback) / 1000)
        except (OSError, ValueError):
            pass
        try:
            thermal_root = "/sys/class/thermal"
            for entry in sorted(os.listdir(thermal_root)):
                if not entry.startswith("thermal_zone"):
                    continue
                base = os.path.join(thermal_root, entry)
                if self._read_text(os.path.join(base, "type")) == "x86_pkg_temp":
                    raw = self._read_text(os.path.join(base, "temp"))
                    if raw:
                        return round(int(raw) / 1000)
        except (OSError, ValueError):
            pass
        return None

    def _scan_desktop_icons(self):
        icons = {}
        dirs = []
        data_home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser(
            "~/.local/share"
        )
        dirs.append(os.path.join(data_home, "applications"))
        data_dirs = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
        for base in data_dirs.split(":"):
            if base:
                dirs.append(os.path.join(base, "applications"))
        for directory in dirs:
            try:
                entries = sorted(os.listdir(directory))
            except OSError:
                continue
            for entry in entries:
                if not entry.endswith(".desktop"):
                    continue
                fields = {}
                try:
                    with open(
                        os.path.join(directory, entry), errors="ignore"
                    ) as fh:
                        for line in fh:
                            line = line.strip()
                            if "=" in line and not line.startswith("["):
                                key, value = line.split("=", 1)
                                fields[key.strip()] = value.strip()
                except OSError:
                    continue
                icon = fields.get("Icon", "")
                if not icon:
                    continue
                keys = [entry[: -len(".desktop")]]
                if fields.get("StartupWMClass"):
                    keys.append(fields["StartupWMClass"])
                for token in fields.get("Exec", "").split():
                    if token == "env" or ("=" in token and "/" not in token):
                        continue
                    prog = os.path.basename(token.strip('"'))
                    if prog:
                        keys.append(prog)
                    break
                for key in keys:
                    icons.setdefault(key, icon)
                    icons.setdefault(key.lower(), icon)
        return icons

    def _cap_pixbuf(self, pixbuf, max_size=20):
        if pixbuf is None:
            return None
        width = pixbuf.get_width()
        height = pixbuf.get_height()
        largest = max(width, height)
        if largest <= max_size:
            return pixbuf
        scale = max_size / largest
        return pixbuf.scale_simple(
            max(1, round(width * scale)),
            max(1, round(height * scale)),
            GdkPixbuf.InterpType.BILINEAR,
        )

    def _default_apps_image(self):
        theme = Gtk.IconTheme.get_default()
        for name in (
            "view-app-grid-symbolic",
            "view-app-grid",
            "org.gnome.Application",
        ):
            try:
                if theme.has_icon(name):
                    return Gtk.Image.new_from_pixbuf(
                        self._cap_pixbuf(theme.load_icon(name, 16, 0), 16)
                    )
            except Exception:
                continue
        image = Gtk.Image()
        image.set_from_icon_name("application-x-executable", Gtk.IconSize.DND)
        image.set_pixel_size(16)
        return image

    def _app_icon_image(self, cls, pretty):
        if self._desktop_icons is None:
            self._desktop_icons = self._scan_desktop_icons()
        icons = self._desktop_icons
        candidates = []
        for cand in (icons.get(cls), icons.get(cls.lower())):
            if cand:
                candidates.append(cand)
        candidates.extend([cls, cls.lower(), pretty.lower()])
        lower_cls = cls.lower()
        for key, icon in icons.items():
            if len(key) >= 4 and key.lower() in lower_cls and icon not in candidates:
                candidates.append(icon)
                break
        theme = Gtk.IconTheme.get_default()
        for cand in candidates:
            if not cand:
                continue
            try:
                if os.path.isfile(cand):
                    pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                        cand, 20, 20, True
                    )
                    return Gtk.Image.new_from_pixbuf(
                        self._cap_pixbuf(pixbuf, 20)
                    )
                if theme.has_icon(cand):
                    return Gtk.Image.new_from_pixbuf(
                        self._cap_pixbuf(theme.load_icon(cand, 20, 0), 20)
                    )
            except Exception:
                continue
        try:
            return Gtk.Image.new_from_pixbuf(
                self._cap_pixbuf(
                    theme.load_icon("application-x-executable", 20, 0), 20
                )
            )
        except Exception:
            image = Gtk.Image()
            image.set_from_icon_name("application-x-executable", Gtk.IconSize.DND)
            image.set_pixel_size(20)
            return image

    def _make_app_entry(self, cls, pretty, pids, tooltip):
        event_box = Gtk.EventBox()
        event_box.set_visible_window(False)
        event_box.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        event_box.set_tooltip_text(tooltip)
        event_box.connect("realize", self._pointer_cursor)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        image = self._app_icon_image(cls, pretty)
        image.set_size_request(22, 22)
        image.set_halign(Gtk.Align.CENTER)
        inner.pack_start(image, False, False, 0)
        name_label = Gtk.Label(label=pretty)
        name_label.get_style_context().add_class("chip")
        name_label.set_halign(Gtk.Align.CENTER)
        name_label.set_no_show_all(True)
        if cls in self._apps_name_shown:
            name_label.show()
        else:
            name_label.hide()
        inner.pack_start(name_label, False, False, 0)
        event_box.add(inner)
        event_box.connect(
            "button-press-event",
            self._on_app_button,
            cls,
            pretty,
            list(pids),
        )
        self._app_entries[cls] = {
            "widget": event_box,
            "name": name_label,
            "pids": list(pids),
        }
        return event_box

    def _on_apps_btn_click(self, _widget, event):
        if event.button != 1:
            return False
        if self.apps_panel.get_visible():
            self.apps_panel.hide()
            self._apps_name_shown = set()
            for entry in self._app_entries.values():
                entry["name"].hide()
        else:
            self.apps_panel.show()
            self.apps_icon_row.show_all()
        GLib.idle_add(self._resize_expanded)
        return True

    def _on_app_button(self, _widget, event, cls, pretty, pids):
        if event.button == 1:
            entry = self._app_entries.get(cls)
            if entry:
                now_visible = not entry["name"].get_visible()
                for other_cls, other in self._app_entries.items():
                    other["name"].set_visible(
                        now_visible and other_cls == cls
                    )
                self._apps_name_shown = {cls} if now_visible else set()
                GLib.idle_add(self._resize_expanded)
            return True
        if event.button == 3:
            menu = Gtk.Menu()
            item = Gtk.MenuItem(label=f"Close {pretty}")
            item.connect(
                "activate", lambda *_: self._close_app(list(pids))
            )
            menu.append(item)
            menu.show_all()
            menu.popup_at_widget(
                _widget,
                Gdk.Gravity.SOUTH_WEST,
                Gdk.Gravity.NORTH_WEST,
                event if isinstance(event, Gdk.Event) else None,
            )
            return True
        return False

    def _close_app(self, pids):
        for pid in sorted(set(pids)):
            if pid and pid > 1:
                spawn_cmd(["kill", str(pid)])
        GLib.timeout_add(600, self._refresh_apps)

    def _refresh_apps(self):
        self._poll_apps()
        return False

    def _poll_apps(self):
        pretty = {
            "brave-browser": "Brave",
            "discord": "Discord",
            "kitty": "Terminal",
            "com-opentune-desktop-MainKt": "OpenTune",
            "code": "VS Code",
            "org.gnome.Nautilus": "Files",
            "nautilus": "Files",
            "steam": "Steam",
        }
        rc, out, _err = run_cmd(["hyprctl", "-j", "activewindow"], timeout=1.0)
        active_ws = None
        if rc == 0 and out:
            try:
                active_ws = json.loads(out).get("workspace", {}).get("id")
            except (ValueError, AttributeError):
                active_ws = None
        rc, out, _err = run_cmd(["hyprctl", "-j", "clients"], timeout=1.0)
        if rc != 0 or not out:
            return
        try:
            clients = json.loads(out)
        except ValueError:
            return
        groups = {}
        for client in clients:
            ws = client.get("workspace", {}).get("id")
            if active_ws is not None and ws == active_ws:
                continue
            cls = client.get("class") or "?"
            title = client.get("title") or ""
            group = groups.setdefault(
                cls,
                {
                    "pretty": pretty.get(cls) or cls.rsplit(".", 1)[-1] or cls,
                    "pids": [],
                    "wss": [],
                    "details": [],
                },
            )
            if client.get("pid"):
                group["pids"].append(client["pid"])
            group["wss"].append(ws)
            group["details"].append(f"ws {ws} — {title}")
        for cls, group in groups.items():
            entry = self._app_entries.get(cls)
            if entry:
                entry["widget"].set_tooltip_text(
                    group["pretty"]
                    + "\n"
                    + "\n".join(group["details"])
                    + "\nClick: show name · Right-click: close"
                )
        self.apps_count.set_text(str(len(groups)))
        self.apps_btn.set_tooltip_text(
            f"Background apps ({len(groups)}) — click to show"
        )
        signature = tuple(
            (
                cls,
                tuple(sorted(set(group["pids"]))),
                tuple(sorted(set(group["wss"])) ),
            )
            for cls, group in groups.items()
        )
        if signature == self._apps_signature:
            return
        self._apps_signature = signature
        for child in list(self.apps_icon_row.get_children()):
            child.destroy()
        self._app_entries = {}
        if not groups:
            empty = Gtk.Label(label="▦ none")
            empty.get_style_context().add_class("chip")
            empty.set_tooltip_text("No background apps")
            self.apps_icon_row.pack_start(empty, False, False, 0)
        else:
            for cls, group in groups.items():
                tooltip = (
                    group["pretty"]
                    + "\n"
                    + "\n".join(group["details"])
                    + "\nClick: show name · Right-click: close"
                )
                self.apps_icon_row.pack_start(
                    self._make_app_entry(
                        cls, group["pretty"], group["pids"], tooltip
                    ),
                    False,
                    False,
                    0,
                )
        self.apps_icon_row.show_all()
        GLib.idle_add(self._resize_expanded)

    def _poll_gpu_async(self):
        if self._gpu_busy:
            return
        self._gpu_busy = True

        def work():
            rc, out, _err = run_cmd(
                [
                    "nvidia-smi",
                    "--query-gpu=utilization.gpu,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                timeout=3.0,
            )
            GLib.idle_add(self._set_gpu, rc, out)

        threading.Thread(target=work, daemon=True).start()

    def _set_gpu(self, rc, out):
        self._gpu_busy = False
        text = "GPU --%"
        tip = "GPU usage unavailable"
        if rc == 0 and out:
            first = out.splitlines()[0] if out.splitlines() else ""
            parts = [p.strip() for p in first.split(",")]
            if len(parts) >= 2:
                try:
                    util = int(parts[0])
                    temp = int(parts[1])
                except ValueError:
                    util = temp = None
                if util is not None:
                    text = f"GPU{util}% {temp}°"
                    tip = f"GPU usage {util}% · {temp}°C"
        self.gpu_chip.set_text(text)
        self.gpu_chip.set_tooltip_text(tip)
        return False

    def _poll_eye(self):
        rc, _out, _err = run_cmd(["pgrep", "-x", "hyprsunset"], timeout=0.5)
        on = rc == 0
        self.eye_on = on
        ctx = self.eye_btn.get_style_context()
        if on:
            ctx.add_class("eye-on")
            self.eye_btn.set_tooltip_text(
                "Eye protection · on (click to turn off)"
            )
        else:
            ctx.remove_class("eye-on")
            self.eye_btn.set_tooltip_text(
                "Eye protection · off (click to turn on)"
            )
        return True

    def _poll_volume(self):
        rc, out, _err = run_cmd(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
        if rc != 0 or not out:
            self.volume_chip.set_text("󰕾 --%")
            return
        muted = "[MUTED]" in out
        try:
            value = float(out.split()[1])
        except (IndexError, ValueError):
            return
        pct = round(value * 100)
        icon = "󰝟" if muted else "󰕾"
        self.volume_chip.set_text(f"{icon} {pct}%")
        self._volume_sync = True
        self.volume_scale.set_value(pct)
        self._volume_sync = False

        # Volume changes never expand the island.
        self.prev_volume = pct

    def _poll_notifications(self):
        # swaync-client blocks forever when the daemon is down, which stalls
        # the GTK main loop and freezes the island. Skip polling if it is not
        # running, and keep the calls short in case it stops responding.
        if run_cmd(["pgrep", "-x", "swaync"], timeout=0.3)[0] != 0:
            self.notif_chip.set_text("󰂚 0")
            self.collapsed_notif.set_text("󰂚")
            self.collapsed_notif.get_style_context().remove_class("has-notif")
            self.notif_box.hide()
            return True

        rc, out, _err = run_cmd(["swaync-client", "-c"], timeout=0.5)
        if rc != 0 or not out.strip():
            return True
        try:
            count = int(out.strip())
        except ValueError:
            return True

        _rc, dnd_out, _e = run_cmd(["swaync-client", "-D"], timeout=0.5)
        dnd_out = dnd_out.strip().lower()
        if _rc == 0 and dnd_out in ("true", "false"):
            self.dnd = dnd_out == "true"
        dnd = self.dnd

        if dnd:
            self.notif_chip.set_text("󰂛 DND")
        else:
            self.notif_chip.set_text(f"󰂚 {count}")

        ctxn = self.collapsed_notif.get_style_context()
        ctxn.remove_class("has-notif")
        if count > 0 and not dnd:
            self.collapsed_notif.set_text(f"󰂚 {count}")
            ctxn.add_class("has-notif")
        elif dnd:
            self.collapsed_notif.set_text("󰂛")
            ctxn.add_class("has-notif")
        else:
            self.collapsed_notif.set_text("󰂚")

        if count == 0:
            if not self.send_active:
                self.notif_box.hide()

        if (
            self.prev_notif is not None
            and count > self.prev_notif
            and not dnd
            and not self.notif_monitor_ready
        ):
            self._flash()
        self.prev_notif = count
        return True

    def _start_notif_monitor(self):
        if open_dbus_connection is None:
            return
        threading.Thread(target=self._notif_monitor_loop, daemon=True).start()

    def _notif_monitor_loop(self):
        try:
            conn = open_dbus_connection(bus="SESSION")
            address = DBusAddress(
                "/org/freedesktop/DBus",
                bus_name="org.freedesktop.DBus",
                interface="org.freedesktop.DBus.Monitoring",
            )
            request = new_method_call(
                address,
                "BecomeMonitor",
                "asu",
                (
                    ["interface='org.freedesktop.Notifications',member='Notify'"],
                    0,
                ),
            )
            conn.send_and_get_reply(request)
            self.notif_monitor_ready = True
        except Exception as exc:  # noqa: BLE001
            print(
                f"dynamic-island: notification monitor failed: {exc}",
                file=sys.stderr,
            )
            return

        while True:
            try:
                message = conn.receive(timeout=5)
            except TimeoutError:
                continue
            except Exception as exc:  # noqa: BLE001
                print(
                    f"dynamic-island: notification monitor stopped: {exc}",
                    file=sys.stderr,
                )
                return
            if message.header.message_type != MessageType.method_call:
                continue
            fields = message.header.fields
            if fields.get(HeaderFields.interface) != "org.freedesktop.Notifications":
                continue
            if fields.get(HeaderFields.member) != "Notify":
                continue
            try:
                (
                    app_name,
                    _replaces_id,
                    app_icon,
                    summary,
                    body,
                    _actions,
                    hints,
                    _expire_timeout,
                ) = message.body
            except Exception:  # noqa: BLE001
                continue
            icon = app_icon or hint_string(
                hints, "image-path", "image_path", "desktop-entry"
            )
            GLib.idle_add(self._show_notification, app_name, summary, body, icon)

    def _set_notif_icon(self, icon):
        pixbuf = None
        if icon:
            if icon.startswith("file://"):
                icon = urllib.parse.unquote(icon[7:])
            if os.path.isabs(icon):
                try:
                    pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                        icon, 26, 26, True
                    )
                except Exception:  # noqa: BLE001
                    pixbuf = None
            else:
                try:
                    pixbuf = Gtk.IconTheme.get_default().load_icon(icon, 26, 0)
                except Exception:  # noqa: BLE001
                    pixbuf = None
        if pixbuf is None:
            try:
                pixbuf = Gtk.IconTheme.get_default().load_icon(
                    "dialog-information-symbolic", 26, 0
                )
            except Exception:  # noqa: BLE001
                pixbuf = None
        if pixbuf is not None:
            self.notif_icon.set_from_pixbuf(pixbuf)
        else:
            self.notif_icon.set_from_icon_name(
                "dialog-information-symbolic", Gtk.IconSize.DND
            )

    def _show_notification(self, app_name, summary, body, icon):
        if not self.notif_monitor_ready or self.dnd:
            return False
        app_name = " ".join(strip_markup(app_name).split())
        summary = " ".join(strip_markup(summary).split())
        body = " ".join(strip_markup(body).split())
        if len(app_name) > 24:
            app_name = app_name[:23] + "…"
        if len(summary) > 42:
            summary = summary[:41] + "…"
        if len(body) > 100:
            body = body[:99] + "…"
        self.notif_app.set_text(app_name)
        self.notif_app.set_visible(bool(app_name))
        self.notif_title.set_text(summary or "Notification")
        self.notif_body.set_text(body)
        self.notif_body.set_visible(bool(body))
        self._set_notif_icon(icon)
        self.notif_box.show_all()
        self.notif_app.set_visible(bool(app_name))
        self.notif_body.set_visible(bool(body))
        self._flash()
        return False

    def _start_weather_thread(self):
        threading.Thread(target=self._fetch_weather, daemon=True).start()
        return True

    def _fetch_weather(self):
        if not WEATHER_SCRIPT or not os.path.exists(WEATHER_SCRIPT):
            return
        try:
            rc, out, _err = run_cmd(["/usr/bin/python3", WEATHER_SCRIPT], timeout=25)
            if rc != 0 or not out:
                return
            data = json.loads(out)
            text = " ".join(str(data.get("text", "")).split())[:16]
            if text:
                GLib.idle_add(self._set_weather, text)
        except Exception:  # noqa: BLE001
            pass

    def _set_weather(self, text):
        self.weather_text = text
        self.weather_chip.set_text(text)
        return False


def main():
    DynamicIsland()
    Gtk.main()


if __name__ == "__main__":
    main()
