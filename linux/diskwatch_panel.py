"""Tableau de bord de DiskWatch pour Linux (GTK 4 + libadwaita).

Une vraie fenêtre de bureau, ouverte en grand : indicateurs en tête, grande
courbe interactive de l'espace libre avec les sessions d'agents IA en bandes
dessous, agents actifs en colonne, puis dossiers, historique des sessions et
nettoyage côte à côte. Tout s'adapte à la taille de la fenêtre.

Les dessins (anneau, courbe, barres) sont rendus avec pycairo à la taille et à
l'échelle réelles du widget, puis posés comme textures : cela évite de
dépendre de python3-gi-cairo, absent de nombreuses installations.
"""

from __future__ import annotations

import math
import subprocess
import sys
import threading
import time
from datetime import datetime

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gdk, GLib, Graphene, Gtk, Pango  # noqa: E402

import diskwatch as dw  # noqa: E402

FONT = "Ubuntu Sans"

WHITE = (1, 1, 1)
BLUE = (0.30, 0.55, 1.0)
CYAN = (0.13, 0.83, 0.93)
VIOLET = (0.61, 0.42, 1.0)
ORANGE = (1.0, 0.62, 0.26)
AMBER = (1.0, 0.82, 0.30)
RED = (1.0, 0.36, 0.36)
GREEN = (0.20, 0.83, 0.60)

SEV_GRADIENT = {"normal": (BLUE, CYAN), "warning": (ORANGE, AMBER), "critical": (RED, ORANGE)}

AGENT_COLORS = {
    "Claude Code": ((0.91, 0.52, 0.36), (1.0, 0.70, 0.45), "C"),
    "Codex": ((0.18, 0.78, 0.62), (0.45, 0.93, 0.75), "X"),
    "Gemini CLI": ((0.30, 0.52, 1.0), (0.62, 0.45, 1.0), "G"),
    "Aider": ((0.75, 0.40, 0.95), (0.95, 0.50, 0.85), "A"),
    "OpenCode": ((1.0, 0.75, 0.25), (1.0, 0.88, 0.45), "O"),
    "Cursor Agent": ((0.55, 0.62, 0.75), (0.78, 0.83, 0.92), "Cu"),
}


def agent_style(name: str):
    return AGENT_COLORS.get(name, ((0.55, 0.58, 0.66), (0.75, 0.78, 0.84), name[:1]))


CSS = """
window.dw-window {
  background: linear-gradient(160deg, #1c2030 0%, #13151b 45%, #101217 100%);
  color: #eef1f7;
}
window.dw-window headerbar {
  background: transparent; box-shadow: none; border: none; min-height: 52px; padding: 0 10px;
}
.dw-brand { font-weight: 800; font-size: 13pt; letter-spacing: 0.3px; }
.dw-brand-sub { font-size: 9.5pt; color: alpha(#eef1f7, 0.45); }
.dw-content { padding: 6px 24px 24px 24px; }

.dw-card {
  background: linear-gradient(180deg, alpha(#ffffff, 0.055), alpha(#ffffff, 0.025));
  border: 1px solid alpha(#ffffff, 0.07);
  border-radius: 20px;
  padding: 18px 20px;
  box-shadow: 0 8px 28px alpha(#000000, 0.30);
}
.dw-hero {
  background: radial-gradient(circle at 12% 30%, alpha(#4c8dff, 0.26), transparent 65%),
              linear-gradient(180deg, alpha(#ffffff, 0.06), alpha(#ffffff, 0.02));
}
.dw-hero.warning {
  background: radial-gradient(circle at 12% 30%, alpha(#ff9f43, 0.26), transparent 65%),
              linear-gradient(180deg, alpha(#ffffff, 0.06), alpha(#ffffff, 0.02));
}
.dw-hero.critical {
  background: radial-gradient(circle at 12% 30%, alpha(#ff5d5d, 0.30), transparent 65%),
              linear-gradient(180deg, alpha(#ffffff, 0.06), alpha(#ffffff, 0.02));
}

.dw-eyebrow { font-size: 8.5pt; font-weight: 800; letter-spacing: 1.6px; color: alpha(#eef1f7, 0.45); }
.dw-card-title { font-size: 12.5pt; font-weight: 800; }
.dw-huge { font-size: 46pt; font-weight: 800; letter-spacing: -1.5px; }
.dw-huge-unit { font-size: 20pt; font-weight: 700; color: alpha(#eef1f7, 0.55); margin-bottom: 10px; }
.dw-kpi-value { font-size: 21pt; font-weight: 800; letter-spacing: -0.5px; font-feature-settings: "tnum"; }
.dw-sub { color: alpha(#eef1f7, 0.62); font-size: 10.5pt; }
.dw-dim { color: alpha(#eef1f7, 0.42); font-size: 9.5pt; }
.dw-num { font-feature-settings: "tnum"; font-weight: 700; }
.dw-strong { font-weight: 700; }
.dw-th { font-size: 8.5pt; font-weight: 800; letter-spacing: 1.2px; color: alpha(#eef1f7, 0.4); }

.dw-up { color: #4ee3aa; }
.dw-down { color: #ffb067; }
.dw-crit { color: #ff7b7b; }

.dw-pill {
  border-radius: 999px; padding: 2px 10px; font-size: 9pt; font-weight: 800;
  font-feature-settings: "tnum";
  background: alpha(#ffffff, 0.07); color: alpha(#eef1f7, 0.6);
}
.dw-pill.up    { background: alpha(#34d399, 0.16); color: #4ee3aa; }
.dw-pill.down  { background: alpha(#ff9f43, 0.16); color: #ffb067; }
.dw-pill.crit  { background: alpha(#ff5d5d, 0.18); color: #ff7b7b; }
.dw-pill.live  { background: alpha(#34d399, 0.14); color: #4ee3aa; }
.dw-pill.none  { background: transparent; color: alpha(#eef1f7, 0.3); }

.dw-warn-line {
  border-radius: 10px; padding: 6px 12px;
  background: alpha(#ff9f43, 0.13); color: #ffb067; font-weight: 700;
}
.dw-warn-line.crit { background: alpha(#ff5d5d, 0.16); color: #ff8585; }

.dw-seg { background: alpha(#ffffff, 0.06); border-radius: 999px; padding: 3px; }
.dw-seg button {
  border-radius: 999px; min-height: 28px; min-width: 64px; padding: 0 14px;
  background: transparent; box-shadow: none; border: none;
  color: alpha(#eef1f7, 0.55); font-weight: 700;
}
.dw-seg button:checked {
  background: linear-gradient(135deg, #4c8dff, #8b6bff); color: white;
  box-shadow: 0 2px 10px alpha(#4c8dff, 0.45);
}

.dw-row { padding: 7px 4px; border-radius: 10px; }
.dw-row:hover { background: alpha(#ffffff, 0.04); }
.dw-agent-name { font-weight: 800; font-size: 11pt; }

.dw-ghost {
  border-radius: 999px; padding: 6px 16px; font-weight: 700;
  background: alpha(#ffffff, 0.07); color: #eef1f7; border: 1px solid alpha(#ffffff, 0.08);
}
.dw-ghost:hover { background: alpha(#ffffff, 0.12); }
.dw-primary {
  border-radius: 999px; padding: 6px 18px; font-weight: 800; color: white; border: none;
  background: linear-gradient(135deg, #4c8dff, #8b6bff);
  box-shadow: 0 3px 14px alpha(#6f7dff, 0.45);
}
.dw-primary:hover { background: linear-gradient(135deg, #5d99ff, #9a7dff); }
.dw-primary:disabled, .dw-ghost:disabled { opacity: 0.45; }
.dw-icon-btn {
  border-radius: 999px; min-width: 34px; min-height: 34px; padding: 0;
  background: alpha(#ffffff, 0.06); color: alpha(#eef1f7, 0.8);
}
.dw-icon-btn:hover { background: alpha(#ffffff, 0.12); }
.dw-chip {
  border-radius: 999px; padding: 3px 10px 3px 8px; font-size: 9pt; font-weight: 700;
  background: alpha(#ffffff, 0.05); color: alpha(#eef1f7, 0.7);
}
"""


