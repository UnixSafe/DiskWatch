"""Panneau graphique de DiskWatch pour Linux (GTK 4 + libadwaita).

Reprend le panneau macOS — anneau de capacité, courbe 24 h / 7 j / 30 j,
variations, dossiers surveillés avec filet de proportion — et y ajoute les
sessions d'agents IA, en liste et en bandes sous la courbe : on voit d'un coup
d'œil quel agent tournait quand le disque a baissé.

Les dessins (anneau, courbe, barres) sont rendus avec pycairo dans des images
au double de la résolution, puis affichés comme textures : cela évite de
dépendre de python3-gi-cairo, absent de nombreuses installations.
"""

from __future__ import annotations

import io
import math
import os
import subprocess
import sys
import time
from datetime import datetime

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

import diskwatch as dw  # noqa: E402

WIDTH = 404
INNER = WIDTH - 2 * 14 - 2 * 18  # largeur utile dans une carte
FONT = "Ubuntu Sans"
SCALE = 2  # rendu des dessins en double résolution

WHITE = (1, 1, 1)
BLUE = (0.30, 0.55, 1.0)
CYAN = (0.13, 0.83, 0.93)
VIOLET = (0.61, 0.42, 1.0)
ORANGE = (1.0, 0.62, 0.26)
AMBER = (1.0, 0.82, 0.30)
RED = (1.0, 0.36, 0.36)
GREEN = (0.20, 0.83, 0.60)

# Dégradé de l'anneau et de la courbe selon la gravité.
SEV_GRADIENT = {
    "normal": (BLUE, CYAN),
    "warning": (ORANGE, AMBER),
    "critical": (RED, ORANGE),
}

AGENT_COLORS = {
    "Claude Code": ((0.91, 0.52, 0.36), (1.0, 0.70, 0.45)),
    "Codex": ((0.18, 0.78, 0.62), (0.45, 0.93, 0.75)),
    "Gemini CLI": ((0.30, 0.52, 1.0), (0.62, 0.45, 1.0)),
    "Aider": ((0.75, 0.40, 0.95), (0.95, 0.50, 0.85)),
    "OpenCode": ((1.0, 0.75, 0.25), (1.0, 0.88, 0.45)),
    "Cursor Agent": ((0.55, 0.62, 0.75), (0.78, 0.83, 0.92)),
}
DEFAULT_AGENT = ((0.55, 0.58, 0.66), (0.75, 0.78, 0.84))

