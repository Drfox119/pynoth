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
        GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.TOP, 3)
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

        self.collapsed.pack_start(self.disc_small, False, False, 2)
        self.collapsed.pack_start(self.clock, True, True, 0)
        self.collapsed.pack_end(self.collapsed_notif_box, False, False, 4)
        self.outer.pack_start(self.collapsed, False, False, 0)

        # ---- expanded ----
        self.expanded_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.expanded_box.set_size_request(EXPANDED_MIN_WIDTH, -1)
        self.expanded_box.get_style_context().add_class("expanded")

        self.media_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        media_row = self.media_row
        media_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        media_text.set_valign(Gtk.Align.CENTER)

        self.media_title = Gtk.Label(label="No media")
        self.media_title.get_style_context().add_class("media-title")
        self.media_title.set_xalign(0)
        self.media_title.set_ellipsize(Pango.EllipsizeMode.END)
        self.media_title.set_max_width_chars(24)

        self.media_artist = Gtk.Label(label="")
        self.media_artist.get_style_context().add_class("media-artist")
        self.media_artist.set_xalign(0)
        self.media_artist.set_ellipsize(Pango.EllipsizeMode.END)
        self.media_artist.set_max_width_chars(24)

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

        info_row.pack_start(self.weather_chip, True, True, 0)
        info_row.pack_end(self.volume_box, False, False, 0)
        info_row.pack_end(self.notif_chip_box, False, False, 0)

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
        self.notif_app.set_max_width_chars(34)

        self.notif_title = Gtk.Label()
        self.notif_title.get_style_context().add_class("notif-title")
        self.notif_title.set_xalign(0)
        self.notif_title.set_ellipsize(Pango.EllipsizeMode.END)
        self.notif_title.set_max_width_chars(34)

        self.notif_body = Gtk.Label()
        self.notif_body.get_style_context().add_class("notif-body")
        self.notif_body.set_xalign(0)
        self.notif_body.set_line_wrap(True)
        self.notif_body.set_lines(2)
        self.notif_body.set_ellipsize(Pango.EllipsizeMode.END)
        self.notif_body.set_max_width_chars(36)

        notif_text.pack_start(self.notif_app, False, False, 0)
        notif_text.pack_start(self.notif_title, False, False, 0)
        notif_text.pack_start(self.notif_body, False, False, 0)

        notif_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        notif_card.get_style_context().add_class("notif-card")
        notif_card.pack_start(self.notif_icon, False, False, 0)
        notif_card.pack_start(notif_text, True, True, 0)

        self.notif_box = Gtk.EventBox()
        self.notif_box.set_visible_window(False)
        self.notif_box.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.notif_box.connect("button-press-event", self._on_notif_click)
        self.notif_box.set_tooltip_text("Open notifications")
        self.notif_box.connect("realize", self._pointer_cursor)
        self.notif_box.add(notif_card)

        self.expanded_box.pack_start(self.notif_box, False, False, 0)
        self.expanded_box.pack_start(media_row, False, False, 0)
        self.expanded_box.pack_start(info_row, False, False, 0)
        self.outer.pack_start(self.expanded_box, False, False, 0)

        self.win.connect("destroy", Gtk.main_quit)
        self.win.show_all()
        self.notif_box.hide()
        self.expanded_box.hide()

        GLib.idle_add(self._initial_layout)

    def _pointer_cursor(self, widget):
        window = widget.get_window()
        if window is not None:
            window.set_cursor(
                Gdk.Cursor.new_from_name(Gdk.Display.get_default(), "pointer")
            )

    def _media_button(self, glyph, handler):
        btn = Gtk.Button(label=glyph)
        btn.set_relief(Gtk.ReliefStyle.NONE)
        btn.get_style_context().add_class("media-btn")
        btn.connect("clicked", handler)
        return btn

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
        self._poll_notifications()
        self._start_weather_thread()
        self._start_notif_monitor()
        self._watch_fullscreen()

        GLib.timeout_add_seconds(1, self._tick)
        GLib.timeout_add(300, self._watch_fullscreen)
        GLib.timeout_add_seconds(1, self._poll_notifications)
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
        w, h = self._natural_size(widget)
        if not expanded:
            w = max(w, 140)
            h = max(h, PILL_H)
        else:
            w = max(w, EXPANDED_MIN_WIDTH)
        # small safety margin around the measured content
        return int(w + 8), int(h + 4)

    def _apply_size(self, w, h):
        w = max(int(w), 1)
        h = max(int(h), 1)
        self.cur_w, self.cur_h = w, h
        self.win.resize(w, h)
        left = max(0, (self.screen_w - w) // 2)
        GtkLayerShell.set_margin(self.win, GtkLayerShell.Edge.LEFT, left)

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
        if rc == 0 and out:
            try:
                hidden = bool(json.loads(out).get("hasfullscreen", False))
            except (ValueError, TypeError):
                hidden = self.fullscreen_hidden
            self._set_fullscreen_hidden(hidden)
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
        if not self.hovering:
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

    def _refresh_volume(self):
        self._poll_volume()
        return False

    # ---------------------------------------------------------------- data ----
    def _tick(self):
        self._refresh_clock()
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
            self.media_title.set_text(title)
            self.media_artist.set_text(artist or "Unknown artist")
            self.media_row.show()
            self.disc_small.show()
            self.disc_big.show()
        else:
            self.media_title.set_text("No media")
            self.media_artist.set_text("")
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
        app_name = strip_markup(app_name)
        summary = strip_markup(summary)
        body = strip_markup(body)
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
            text = " ".join(str(data.get("text", "")).split())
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