# ─────────────────────────────────────────────────────────────── Données ──


def severity(free: int, cfg: dict) -> str:
    th = dw.sorted_thresholds(cfg)
    if not th:
        return "normal"
    severe = th[1] if len(th) >= 2 else th[0]
    g = dw.go(free)
    return "critical" if g < severe else "warning" if g < th[0] else "normal"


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
        self.cleanups = sorted(store.load_lines(store.cleanups), key=lambda c: c["t"])
        t = self.trend
        self.used_ratio = (t["total"] - t["free"]) / t["total"] if t["total"] else 0
        self.sev = severity(t["free"], self.cfg)

    def sessions_in(self, start: float) -> list[tuple[str, float, float]]:
        now = time.time()
        out = [(s["agent"], s["start"], s.get("end", now)) for s in self.finished if s.get("end", 0) >= start]
        out += [(s["agent"], s["start"], now) for s in self.live]
        return out

    def groups(self) -> list[dict]:
        """Sessions actives regroupées par agent et par projet."""
        groups: dict = {}
        for s in self.live:
            g = groups.setdefault((s["agent"], s["cwd"]), {"agent": s["agent"], "cwd": s["cwd"],
                                                          "start": s["start"], "n": 0, "used": None,
                                                          "proj": None, "pids": []})
            g["n"] += 1
            g["start"] = min(g["start"], s["start"])
            g["pids"].append(f"pid {s['pid']} — {s.get('argv', '')[:140]}")
            # L'espace libre est celui du volume entier : additionner les sessions
            # compterait plusieurs fois la même baisse. On garde la plus forte.
            if s.get("freeStart") is not None and s.get("freeNow") is not None:
                u = s["freeNow"] - s["freeStart"]
                g["used"] = u if g["used"] is None else min(g["used"], u)
            if s.get("projectStart") is not None:
                g["proj"] = s["projectStart"]
        return sorted(groups.values(), key=lambda x: (-x["n"], x["start"]))


# ───────────────────────────────────────────────────────── Rendu pycairo ──


def mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def rounded_rect(cr, x, y, w, h, r):
    r = max(0, min(r, h / 2, w / 2))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def text(cr, s, x, y, size=10, color=WHITE, alpha=0.5, bold=False, anchor="left"):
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
    return ext