CSS = """
window.dw-window {
  background: linear-gradient(180deg, #1b1e27 0%, #12141a 100%);
  color: #eef1f7;
}
window.dw-window headerbar {
  background: transparent; box-shadow: none; border: none; min-height: 40px;
}
.dw-brand { font-weight: 800; letter-spacing: 0.5px; font-size: 11pt; }
.dw-brand-sub { font-size: 8.5pt; color: alpha(#eef1f7, 0.45); }

.dw-card {
  background: linear-gradient(180deg, alpha(#ffffff, 0.055), alpha(#ffffff, 0.025));
  border: 1px solid alpha(#ffffff, 0.07);
  border-radius: 18px;
  padding: 16px 18px;
  margin: 0 14px 12px 14px;
  box-shadow: 0 6px 22px alpha(#000000, 0.28);
}
.dw-hero {
  background: radial-gradient(circle at 15% 20%, alpha(#4c8dff, 0.22), transparent 60%),
              linear-gradient(180deg, alpha(#ffffff, 0.06), alpha(#ffffff, 0.02));
}
.dw-hero.warning {
  background: radial-gradient(circle at 15% 20%, alpha(#ff9f43, 0.24), transparent 60%),
              linear-gradient(180deg, alpha(#ffffff, 0.06), alpha(#ffffff, 0.02));
}
.dw-hero.critical {
  background: radial-gradient(circle at 15% 20%, alpha(#ff5d5d, 0.28), transparent 60%),
              linear-gradient(180deg, alpha(#ffffff, 0.06), alpha(#ffffff, 0.02));
}

.dw-eyebrow {
  font-size: 8pt; font-weight: 800; letter-spacing: 1.6px;
  color: alpha(#eef1f7, 0.45);
}
.dw-big { font-size: 34pt; font-weight: 800; letter-spacing: -1px; }
.dw-big-unit { font-size: 15pt; font-weight: 700; color: alpha(#eef1f7, 0.55); margin-bottom: 7px; }
.dw-sub { color: alpha(#eef1f7, 0.62); font-size: 10pt; }
.dw-dim { color: alpha(#eef1f7, 0.42); font-size: 9pt; }
.dw-num { font-feature-settings: "tnum"; font-weight: 700; }
.dw-strong { font-weight: 700; }

.dw-pill {
  border-radius: 999px; padding: 2px 9px; font-size: 8.5pt; font-weight: 800;
  font-feature-settings: "tnum";
  background: alpha(#ffffff, 0.07); color: alpha(#eef1f7, 0.6);
}
.dw-pill.up    { background: alpha(#34d399, 0.16); color: #4ee3aa; }
.dw-pill.down  { background: alpha(#ff9f43, 0.16); color: #ffb067; }
.dw-pill.crit  { background: alpha(#ff5d5d, 0.18); color: #ff7b7b; }
.dw-pill.live  { background: alpha(#34d399, 0.14); color: #4ee3aa; }
.dw-pill.none  { background: transparent; color: alpha(#eef1f7, 0.3); }

.dw-warn-line {
  border-radius: 10px; padding: 5px 10px; margin-top: 8px;
  background: alpha(#ff9f43, 0.13); color: #ffb067; font-weight: 700; font-size: 9.5pt;
}
.dw-warn-line.crit { background: alpha(#ff5d5d, 0.16); color: #ff8585; }

.dw-seg { background: alpha(#ffffff, 0.06); border-radius: 999px; padding: 3px; }
.dw-seg button {
  border-radius: 999px; min-height: 24px; min-width: 50px; padding: 0 10px;
  background: transparent; box-shadow: none; border: none;
  color: alpha(#eef1f7, 0.55); font-weight: 700; font-size: 9pt;
}
.dw-seg button:checked {
  background: linear-gradient(135deg, #4c8dff, #8b6bff); color: white;
  box-shadow: 0 2px 10px alpha(#4c8dff, 0.45);
}

.dw-tile {
  background: alpha(#ffffff, 0.04); border: 1px solid alpha(#ffffff, 0.05);
  border-radius: 12px; padding: 8px 10px;
}
.dw-tile-label { font-size: 8pt; font-weight: 800; letter-spacing: 1px; color: alpha(#eef1f7, 0.42); }
.dw-tile-value { font-size: 13pt; font-weight: 800; font-feature-settings: "tnum"; }
.dw-up { color: #4ee3aa; }
.dw-down { color: #ffb067; }
.dw-crit { color: #ff7b7b; }

.dw-agent-row { padding: 6px 0; }
.dw-avatar-label { font-weight: 900; font-size: 10pt; color: #14161b; }
.dw-agent-name { font-weight: 800; }

.dw-icon-btn {
  border-radius: 999px; min-width: 30px; min-height: 30px; padding: 0;
  background: alpha(#ffffff, 0.06); color: alpha(#eef1f7, 0.8);
}
.dw-icon-btn:hover { background: alpha(#ffffff, 0.12); }
.dw-ghost {
  border-radius: 999px; padding: 4px 14px; font-weight: 700;
  background: alpha(#ffffff, 0.07); color: #eef1f7; border: 1px solid alpha(#ffffff, 0.08);
}
.dw-ghost:hover { background: alpha(#ffffff, 0.12); }
.dw-primary {
  border-radius: 999px; padding: 4px 16px; font-weight: 800; color: white; border: none;
  background: linear-gradient(135deg, #4c8dff, #8b6bff);
  box-shadow: 0 3px 14px alpha(#6f7dff, 0.45);
}
.dw-primary:hover { background: linear-gradient(135deg, #5d99ff, #9a7dff); }
.dw-primary:disabled, .dw-ghost:disabled { opacity: 0.45; }

.dw-footer { padding: 2px 16px 14px 16px; }
.dw-link { background: transparent; color: alpha(#eef1f7, 0.7); font-weight: 700; padding: 4px 8px; border-radius: 999px; }
.dw-link:hover { background: alpha(#ffffff, 0.08); color: #eef1f7; }
"""


# ─────────────────────────────────────────────────────────────── Données ──


def severity(free: int, cfg: dict) -> str:
    th = dw.sorted_thresholds(cfg)
    if not th:
        return "normal"
    severe = th[1] if len(th) >= 2 else th[0]
    g = dw.go(free)
    return "critical" if g < severe else "warning" if g < th[0] else "normal"


def agent_colors(name: str):
    return AGENT_COLORS.get(name, DEFAULT_AGENT)