class CairoView(Gtk.Widget):
    """Zone de dessin pycairo, redessinée à la taille et à l'échelle réelles.
    La texture est gardée en cache tant que ni la taille ni le survol ne changent."""

    def __init__(self, draw, min_w=-1, min_h=-1, hexpand=False, vexpand=False, hover=False):
        super().__init__(hexpand=hexpand, vexpand=vexpand)
        self.draw = draw
        self.set_size_request(min_w, min_h)
        self.hover_x: float | None = None
        self._key = None
        self._tex = None
        if hover:
            # Le contrôleur et la vue se référencent mutuellement à travers GTK :
            # Python ne peut pas libérer ce cycle. Une vue avec survol doit donc
            # être créée une seule fois et réutilisée, jamais recréée.
            motion = Gtk.EventControllerMotion()
            motion.connect("motion", self._on_motion)
            motion.connect("leave", self._on_leave)
            self.add_controller(motion)

    def _on_motion(self, _c, x, _y):
        self.hover_x = x
        self.queue_draw()

    def _on_leave(self, _c):
        self.hover_x = None
        self.queue_draw()

    def redraw(self):
        self._key = None
        self.queue_draw()

    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        if w <= 0 or h <= 0:
            return
        scale = max(1, self.get_scale_factor())
        key = (w, h, scale, self.hover_x)
        if key != self._key:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w * scale, h * scale)
            cr = cairo.Context(surf)
            cr.scale(scale, scale)
            fo = cairo.FontOptions()
            fo.set_antialias(cairo.ANTIALIAS_GRAY)
            fo.set_hint_style(cairo.HINT_STYLE_NONE)
            fo.set_hint_metrics(cairo.HINT_METRICS_OFF)
            cr.set_font_options(fo)
            try:
                self.draw(cr, w, h, self)
            except Exception as e:  # un dessin raté ne doit pas casser la fenêtre
                print(f"dessin : {e}", file=sys.stderr, flush=True)
            surf.flush()
            self._tex = Gdk.MemoryTexture.new(w * scale, h * scale, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                              GLib.Bytes.new(bytes(surf.get_data())), surf.get_stride())
            self._key = key
        snap.append_texture(self._tex, Graphene.Rect().init(0, 0, w, h))


def draw_ring(d: Data):
    def draw(cr, w, h, _v):
        c1, c2 = SEV_GRADIENT[d.sev]
        cx, cy = w / 2, h / 2
        lw = max(8, min(w, h) * 0.085)
        r = min(w, h) / 2 - lw - 2
        cr.set_line_width(lw)
        cr.set_source_rgba(1, 1, 1, 0.07)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()
        ratio = max(0.01, min(1, d.used_ratio))
        start, span = -math.pi / 2, 2 * math.pi * ratio
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for width, alpha in ((lw + 12, 0.10), (lw + 6, 0.16)):
            cr.set_line_width(width)
            cr.set_source_rgba(*mix(c1, c2, 0.5), alpha)
            cr.arc(cx, cy, r, start, start + span)
            cr.stroke()
        cr.set_line_width(lw)
        cr.set_line_cap(cairo.LINE_CAP_BUTT)
        steps = max(12, int(200 * ratio))
        for i in range(steps):
            cr.set_source_rgb(*mix(c1, c2, i / steps))
            cr.arc(cx, cy, r, start + span * i / steps, start + span * (i + 1) / steps + 0.01)
            cr.stroke()
        for ang, col in ((start, c1), (start + span, c2)):
            cr.set_source_rgb(*col)
            cr.arc(cx + r * math.cos(ang), cy + r * math.sin(ang), lw / 2, 0, 2 * math.pi)
            cr.fill()
        cr.set_source_rgba(1, 1, 1, 0.95)
        cr.arc(cx + r * math.cos(start + span), cy + r * math.sin(start + span), 3, 0, 2 * math.pi)
        cr.fill()
        text(cr, f"{round(d.used_ratio * 100)}", cx, cy + r * 0.18, size=r * 0.62, alpha=0.96, bold=True,
             anchor="center")
        text(cr, "% OCCUPÉ", cx, cy + r * 0.5, size=max(8, r * 0.16), alpha=0.5, bold=True, anchor="center")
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


def nice_step(span: float, target: int) -> float:
    raw = span / max(1, target)
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def draw_chart(panel):
    def draw(cr, w, h, view):
        d = panel.data
        hours = panel.window_hours
        now = time.time()
        start = now - hours * 3600
        pts = [(s["t"], s["free"]) for s in d.history if s["t"] >= start]
        if len(pts) >= 2 and pts[0][0] > start:
            start = pts[0][0] - (now - pts[0][0]) * 0.01
        sessions = d.sessions_in(start)
        totals: dict = {}
        for a, s0, s1 in sessions:
            totals[a] = totals.get(a, 0) + s1 - s0
        lanes = sorted(totals, key=lambda a: -totals[a])[:5]
        lane_h, lane_gap = 10, 8
        lanes_h = len(lanes) * (lane_h + lane_gap) + (14 if lanes else 0)
        left, right, top, axis_h = (110 if lanes else 10), 78, 12, 26
        pw, ph = w - left - right, h - top - axis_h - lanes_h
        c1, c2 = SEV_GRADIENT[d.sev]

        def X(t):
            return left + (t - start) / (now - start) * pw

        if len(pts) < 2 or ph < 40:
            text(cr, "Historique en cours de constitution…", left + pw / 2, top + ph / 2,
                 size=13, alpha=0.45, anchor="center")
        else:
            pts = downsample(pts, int(pw / 2))
            lo, hi = min(p[1] for p in pts), max(p[1] for p in pts)
            if hi - lo < 1_000_000_000:
                mid = (hi + lo) / 2
                lo, hi = mid - 500_000_000, mid + 500_000_000
            pad = (hi - lo) * 0.15
            lo, hi = lo - pad, hi + pad

            def Y(v):
                return top + (1 - (v - lo) / (hi - lo)) * ph

            # Grille horizontale sur des valeurs rondes
            step = nice_step(hi - lo, max(3, int(ph / 70)))
            v = math.ceil(lo / step) * step
            cr.set_line_width(1)
            while v <= hi:
                y = Y(v)
                cr.set_dash([2, 5])
                cr.set_source_rgba(1, 1, 1, 0.07)
                cr.move_to(left, y)
                cr.line_to(left + pw, y)
                cr.stroke()
                cr.set_dash([])
                text(cr, dw.size(int(v), 1 if step < 1e9 else 0), left + pw + 12, y + 4,
                     size=10.5, alpha=0.45, bold=True)
                v += step

            xy = [(X(t), Y(v)) for t, v in pts]

            def path():
                cr.move_to(*xy[0])
                for (x0, y0), (x1, y1) in zip(xy, xy[1:]):
                    xm = (x0 + x1) / 2
                    cr.curve_to(xm, y0, xm, y1, x1, y1)

            path()
            cr.line_to(xy[-1][0], top + ph)
            cr.line_to(xy[0][0], top + ph)
            cr.close_path()
            g = cairo.LinearGradient(0, top, 0, top + ph)
            g.add_color_stop_rgba(0, *c1, 0.36)
            g.add_color_stop_rgba(0.65, *c1, 0.08)
            g.add_color_stop_rgba(1, *c1, 0.0)
            cr.set_source(g)
            cr.fill()
            line = cairo.LinearGradient(left, 0, left + pw, 0)
            line.add_color_stop_rgb(0, *c1)
            line.add_color_stop_rgb(1, *c2)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            for lw, alpha in ((9, 0.09), (5, 0.16)):
                path()
                cr.set_source_rgba(*mix(c1, c2, 0.5), alpha)
                cr.set_line_width(lw)
                cr.stroke()
            path()
            cr.set_source(line)
            cr.set_line_width(2.6)
            cr.stroke()
            lx, ly = xy[-1]
            for rad, alpha in ((11, 0.14), (7, 0.3)):
                cr.set_source_rgba(*c2, alpha)
                cr.arc(lx, ly, rad, 0, 2 * math.pi)
                cr.fill()
            cr.set_source_rgb(1, 1, 1)
            cr.arc(lx, ly, 3.8, 0, 2 * math.pi)
            cr.fill()

            # Survol : réticule et bulle
            hx = view.hover_x
            if hx is not None and left <= hx <= left + pw:
                i = min(range(len(xy)), key=lambda k: abs(xy[k][0] - hx))
                px, py = xy[i]
                t, v = pts[i]
                cr.set_source_rgba(1, 1, 1, 0.25)
                cr.set_line_width(1)
                cr.move_to(px, top)
                cr.line_to(px, top + ph + lanes_h + axis_h - 6)
                cr.stroke()
                cr.set_source_rgb(*c2)
                cr.arc(px, py, 5.5, 0, 2 * math.pi)
                cr.fill()
                cr.set_source_rgb(1, 1, 1)
                cr.arc(px, py, 2.6, 0, 2 * math.pi)
                cr.fill()
                when = datetime.fromtimestamp(t).strftime("%d/%m %H:%M")
                active = sorted({a for a, s0, s1 in sessions if s0 <= t <= s1})
                lines = [dw.size(int(v), 1) + " libres", when] + ([", ".join(active)] if active else [])
                cr.select_font_face(FONT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                cr.set_font_size(11)
                bw = max(cr.text_extents(s).width for s in lines) + 24
                bh = 18 * len(lines) + 12
                bx = px + 14 if px + 14 + bw < left + pw else px - 14 - bw
                by = max(top, min(py - bh / 2, top + ph - bh))
                rounded_rect(cr, bx, by, bw, bh, 10)
                cr.set_source_rgba(0.08, 0.09, 0.12, 0.94)
                cr.fill_preserve()
                cr.set_source_rgba(1, 1, 1, 0.12)
                cr.stroke()
                for k, s in enumerate(lines):
                    text(cr, s, bx + 12, by + 22 + 18 * k, size=11 if k == 0 else 10,
                         alpha=0.95 if k == 0 else 0.55, bold=k == 0)

        # Axe du temps
        span = now - start
        fmt = "%H:%M" if span <= 36 * 3600 else "%d/%m"
        n_ticks = max(3, min(10, int(pw / 130)))
        for k in range(n_ticks):
            t = start + span * (k + 0.5) / n_ticks
            text(cr, datetime.fromtimestamp(t).strftime(fmt), X(t), top + ph + 18,
                 size=10, alpha=0.4, bold=True, anchor="center")

        # Bandes des sessions d'agents
        y0 = top + ph + axis_h + 10
        for i, name in enumerate(lanes):
            y = y0 + i * (lane_h + lane_gap)
            a1, a2, _ = agent_style(name)
            text(cr, name, 0, y + lane_h - 1, size=10.5, color=a2, alpha=0.95, bold=True)
            rounded_rect(cr, left, y, pw, lane_h, lane_h / 2)
            cr.set_source_rgba(1, 1, 1, 0.045)
            cr.fill()
            for a, s0, s1 in sessions:
                if a != name:
                    continue
                x0, x1 = max(left, X(s0)), min(left + pw, X(s1))
                if x1 - x0 < lane_h:
                    x0 = max(left, x1 - lane_h)
                g = cairo.LinearGradient(x0, 0, x1, 0)
                g.add_color_stop_rgb(0, *a1)
                g.add_color_stop_rgb(1, *a2)
                rounded_rect(cr, x0, y, x1 - x0, lane_h, lane_h / 2)
                cr.set_source(g)
                cr.fill()
    return draw


def draw_bar(fraction: float, colors):
    def draw(cr, w, h, _v):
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


def draw_avatar(name: str, live=True):
    def draw(cr, w, h, _v):
        a1, a2, initial = agent_style(name)
        g = cairo.LinearGradient(0, 0, w, h)
        g.add_color_stop_rgb(0, *a1)
        g.add_color_stop_rgb(1, *a2)
        rounded_rect(cr, 0, 0, w, h, w * 0.3)
        cr.set_source(g)
        cr.fill()
        text(cr, initial, w / 2, h / 2 + w * 0.15, size=w * 0.4, color=(0.08, 0.09, 0.11),
             alpha=0.92, bold=True, anchor="center")
        if live:
            cr.set_source_rgb(0.08, 0.09, 0.11)
            cr.arc(w - 4, h - 4, 5.5, 0, 2 * math.pi)
            cr.fill()
            cr.set_source_rgb(*GREEN)
            cr.arc(w - 4, h - 4, 3.5, 0, 2 * math.pi)
            cr.fill()
    return draw


def draw_dot(color):
    def draw(cr, w, h, _v):
        cr.set_source_rgb(*color)
        cr.arc(w / 2, h / 2, min(w, h) / 2, 0, 2 * math.pi)
        cr.fill()
    return draw


# ───────────────────────────────────────────────────────────── Widgets ──


def label(s="", css=(), xalign=0.0, ellipsize=False, hexpand=False, valign=None, wrap=False):
    lb = Gtk.Label(label=s, xalign=xalign, hexpand=hexpand)
    for c in css:
        lb.add_css_class(c)
    if ellipsize:
        lb.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
    if wrap:
        lb.set_wrap(True)
    if valign is not None:
        lb.set_valign(valign)
    return lb


def pill(value, invert=False, live=False, override=None):
    lb = label(override or dw.delta_or_dash(value), ("dw-pill",), xalign=0.5, valign=Gtk.Align.CENTER)
    if live:
        lb.add_css_class("live")
    elif value is not None and abs(value) >= dw.NOISE_FLOOR:
        lb.add_css_class("up" if (value < 0 if invert else value > 0) else "down")
    elif override is None:
        lb.add_css_class("none")
    return lb


def card(*css, spacing=14):
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    b.add_css_class("dw-card")
    for c in css:
        b.add_css_class(c)
    return b


def card_header(title: str, *extra):
    row = Gtk.Box(spacing=8)
    row.append(label(title, ("dw-card-title",), hexpand=True, valign=Gtk.Align.CENTER))
    for e in extra:
        row.append(e)
    return row


def empty(s: str):
    lb = label(s, ("dw-dim",), xalign=0.5, wrap=True)
    lb.set_justify(Gtk.Justification.CENTER)
    lb.set_margin_top(18)
    lb.set_margin_bottom(18)
    return lb


# ───────────────────────────────────────────────────────────── Fenêtre ──


class Panel(Adw.ApplicationWindow):
    def __init__(self, app, run_cli) -> None:
        super().__init__(application=app, title="DiskWatch", default_width=1440, default_height=900)
        self.set_size_request(1040, 680)
        self.add_css_class("dw-window")
        self.run_cli = run_cli
        self.data: Data | None = None
        self.window_hours = 24
        self.busy: str | None = None
        self.preview = None
        self.stale = False
        self.chart = CairoView(draw_chart(self), min_h=440, hexpand=True, vexpand=True, hover=True)

        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

        header = Adw.HeaderBar()
        brand = Gtk.Box(spacing=10)
        brand.append(Gtk.Image(icon_name="drive-harddisk-symbolic", pixel_size=20))
        brand.append(label("DiskWatch", ("dw-brand",)))
        brand.append(label("· disque et agents IA", ("dw-brand-sub",), valign=Gtk.Align.CENTER))
        header.pack_start(brand)
        header.set_title_widget(Gtk.Box())
        self.header_status = label("", ("dw-dim",), valign=Gtk.Align.CENTER)
        header.pack_end(self._icon_button("emblem-system-symbolic", "Réglages (config.json)",
                                          lambda: subprocess.Popen(["xdg-open", str(dw.CONFIG_DIR / "config.json")])))
        header.pack_end(self._icon_button("folder-open-symbolic", "Dossier des données",
                                          lambda: subprocess.Popen(["xdg-open", str(dw.DATA_DIR)])))
        copy = Gtk.Button(css_classes=["dw-ghost"], valign=Gtk.Align.CENTER)
        inner = Gtk.Box(spacing=6)
        inner.append(Gtk.Image(icon_name="edit-copy-symbolic"))
        inner.append(Gtk.Label(label="Copier le rapport"))
        copy.set_child(inner)
        copy.connect("clicked", self._copy_report)
        header.pack_end(copy)
        header.pack_end(self.header_status)

        self.root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.root.add_css_class("dw-content")
        self.scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.scroller.set_child(self.root)
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(self.scroller)
        self.set_content(view)
        self.maximize()
        self.refresh()
        self.connect("notify::suspended", self._on_suspended)
        GLib.timeout_add_seconds(30, self._tick)

    # Utilitaires
    @staticmethod
    def _icon_button(icon, tip, cb):
        b = Gtk.Button(icon_name=icon, tooltip_text=tip, css_classes=["dw-icon-btn"], valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: cb())
        return b

    def _on_key(self, _c, keyval, *_a):
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        if keyval == Gdk.KEY_F5:
            self.refresh()
            return True
        return False

    def _tick(self) -> bool:
        if self.busy or not self.get_visible():
            return True
        if self.is_suspended():  # réduite, masquée ou écran verrouillé : rien à dessiner
            self.stale = True
        else:
            self.refresh()
        return True

    def _on_suspended(self, *_a) -> None:
        if self.stale and not self.is_suspended() and not self.busy:
            self.refresh()

    def refresh(self) -> None:
        try:
            self.data = Data()
        except Exception as e:  # données illisibles : on garde l'affichage précédent
            print(f"tableau de bord : {e}", file=sys.stderr, flush=True)
            return
        self.stale = False
        adj = self.scroller.get_vadjustment()
        scroll = adj.get_value()
        while (child := self.root.get_first_child()) is not None:
            self.root.remove(child)
        self.root.append(self.build_kpis())

        middle = Gtk.Box(spacing=18)
        middle.append(self.build_chart())
        middle.append(self.build_agents())
        self.root.append(middle)

        bottom = Gtk.Box(spacing=18, homogeneous=True)
        bottom.append(self.build_folders())
        bottom.append(self.build_history())
        bottom.append(self.build_cleanup())
        self.root.append(bottom)

        if not self.busy:
            self.header_status.set_label(f"Actualisé à {datetime.now().strftime('%H:%M:%S')}")

        def restore():
            adj.set_value(scroll)
            return False
        GLib.idle_add(restore)

    # Rangée d'indicateurs
    def build_kpis(self):
        d = self.data
        row = Gtk.Box(spacing=18)

        hero = card("dw-hero", d.sev)
        hero.set_size_request(480, -1)
        inner = Gtk.Box(spacing=22, vexpand=True)
        inner.append(CairoView(draw_ring(d), 150, 150))
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
        col.append(label("ESPACE LIBRE", ("dw-eyebrow",)))
        big = Gtk.Box(spacing=8)
        big.append(label(dw.size(d.trend["free"]).replace(" Go", ""), ("dw-huge",)))
        big.append(label("Go", ("dw-huge-unit",), valign=Gtk.Align.END))
        col.append(big)
        col.append(label(f"sur {dw.size(d.trend['total'])} · {dw.size(d.trend['total'] - d.trend['free'])} utilisés",
                         ("dw-sub",)))
        ttf = dw.time_to_full(d.trend)
        if ttf:
            w = label(f"⏱  Saturation dans {dw.duration(ttf)} à ce rythme", ("dw-warn-line",))
            w.set_margin_top(10)
            if ttf < 7 * 86400:
                w.add_css_class("crit")
            col.append(w)
        inner.append(col)
        hero.append(inner)
        row.append(hero)

        t = d.trend
        tiles = Gtk.Grid(column_spacing=18, row_spacing=18, column_homogeneous=True, row_homogeneous=True,
                         hexpand=True)
        specs = [
            ("TENDANCE 3 H", dw.rate(t["rate"]) if t["rate"] is not None else "—",
             "vitesse de variation", t["rate"], 1e8),
            ("VARIATION 1 H", dw.delta_or_dash(t["d1h"]), "espace libre gagné ou perdu", t["d1h"], dw.NOISE_FLOOR),
            ("VARIATION 24 H", dw.delta_or_dash(t["d24h"]), "sur la dernière journée", t["d24h"], dw.NOISE_FLOOR),
            ("VARIATION 7 J", dw.delta_or_dash(t["d7d"]), "sur la dernière semaine", t["d7d"], dw.NOISE_FLOOR),
        ]
        n_live = len(d.live)
        n_groups = len(d.groups())
        specs.append(("AGENTS IA ACTIFS", str(n_live),
                      f"{n_groups} chantier{'s' if n_groups > 1 else ''} en parallèle" if n_live else "aucune session",
                      None, 0))
        lc = d.cleanups[-1] if d.cleanups else None
        specs.append(("DERNIER NETTOYAGE", dw.nbytes(lc["freed"]) if lc and lc["freed"] else ("rien" if lc else "—"),
                      dw.age(lc["t"]) if lc else "jamais lancé", None, 0))
        for i, (title, value, sub, raw, noise) in enumerate(specs):
            c = card(spacing=4)
            c.append(label(title, ("dw-eyebrow",)))
            v = label(value, ("dw-kpi-value",))
            if raw is not None and abs(raw) >= noise:
                v.add_css_class("dw-up" if raw > 0 else "dw-down")
            if title.startswith("AGENTS") and n_live:
                v.add_css_class("dw-up")
            c.append(v)
            c.append(label(sub, ("dw-dim",), ellipsize=True))
            tiles.attach(c, i % 3, i // 3, 1, 1)
        row.append(tiles)
        return row

    # Courbe
    def build_chart(self):
        c = card(spacing=10)
        c.set_hexpand(True)
        seg = Gtk.Box(css_classes=["dw-seg"], valign=Gtk.Align.CENTER)
        first = None
        for hours, s in ((6, "6 h"), (24, "24 h"), (168, "7 jours"), (720, "30 jours")):
            b = Gtk.ToggleButton(label=s, active=hours == self.window_hours)
            if first:
                b.set_group(first)
            else:
                first = b
            b.connect("toggled", self._on_window, hours)
            seg.append(b)
        c.append(card_header("Espace libre", seg))
        c.append(label("Survolez la courbe pour lire une valeur ; les bandes montrent quand chaque agent IA tournait.",
                       ("dw-dim",)))
        if (old := self.chart.get_parent()) is not None:
            old.remove(self.chart)
        self.chart.redraw()
        c.append(self.chart)
        return c

    def _on_window(self, button, hours) -> None:
        if button.get_active() and hours != self.window_hours:
            self.window_hours = hours
            self.chart.redraw()

    # Agents actifs
    def build_agents(self):
        d = self.data
        c = card(spacing=8)
        c.set_size_request(440, -1)
        c.set_hexpand(False)
        c.append(card_header("Agents IA actifs",
                             pill(None, live=bool(d.live),
                                  override=f"{len(d.live)} session{'s' if len(d.live) > 1 else ''}")))
        groups = d.groups()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        if not groups:
            box.append(empty("Aucune session en cours.\nDiskWatch repère les agents toutes les 30 s."))
        for g in groups:
            row = Gtk.Box(spacing=14)
            row.add_css_class("dw-row")
            row.append(CairoView(draw_avatar(g["agent"]), 40, 40, ))
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER, spacing=2)
            name = Gtk.Box(spacing=6)
            name.append(label(g["agent"], ("dw-agent-name",)))
            if g["n"] > 1:
                name.append(label(f"×{g['n']}", ("dw-pill",), valign=Gtk.Align.CENTER))
            col.append(name)
            col.append(label(dw.abbreviate(g["cwd"]) or "?", ("dw-dim",), ellipsize=True))
            if g["proj"] is not None:
                col.append(label(f"projet de {dw.size(g['proj'])} au démarrage", ("dw-dim",)))
            row.append(col)
            right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, valign=Gtk.Align.CENTER)
            right.append(label(dw.duration(time.time() - g["start"]), ("dw-num", "dw-sub"), xalign=1))
            u = g["used"]
            right.append(pill(u, override=None if u is not None and abs(u) >= dw.NOISE_FLOOR else "disque —"))
            row.append(right)
            row.set_tooltip_text("\n".join(g["pids"]))
            box.append(row)
        sc = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        sc.set_child(box)
        c.append(sc)

        known = list((d.cfg.get("agentSignatures") or {}).keys())
        if known:
            c.append(label("AGENTS RECONNUS", ("dw-eyebrow",)))
            flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4,
                               row_spacing=6, column_spacing=6, homogeneous=False)
            for name in known:
                chip = Gtk.Box(spacing=6, css_classes=["dw-chip"])
                chip.append(CairoView(draw_dot(agent_style(name)[1]), 8, 8))
                chip.append(Gtk.Label(label=name))
                flow.append(chip)
            c.append(flow)
        return c

    # Dossiers
    def build_folders(self):
        d = self.data
        c = card(spacing=10)
        refresh = self._icon_button("view-refresh-symbolic", "Mesurer maintenant", self._scan)
        refresh.set_sensitive(self.busy is None)
        when = f"mesurés {dw.age(d.folders['current']['t'])}" if d.rows else "pas encore mesurés"
        c.append(card_header("Dossiers surveillés", label(when, ("dw-dim",), valign=Gtk.Align.CENTER), refresh))
        if not d.rows:
            c.append(empty("La première mesure arrive dans quelques minutes."))
            return c
        grid = Gtk.Grid(column_spacing=14, row_spacing=8)
        for col, (s, xa) in enumerate((("DOSSIER", 0), ("TAILLE", 1), ("VARIATION", 1))):
            grid.attach(label(s, ("dw-th",), xalign=xa), col, 0, 1, 1)
        biggest = max(r["size"] for r in d.rows) or 1
        top = d.rows[0]["path"] if d.rows[0]["delta"] and d.rows[0]["delta"] >= dw.NOISE_FLOOR else None
        for i, r in enumerate(d.rows[:12]):
            y = 1 + i * 2
            grid.attach(label(dw.abbreviate(dw.expand(r["path"])), ("dw-strong",), ellipsize=True, hexpand=True),
                        0, y, 1, 1)
            grid.attach(label(dw.size(r["size"]), ("dw-num",), xalign=1), 1, y, 1, 1)
            p = pill(r["delta"], invert=True)
            p.set_halign(Gtk.Align.END)
            grid.attach(p, 2, y, 1, 1)
            colors = (ORANGE, AMBER) if r["path"] == top else (BLUE, VIOLET)
            grid.attach(CairoView(draw_bar(r["size"] / biggest, colors), min_h=5, hexpand=True), 0, y + 1, 3, 1)
        c.append(grid)
        return c

    # Historique des sessions
    def build_history(self):
        d = self.data
        c = card(spacing=10)
        n = len(d.finished)
        c.append(card_header("Sessions d'agents terminées",
                             label(f"{n} enregistrée{'s' if n > 1 else ''}", ("dw-dim",), valign=Gtk.Align.CENTER)))
        if not d.finished:
            c.append(empty("Aucune session terminée pour l'instant.\nChaque fin de session est enregistrée avec "
                           "l'espace consommé et la croissance de son projet."))
            return c
        grid = Gtk.Grid(column_spacing=14, row_spacing=10)
        for col, (s, xa) in enumerate((("AGENT · PROJET", 0), ("FIN", 1), ("DURÉE", 1), ("PROJET", 1))):
            grid.attach(label(s, ("dw-th",), xalign=xa), col, 0, 1, 1)
        for i, s in enumerate(reversed(d.finished[-12:])):
            y = i + 1
            end = s.get("end", s["t"])
            who = Gtk.Box(spacing=10, hexpand=True)
            who.append(CairoView(draw_dot(agent_style(s["agent"])[1]), 9, 9))
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            inner.append(label(s["agent"], ("dw-strong",)))
            inner.append(label(dw.abbreviate(s["cwd"]), ("dw-dim",), ellipsize=True))
            who.append(inner)
            grid.attach(who, 0, y, 1, 1)
            grid.attach(label(dw.age(end), ("dw-dim",), xalign=1), 1, y, 1, 1)
            grid.attach(label(dw.duration(max(1, end - s["start"])), ("dw-num",), xalign=1), 2, y, 1, 1)
            proj = None
            if s.get("projectStart") is not None and s.get("projectEnd") is not None:
                proj = s["projectEnd"] - s["projectStart"]
            p = pill(proj, invert=True)
            p.set_halign(Gtk.Align.END)
            grid.attach(p, 3, y, 1, 1)
        c.append(grid)
        return c

    # Nettoyage
    def build_cleanup(self):
        d = self.data
        c = card(spacing=10)
        prev = Gtk.Button(label="Aperçu", css_classes=["dw-ghost"], valign=Gtk.Align.CENTER,
                          sensitive=self.busy is None)
        prev.connect("clicked", lambda *_: self._clean(dry=True))
        go_btn = Gtk.Button(label="Nettoyer", css_classes=["dw-primary"], valign=Gtk.Align.CENTER,
                            sensitive=self.busy is None)
        go_btn.connect("clicked", lambda *_: self._clean(dry=False))
        c.append(card_header("Nettoyage", prev, go_btn))
        cfg = d.cfg
        rules = [dw.CLEANUP_RULES[k][0] for k in dw.CLEANUP_RULES if cfg["cleanupRules"].get(k)]
        auto = (f"Automatique toutes les {cfg['cleanupIntervalHours']} h, fichiers inactifs depuis "
                f"{cfg['cleanupMinAgeHours']} h" if cfg["cleanupEnabled"] else "Nettoyage automatique désactivé")
        c.append(label(auto, ("dw-sub",), wrap=True))
        c.append(label("Règles : " + (", ".join(rules) or "aucune"), ("dw-dim",), wrap=True))

        if self.busy in ("clean", "preview"):
            c.append(empty("Calcul de l'aperçu…" if self.busy == "preview" else "Nettoyage en cours…"))
        elif self.preview is not None:
            r = self.preview
            c.append(label("APERÇU — RIEN N'A ÉTÉ SUPPRIMÉ", ("dw-eyebrow",)))
            total = Gtk.Box(spacing=10)
            total.append(label(dw.nbytes(r.total), ("dw-kpi-value",)))
            total.append(label(f"supprimables · {r.count} élément{'s' if r.count > 1 else ''} · "
                               f"{len(r.kept)} gardé{'s' if len(r.kept) > 1 else ''}", ("dw-dim",),
                               valign=Gtk.Align.CENTER))
            c.append(total)
            for rule, (title, _) in dw.CLEANUP_RULES.items():
                if not cfg["cleanupRules"].get(rule):
                    continue
                amount = r.by_rule.get(rule, 0)
                row = Gtk.Box(spacing=8)
                row.append(label(title, ellipsize=True, hexpand=True))
                row.append(label(dw.nbytes(amount), ("dw-num",), xalign=1))
                c.append(row)
            for error in r.errors[:3]:
                c.append(label(error, ("dw-dim",), wrap=True))
            if not r.items and not r.errors:
                c.append(label("Rien à supprimer : tout est récent ou en cours d'utilisation.", ("dw-dim",), wrap=True))
        else:
            c.append(label("DERNIERS PASSAGES", ("dw-eyebrow",)))
            if not d.cleanups:
                c.append(label("Aucun passage pour l'instant.", ("dw-dim",)))
            for rec in reversed(d.cleanups[-6:]):
                row = Gtk.Box(spacing=8)
                kind = "urgence" if rec.get("urgent") else "auto" if rec.get("auto") else "manuel"
                row.append(label(datetime.fromtimestamp(rec["t"]).strftime("%d/%m %H:%M"), ("dw-num",)))
                row.append(label(kind, ("dw-dim",), hexpand=True))
                row.append(pill(rec["freed"] or None,
                                override=f"{dw.nbytes(rec['freed'])} libérés" if rec["freed"] else "rien à nettoyer"))
                c.append(row)
        return c

    # Actions
    def _copy_report(self, *_):
        out = subprocess.run(self.run_cli + ["status"], capture_output=True, text=True).stdout
        self.get_clipboard().set(out)
        self.header_status.set_label("Rapport copié dans le presse-papiers")

    def _scan(self):
        subprocess.Popen(self.run_cli + ["scan"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.header_status.set_label("Mesure des dossiers demandée — résultat d'ici quelques minutes")

    def _clean(self, dry: bool) -> None:
        if self.busy:
            return
        self.busy = "preview" if dry else "clean"
        self.preview = None
        self.refresh()
        cfg = self.data.cfg

        def work():
            r, err = None, None
            try:
                with dw.CleanLock():
                    r = dw.Cleaner().run(cfg, urgent=False, dry_run=dry)
                if not dry and r.status != "aborted":
                    store = dw.Store()
                    store.append_line(store.cleanups, r.record())
            except Exception as e:
                err = str(e)
            GLib.idle_add(self._clean_done, r, dry, err)

        threading.Thread(target=work, daemon=True).start()

    def _clean_done(self, r, dry, err):
        self.busy = None
        if err:
            self.header_status.set_label(f"Nettoyage impossible : {err}")
        elif dry:
            self.preview = r
        else:
            self.header_status.set_label(f"Nettoyage terminé : {dw.nbytes(r.total)} libérés")
            subprocess.Popen(["notify-send", "--app-name=DiskWatch", "--icon=drive-harddisk",
                              "Nettoyage terminé", f"{dw.nbytes(r.total)} libérés."])
        self.refresh()
        return False


def screenshot(panel: Panel, path: str, then) -> None:
    """Rend la fenêtre dans un PNG — pour la documentation et les vérifications."""
    def shoot():
        w, h = panel.get_width(), panel.get_height()
        paintable = Gtk.WidgetPaintable.new(panel)
        snap = Gtk.Snapshot()
        paintable.snapshot(snap, w, h)
        tex = panel.get_native().get_renderer().render_texture(snap.to_node(), None)
        tex.save_to_png(path)
        then()
        return False
    GLib.timeout_add(2000, shoot)