class Data:
    """Instantané des fichiers du service, relu à chaque rafraîchissement."""

    def __init__(self) -> None:
        self.cfg = dw.load_config()
        store = dw.Store()
        self.history = store.load_lines(store.history)
        s = dw.disk_sample()
        if s:
            self.history.append(s)
        self.trend = dw.trend(self.history)
        self.live = list(store.load_json(store.live, {}).values())
        self.finished = store.load_lines(store.agents)
        self.folders = store.load_json(store.folders, {})
        self.rows = dw.folder_rows(self.folders)
        cl = store.load_lines(store.cleanups)
        self.last_cleanup = max(cl, key=lambda c: c["t"]) if cl else None
        t = self.trend
        self.used_ratio = (t["total"] - t["free"]) / t["total"] if t["total"] else 0
        self.sev = severity(t["free"], self.cfg)

    def sessions_in(self, start: float) -> list[tuple[str, float, float]]:
        now = time.time()
        out = [(s["agent"], s["start"], s.get("end", now)) for s in self.finished if s.get("end", 0) >= start]
        out += [(s["agent"], s["start"], now) for s in self.live]
        return out


# ───────────────────────────────────────────────────────── Rendu pycairo ──


def picture(w: int, h: int, draw) -> Gtk.Picture:
    """Dessine avec pycairo en double résolution et renvoie une image GTK."""
    pic = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.FILL, hexpand=False, vexpand=False)
    pic.set_size_request(w, h)
    paint(pic, w, h, draw)
    return pic


def paint(pic: Gtk.Picture, w: int, h: int, draw) -> None:
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w * SCALE, h * SCALE)
    cr = cairo.Context(surf)
    cr.scale(SCALE, SCALE)
    cr.set_antialias(cairo.ANTIALIAS_BEST)
    # Niveaux de gris : l'anticrénelage sous-pixel laisse des franges colorées
    # sur une surface transparente.
    fo = cairo.FontOptions()
    fo.set_antialias(cairo.ANTIALIAS_GRAY)
    fo.set_hint_style(cairo.HINT_STYLE_NONE)
    fo.set_hint_metrics(cairo.HINT_METRICS_OFF)
    cr.set_font_options(fo)
    draw(cr, w, h)
    buf = io.BytesIO()
    surf.write_to_png(buf)
    pic.set_paintable(Gdk.Texture.new_from_bytes(GLib.Bytes.new(buf.getvalue())))


def mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def rounded_rect(cr, x, y, w, h, r):
    r = min(r, h / 2, w / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def text(cr, s, x, y, size=9.5, color=WHITE, alpha=0.5, bold=False, anchor="left"):
    cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    cr.set_font_size(size)
    ext = cr.text_extents(s)
    if anchor == "center":
        x -= ext.width / 2 + ext.x_bearing
    elif anchor == "right":
        x -= ext.width + ext.x_bearing
    cr.set_source_rgba(*color, alpha)
    cr.move_to(x, y)
    cr.show_text(s)


def draw_ring(d: Data):
    def draw(cr, w, h):
        c1, c2 = SEV_GRADIENT[d.sev]
        cx, cy = w / 2, h / 2
        r = min(w, h) / 2 - 9
        lw = 9
        # Piste
        cr.set_line_width(lw)
        cr.set_source_rgba(1, 1, 1, 0.07)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()
        ratio = max(0.01, min(1, d.used_ratio))
        start = -math.pi / 2
        span = 2 * math.pi * ratio
        steps = max(12, int(160 * ratio))
        # Halo, puis arc en dégradé (segments fins aux couleurs interpolées)
        for width, alpha in ((lw + 10, 0.10), (lw + 5, 0.16)):
            cr.set_line_width(width)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_source_rgba(*mix(c1, c2, 0.5), alpha)
            cr.arc(cx, cy, r, start, start + span)
            cr.stroke()
        cr.set_line_width(lw)
        cr.set_line_cap(cairo.LINE_CAP_BUTT)
        for i in range(steps):
            a0 = start + span * i / steps
            a1 = start + span * (i + 1) / steps + 0.01
            cr.set_source_rgb(*mix(c1, c2, i / steps))
            cr.arc(cx, cy, r, a0, a1)
            cr.stroke()
        # Extrémités arrondies
        for ang, col in ((start, c1), (start + span, c2)):
            cr.set_source_rgb(*col)
            cr.arc(cx + r * math.cos(ang), cy + r * math.sin(ang), lw / 2, 0, 2 * math.pi)
            cr.fill()
        # Point lumineux au bout
        ex, ey = cx + r * math.cos(start + span), cy + r * math.sin(start + span)
        cr.set_source_rgba(1, 1, 1, 0.95)
        cr.arc(ex, ey, 2.6, 0, 2 * math.pi)
        cr.fill()
        text(cr, f"{round(d.used_ratio * 100)}", cx, cy + 5, size=24, alpha=0.96, bold=True, anchor="center")
        text(cr, "% OCCUPÉ", cx, cy + 19, size=8, alpha=0.5, bold=True, anchor="center")
    return draw


def downsample(points, n):
    if len(points) <= n:
        return points
    step = len(points) / n
    out = []
    for i in range(n):
        chunk = points[int(i * step): int((i + 1) * step)] or [points[-1]]
        out.append((sum(p[0] for p in chunk) / len(chunk), sum(p[1] for p in chunk) / len(chunk)))
    return out


def draw_chart(d: Data, hours: int):
    def draw(cr, w, h):
        now = time.time()
        start = now - hours * 3600
        pts = [(s["t"], s["free"]) for s in d.history if s["t"] >= start]
        # Historique plus court que la fenêtre : la courbe occupe toute la
        # largeur plutôt que de s'entasser contre le bord droit.
        if len(pts) >= 2 and pts[0][0] > start:
            start = pts[0][0] - (now - pts[0][0]) * 0.02
        sessions = d.sessions_in(start)
        lanes = sorted({a for a, _s, _e in sessions}, key=lambda a: -sum(e - s for n, s, e in sessions if n == a))[:4]
        lane_h, lane_gap = 7, 6
        lanes_h = len(lanes) * (lane_h + lane_gap) + (8 if lanes else 0)
        right = 58
        top, axis_h = 8, 20
        pw = w - right
        ph = h - top - axis_h - lanes_h
        c1, c2 = SEV_GRADIENT[d.sev]

        # Grille pointillée
        cr.set_line_width(1)
        cr.set_dash([2, 4])
        for k in range(4):
            y = top + ph * k / 3
            cr.set_source_rgba(1, 1, 1, 0.07)
            cr.move_to(0, y)
            cr.line_to(pw, y)
            cr.stroke()
        cr.set_dash([])

        if len(pts) < 2:
            text(cr, "Historique en cours de constitution…", pw / 2, top + ph / 2 + 4,
                 size=10, alpha=0.45, anchor="center")
        else:
            pts = downsample(pts, int(pw / 2))
            lo, hi = min(p[1] for p in pts), max(p[1] for p in pts)
            if hi - lo < 1_000_000_000:
                mid = (hi + lo) / 2
                lo, hi = mid - 500_000_000, mid + 500_000_000
            pad = (hi - lo) * 0.18
            lo, hi = lo - pad, hi + pad

            def X(t):
                return (t - start) / (now - start) * pw

            def Y(v):
                return top + (1 - (v - lo) / (hi - lo)) * ph

            xy = [(X(t), Y(v)) for t, v in pts]

            def path():
                cr.move_to(*xy[0])
                for (x0, y0), (x1, y1) in zip(xy, xy[1:]):
                    xm = (x0 + x1) / 2
                    cr.curve_to(xm, y0, xm, y1, x1, y1)

            # Aire en dégradé
            path()
            cr.line_to(xy[-1][0], top + ph)
            cr.line_to(xy[0][0], top + ph)
            cr.close_path()
            g = cairo.LinearGradient(0, top, 0, top + ph)
            g.add_color_stop_rgba(0, *c1, 0.38)
            g.add_color_stop_rgba(0.6, *c1, 0.10)
            g.add_color_stop_rgba(1, *c1, 0.0)
            cr.set_source(g)
            cr.fill()
            # Halo puis trait en dégradé horizontal
            line = cairo.LinearGradient(0, 0, pw, 0)
            line.add_color_stop_rgb(0, *c1)
            line.add_color_stop_rgb(1, *c2)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            for lw, alpha in ((7, 0.10), (4, 0.18)):
                path()
                cr.set_source_rgba(*mix(c1, c2, 0.5), alpha)
                cr.set_line_width(lw)
                cr.stroke()
            path()
            cr.set_source(line)
            cr.set_line_width(2.2)
            cr.stroke()
            # Point courant
            lx, ly = xy[-1]
            for rad, alpha in ((9, 0.15), (6, 0.3)):
                cr.set_source_rgba(*c2, alpha)
                cr.arc(lx, ly, rad, 0, 2 * math.pi)
                cr.fill()
            cr.set_source_rgb(1, 1, 1)
            cr.arc(lx, ly, 3.2, 0, 2 * math.pi)
            cr.fill()
            # Graduations à droite
            for k, v in ((0, hi - pad), (3, lo + pad)):
                yy = Y(v)
                text(cr, dw.size(int(v)), pw + 8, yy + 4, size=11, alpha=0.55, bold=True)

        # Axe du temps
        fmt = "%H:%M" if now - start <= 36 * 3600 else "%d/%m"
        for k in range(4):
            t = start + (now - start) * (k + 0.5) / 4
            text(cr, datetime.fromtimestamp(t).strftime(fmt), (t - start) / (now - start) * pw,
                 top + ph + 14, size=10, alpha=0.4, bold=True, anchor="center")

        # Bandes des sessions d'agents
        y0 = top + ph + axis_h + 6
        for i, name in enumerate(lanes):
            y = y0 + i * (lane_h + lane_gap)
            rounded_rect(cr, 0, y, pw, lane_h, lane_h / 2)
            cr.set_source_rgba(1, 1, 1, 0.045)
            cr.fill()
            a1, a2 = agent_colors(name)
            for a, s0, s1 in sessions:
                if a != name:
                    continue
                x0 = max(0, (s0 - start) / (now - start) * pw)
                x1 = min(pw, (s1 - start) / (now - start) * pw)
                if x1 - x0 < lane_h:
                    x0 = max(0, x1 - lane_h)
                g = cairo.LinearGradient(x0, 0, x1, 0)
                g.add_color_stop_rgb(0, *a1)
                g.add_color_stop_rgb(1, *a2)
                rounded_rect(cr, x0, y, x1 - x0, lane_h, lane_h / 2)
                cr.set_source(g)
                cr.fill()
            text(cr, name.split()[0], pw + 8, y + lane_h + 1, size=10, color=a2, alpha=0.95, bold=True)
    return draw


def draw_bar(fraction: float, colors, glow=False):
    def draw(cr, w, h):
        rounded_rect(cr, 0, 0, w, h, h / 2)
        cr.set_source_rgba(1, 1, 1, 0.06)
        cr.fill()
        bw = max(h, w * max(0.0, min(1.0, fraction)))
        g = cairo.LinearGradient(0, 0, bw, 0)
        g.add_color_stop_rgb(0, *colors[0])
        g.add_color_stop_rgb(1, *colors[1])
        rounded_rect(cr, 0, 0, bw, h, h / 2)
        cr.set_source(g)
        cr.fill()
    return draw


def draw_avatar(name: str, size: int):
    def draw(cr, w, h):
        a1, a2 = agent_colors(name)
        g = cairo.LinearGradient(0, 0, w, h)
        g.add_color_stop_rgb(0, *a1)
        g.add_color_stop_rgb(1, *a2)
        rounded_rect(cr, 0, 0, w, h, 10)
        cr.set_source(g)
        cr.fill()
        initial = {"Codex": "X", "Cursor Agent": "Cu", "OpenCode": "O"}.get(name, name[:1])
        text(cr, initial, w / 2, h / 2 + 5, size=13, color=(0.08, 0.09, 0.11), alpha=0.92,
             bold=True, anchor="center")
        # Pastille « en cours »
        cr.set_source_rgb(0.08, 0.09, 0.11)
        cr.arc(w - 4, h - 4, 5, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgb(*GREEN)
        cr.arc(w - 4, h - 4, 3.2, 0, 2 * math.pi)
        cr.fill()
    return draw


# ───────────────────────────────────────────────────────────── Widgets ──


def label(s="", css=(), xalign=0.0, ellipsize=False, hexpand=False, valign=None):
    lb = Gtk.Label(label=s, xalign=xalign, hexpand=hexpand)
    for c in css:
        lb.add_css_class(c)
    if ellipsize:
        lb.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
    if valign is not None:
        lb.set_valign(valign)
    return lb


def pill(value: int | None, invert=False, live=False, text_override=None):
    s = text_override or dw.delta_or_dash(value)
    lb = label(s, ("dw-pill",), xalign=0.5, valign=Gtk.Align.CENTER)
    if live:
        lb.add_css_class("live")
    elif value is not None and abs(value) >= dw.NOISE_FLOOR:
        good = value > 0 if not invert else value < 0
        lb.add_css_class("up" if good else "down")
    elif text_override is None:
        lb.add_css_class("none")
    return lb


def card(*css):
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    b.add_css_class("dw-card")
    for c in css:
        b.add_css_class(c)
    return b


def eyebrow(s, extra=None):
    row = Gtk.Box(spacing=8)
    row.append(label(s.upper(), ("dw-eyebrow",), hexpand=True, valign=Gtk.Align.CENTER))
    if extra is not None:
        row.append(extra)
    return row


# ───────────────────────────────────────────────────────────── Panneau ──


class Panel(Adw.ApplicationWindow):
    def __init__(self, app, run_cli) -> None:
        super().__init__(application=app, title="DiskWatch", default_width=WIDTH, default_height=940,
                         resizable=False)
        self.add_css_class("dw-window")
        self.run_cli = run_cli
        self.data: Data | None = None
        self.window_hours = 24
        self.busy: str | None = None

        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

        header = Adw.HeaderBar()
        brand = Gtk.Box(spacing=8)
        brand.append(Gtk.Image(icon_name="drive-harddisk-symbolic", pixel_size=16))
        brand.append(label("DiskWatch", ("dw-brand",)))
        brand.append(label("· agents IA", ("dw-brand-sub",), valign=Gtk.Align.CENTER))
        header.set_title_widget(brand)

        self.root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                      propagate_natural_height=True, max_content_height=980)
        scroller.set_child(self.root)
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(scroller)
        self.set_content(view)
        self.refresh()
        GLib.timeout_add_seconds(30, self._tick)

    def _on_key(self, _c, keyval, *_a):
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def _tick(self) -> bool:
        if self.get_visible():
            self.refresh()
        return True

    def refresh(self) -> None:
        try:
            self.data = Data()
        except Exception as e:  # données illisibles : on garde l'affichage précédent
            print(f"panneau : {e}", file=sys.stderr, flush=True)
            return
        while (child := self.root.get_first_child()) is not None:
            self.root.remove(child)
        for build in (self.build_hero, self.build_chart, self.build_agents,
                      self.build_folders, self.build_cleanup, self.build_footer):
            w = build()
            if w is not None:
                self.root.append(w)

    # 1. Anneau et espace libre
    def build_hero(self):
        d = self.data
        c = card("dw-hero", d.sev)
        row = Gtk.Box(spacing=16)
        row.append(picture(100, 100, draw_ring(d)))
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        col.append(label("ESPACE LIBRE", ("dw-eyebrow",)))
        big = Gtk.Box(spacing=6)
        value = dw.size(d.trend["free"]).replace(" Go", "")
        big.append(label(value, ("dw-big",)))
        big.append(label("Go", ("dw-big-unit",), valign=Gtk.Align.END))
        col.append(big)
        col.append(label(f"sur {dw.size(d.trend['total'])} · {dw.percent(d.used_ratio)} occupé", ("dw-sub",)))
        row.append(col)
        c.append(row)
        ttf = dw.time_to_full(d.trend)
        if ttf:
            w = label(f"⏱  Saturation dans {dw.duration(ttf)} à ce rythme", ("dw-warn-line",))
            if ttf < 7 * 86400:
                w.add_css_class("crit")
            c.append(w)
        elif d.sev != "normal":
            w = label("Espace critique" if d.sev == "critical" else "Espace à surveiller", ("dw-warn-line",))
            if d.sev == "critical":
                w.add_css_class("crit")
            c.append(w)
        return c

    # 2. Courbe
    def build_chart(self):
        d = self.data
        c = card()
        top = Gtk.Box(spacing=8)
        seg = Gtk.Box(css_classes=["dw-seg"])
        first = None
        for hours, s in ((24, "24 h"), (168, "7 j"), (720, "30 j")):
            b = Gtk.ToggleButton(label=s, active=hours == self.window_hours)
            if first:
                b.set_group(first)
            else:
                first = b
            b.connect("toggled", self._on_window, hours)
            seg.append(b)
        top.append(seg)
        top.append(Gtk.Box(hexpand=True))
        r = d.trend["rate"]
        if r is not None:
            pl = label(dw.rate(r), ("dw-pill",), valign=Gtk.Align.CENTER)
            if abs(r) > 100_000_000:
                pl.add_css_class("down" if r < 0 else "up")
            top.append(pl)
        c.append(top)

        n_lanes = min(4, len({a for a, *_ in d.sessions_in(time.time() - self.window_hours * 3600)}))
        self.chart_h = 160 + (n_lanes * 13 + 8 if n_lanes else 0)
        self.chart = picture(INNER, self.chart_h, draw_chart(d, self.window_hours))
        c.append(self.chart)

        tiles = Gtk.Box(spacing=8, homogeneous=True)
        for key, s in (("d1h", "1 H"), ("d24h", "24 H"), ("d7d", "7 J")):
            v = d.trend[key]
            t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            t.add_css_class("dw-tile")
            t.append(label(s, ("dw-tile-label",)))
            val = label(dw.delta_or_dash(v), ("dw-tile-value",))
            if v is not None and abs(v) >= dw.NOISE_FLOOR:
                val.add_css_class("dw-up" if v > 0 else "dw-down")
            t.append(val)
            tiles.append(t)
        c.append(tiles)
        return c

    def _on_window(self, button, hours) -> None:
        if button.get_active() and hours != self.window_hours:
            self.window_hours = hours
            self.refresh()

    # 3. Agents IA
    def build_agents(self):
        d = self.data
        c = card()
        c.set_spacing(4)
        count = label(f"{len(d.live)} actif{'s' if len(d.live) > 1 else ''}", ("dw-pill", "live" if d.live else "x"))
        c.append(eyebrow("Agents IA", count))
        if not d.live:
            c.append(label("Aucune session en cours — DiskWatch les repère toutes les 30 s.", ("dw-dim",)))
        # Une ligne par agent et par projet : quatre sessions Claude Code dans le
        # même dossier sont un seul chantier.
        groups: dict = {}
        for s in d.live:
            g = groups.setdefault((s["agent"], s["cwd"]), {"agent": s["agent"], "cwd": s["cwd"],
                                                          "start": s["start"], "n": 0, "used": None, "argv": []})
            g["n"] += 1
            g["start"] = min(g["start"], s["start"])
            g["argv"].append(f"pid {s['pid']} — {s.get('argv', '')[:120]}")
            if s.get("freeStart") is not None and s.get("freeNow") is not None:
                g["used"] = (g["used"] or 0) + s["freeNow"] - s["freeStart"]
        for g in sorted(groups.values(), key=lambda x: (-x["n"], x["start"])):
            row = Gtk.Box(spacing=12)
            row.add_css_class("dw-agent-row")
            row.append(picture(36, 36, draw_avatar(g["agent"], 36)))
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
            name = Gtk.Box(spacing=6)
            name.append(label(g["agent"], ("dw-agent-name",)))
            if g["n"] > 1:
                name.append(label(f"×{g['n']}", ("dw-pill",), valign=Gtk.Align.CENTER))
            col.append(name)
            col.append(label(dw.abbreviate(g["cwd"]) or "?", ("dw-dim",), ellipsize=True))
            row.append(col)
            right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, valign=Gtk.Align.CENTER)
            right.append(label(dw.duration(time.time() - g["start"]), ("dw-num", "dw-sub"), xalign=1))
            used = g["used"]
            right.append(pill(used, text_override=None if used is not None and abs(used) >= dw.NOISE_FLOOR else "disque —"))
            row.append(right)
            row.set_tooltip_text("\n".join(g["argv"]))
            c.append(row)

        recent = d.finished[-3:][::-1]
        if recent:
            c.append(Gtk.Separator(margin_top=6, margin_bottom=4))
            c.append(label("TERMINÉES", ("dw-eyebrow",)))
            for s in recent:
                row = Gtk.Box(spacing=10)
                row.append(label("●", ("dw-dim",)))
                row.append(label(f"{s['agent']} · {dw.abbreviate(s['cwd'])}", ("dw-sub",), ellipsize=True, hexpand=True))
                row.append(label(dw.age(s["end"]), ("dw-dim",), xalign=1))
                proj = None
                if s.get("projectStart") is not None and s.get("projectEnd") is not None:
                    proj = s["projectEnd"] - s["projectStart"]
                row.append(pill(proj, invert=True))
                c.append(row)
        return c

    # 4. Dossiers
    def build_folders(self):
        d = self.data
        if not d.rows:
            return None
        c = card()
        c.set_spacing(8)
        btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Mesurer maintenant",
                         css_classes=["dw-icon-btn"], sensitive=self.busy is None)
        btn.connect("clicked", lambda *_: self._run("scan", ["scan"]))
        c.append(eyebrow("Dossiers surveillés", btn))
        biggest = max(r["size"] for r in d.rows) or 1
        top_grower = d.rows[0]["path"] if d.rows[0]["delta"] and d.rows[0]["delta"] >= dw.NOISE_FLOOR else None
        for r in d.rows[:10]:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            row = Gtk.Box(spacing=10)
            row.append(label(dw.abbreviate(dw.expand(r["path"])), ("dw-strong",), ellipsize=True, hexpand=True))
            row.append(label(dw.size(r["size"]), ("dw-num",), xalign=1))
            p = pill(r["delta"], invert=True)
            p.set_size_request(70, -1)
            row.append(p)
            box.append(row)
            colors = (ORANGE, AMBER) if r["path"] == top_grower else (BLUE, VIOLET)
            box.append(picture(INNER, 5, draw_bar(r["size"] / biggest, colors)))
            c.append(box)
        c.append(label(f"Mesurés {dw.age(d.folders['current']['t'])}", ("dw-dim",)))
        return c

    # 5. Nettoyage
    def build_cleanup(self):
        d = self.data
        c = card()
        row = Gtk.Box(spacing=8)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        col.append(label("NETTOYAGE", ("dw-eyebrow",)))
        lc = d.last_cleanup
        if self.busy == "clean":
            s = "En cours…"
        elif self.busy == "preview":
            s = "Calcul de l'aperçu…"
        elif lc:
            s = f"{dw.age(lc['t']).capitalize()} · " + (f"{dw.nbytes(lc['freed'])} libérés" if lc["freed"] else "rien à nettoyer")
        else:
            s = "Jamais lancé"
        col.append(label(s, ("dw-sub",)))
        row.append(col)
        prev = Gtk.Button(label="Aperçu", css_classes=["dw-ghost"], valign=Gtk.Align.CENTER,
                          sensitive=self.busy is None)
        prev.connect("clicked", lambda *_: self._run("preview", ["clean", "--dry-run"], show=True))
        row.append(prev)
        go_btn = Gtk.Button(label="Nettoyer", css_classes=["dw-primary"], valign=Gtk.Align.CENTER,
                            sensitive=self.busy is None)
        go_btn.connect("clicked", lambda *_: self._run("clean", ["clean"]))
        row.append(go_btn)
        c.append(row)
        return c

    # 6. Pied
    def build_footer(self):
        box = Gtk.Box(spacing=4)
        box.add_css_class("dw-footer")
        copy = Gtk.Button(css_classes=["dw-link"])
        inner = Gtk.Box(spacing=6)
        inner.append(Gtk.Image(icon_name="edit-copy-symbolic"))
        inner.append(Gtk.Label(label="Copier le rapport"))
        copy.set_child(inner)
        copy.connect("clicked", self._copy_report)
        box.append(copy)
        box.append(Gtk.Box(hexpand=True))
        for icon, tip, target in (("emblem-system-symbolic", "Réglages (config.json)", dw.CONFIG_DIR / "config.json"),
                                  ("folder-open-symbolic", "Dossier des données", dw.DATA_DIR)):
            b = Gtk.Button(icon_name=icon, tooltip_text=tip, css_classes=["dw-icon-btn"])
            b.connect("clicked", lambda _b, t=target: subprocess.Popen(["xdg-open", str(t)]))
            box.append(b)
        return box

    # Actions
    def _copy_report(self, *_):
        out = subprocess.run(self.run_cli + ["status"], capture_output=True, text=True).stdout
        self.get_clipboard().set(out)
        subprocess.Popen(["notify-send", "--app-name=DiskWatch", "--icon=edit-copy",
                          "Rapport copié", "Le rapport DiskWatch est dans le presse-papiers."])

    def _run(self, kind: str, args: list[str], show: bool = False) -> None:
        if self.busy:
            return
        self.busy = kind
        self.refresh()
        proc = Gio.Subprocess.new(self.run_cli + args,
                                  Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)

        def finished(p, res):
            try:
                _ok, out, _err = p.communicate_utf8_finish(res)
            except GLib.Error:
                out = ""
            out = out or ""
            self.busy = None
            if show:
                path = os.path.join(GLib.get_user_runtime_dir(), "diskwatch-apercu-nettoyage.txt")
                with open(path, "w") as f:
                    f.write(out)
                subprocess.Popen(["xdg-open", path])
            elif kind == "clean":
                total = next((ln for ln in out.splitlines() if ln.strip().startswith("Total")), "")
                freed = total.replace("Total", "").strip() or "?"
                subprocess.Popen(["notify-send", "--app-name=DiskWatch", "--icon=drive-harddisk",
                                  "Nettoyage terminé", f"{freed} libérés."])
            self.refresh()

        proc.communicate_utf8_async(None, None, finished)


def screenshot(panel: Panel, path: str, then) -> None:
    """Rend le panneau dans un PNG — pour la documentation et les vérifications."""
    def shoot():
        w, h = panel.get_width(), panel.get_height()
        paintable = Gtk.WidgetPaintable.new(panel)
        snap = Gtk.Snapshot()
        paintable.snapshot(snap, w, h)
        tex = panel.get_native().get_renderer().render_texture(snap.to_node(), None)
        tex.save_to_png(path)
        then()
        return False
    GLib.timeout_add(1500, shoot)
