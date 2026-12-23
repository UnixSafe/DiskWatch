// DiskWatch — menu graphique dans la barre du haut de GNOME Shell.
//
// L'extension n'a aucune logique de surveillance : elle lit les fichiers que
// le service `diskwatch` écrit dans ~/.local/share/diskwatch et lance la
// commande `diskwatch` pour les actions. L'espace libre de la barre est lu
// directement (Gio), pour rester juste même entre deux relevés du service.

import Cairo from 'cairo';
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Gio from 'gi://Gio';
import Shell from 'gi://Shell';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';

const HOME = GLib.get_home_dir();
const DATA = GLib.build_filenamev([GLib.get_user_data_dir(), 'diskwatch']);
const CONFIG = GLib.build_filenamev([GLib.get_user_config_dir(), 'diskwatch', 'config.json']);
const CLI = GLib.build_filenamev([HOME, '.local', 'bin', 'diskwatch']);
const NOISE = 50e6;
const FONT = 'Ubuntu Sans';

const BLUE = [0.30, 0.55, 1.0];
const CYAN = [0.13, 0.83, 0.93];
const VIOLET = [0.61, 0.42, 1.0];
const ORANGE = [1.0, 0.62, 0.26];
const AMBER = [1.0, 0.82, 0.30];
const RED = [1.0, 0.36, 0.36];
const GREEN = [0.20, 0.83, 0.60];
const SEV = {normal: [BLUE, CYAN], warning: [ORANGE, AMBER], critical: [RED, ORANGE]};
const AGENTS = {
    'Claude Code': [[0.91, 0.52, 0.36], [1.0, 0.70, 0.45], 'C'],
    'Codex': [[0.18, 0.78, 0.62], [0.45, 0.93, 0.75], 'X'],
    'Gemini CLI': [[0.30, 0.52, 1.0], [0.62, 0.45, 1.0], 'G'],
    'Aider': [[0.75, 0.40, 0.95], [0.95, 0.50, 0.85], 'A'],
    'OpenCode': [[1.0, 0.75, 0.25], [1.0, 0.88, 0.45], 'O'],
    'Cursor Agent': [[0.55, 0.62, 0.75], [0.78, 0.83, 0.92], 'Cu'],
};
const agentStyle = name => AGENTS[name] ?? [[0.55, 0.58, 0.66], [0.75, 0.78, 0.84], name.slice(0, 1)];

// ─────────────────────────────────────────────────────────── Formats ──

const num = (v, d) => v.toFixed(d).replace('.', ',').replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
const size = (b, d = null) => {
    const g = b / 1e9;
    return `${num(g, d ?? (g < 10 ? 1 : 0))} Go`;
};
const nbytes = b => b >= 1e9 ? size(b) : b >= 1e6 ? `${num(b / 1e6, b < 1e7 ? 1 : 0)} Mo`
    : b >= 1e3 ? `${num(b / 1e3, 0)} Ko` : `${b} o`;
const delta = b => `${b >= 0 ? '+' : '−'}${size(Math.abs(b), Math.abs(b) < 1e10 ? 1 : 0)}`;
const deltaOrDash = b => b === null || b === undefined || Math.abs(b) < NOISE ? '—' : delta(b);
const rate = r => `${r >= 0 ? '+' : '−'}${num(Math.abs(r) / 1e9, 1)} Go/h`;
const duration = s => {
    if (s < 60) return `${Math.floor(s)} s`;
    if (s < 3600) return `${Math.floor(s / 60)} min`;
    if (s < 48 * 3600) {
        const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
        return m ? `${h} h ${String(m).padStart(2, '0')}` : `${h} h`;
    }
    const d = Math.floor(s / 86400);
    return d < 60 ? `${d} j` : `${Math.round(d / 30.44)} mois`;
};
const age = t => {
    const s = Date.now() / 1000 - t;
    if (s < 90) return "à l'instant";
    if (s < 3600) return `il y a ${Math.floor(s / 60)} min`;
    if (s < 86400) return `il y a ${Math.floor(s / 3600)} h`;
    const d = Math.floor(s / 86400);
    return d === 1 ? 'hier' : `il y a ${d} jours`;
};
const abbreviate = p => p === 'docker' ? 'Docker' : p === HOME || p?.startsWith(`${HOME}/`) ? `~${p.slice(HOME.length)}` : p ?? '';
const expand = p => p.startsWith('~') ? HOME + p.slice(1) : p;
const hhmm = t => {
    const d = new Date(t * 1000);
    return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
};
const ddmm = t => {
    const d = new Date(t * 1000);
    return `${String(d.getDate()).padStart(2, '0')}/${String(d.getMonth() + 1).padStart(2, '0')}`;
};

// ─────────────────────────────────────────────────────────── Données ──

function readText(path) {
    try {
        const [ok, bytes] = GLib.file_get_contents(path);
        return ok ? new TextDecoder().decode(bytes) : null;
    } catch {
        return null;
    }
}

function readJson(path, fallback) {
    const t = readText(path);
    if (t === null) return fallback;
    try {
        return JSON.parse(t);
    } catch {
        return fallback;
    }
}

function readLines(path, since = 0) {
    const t = readText(path);
    if (!t) return [];
    const out = [];
    for (const line of t.split('\n')) {
        if (!line) continue;
        try {
            const o = JSON.parse(line);
            if ((o.t ?? 0) >= since) out.push(o);
        } catch {}
    }
    return out;
}

function diskNow() {
    try {
        const info = Gio.File.new_for_path(HOME).query_filesystem_info('filesystem::free,filesystem::size', null);
        return {
            t: Date.now() / 1000,
            free: Number(info.get_attribute_uint64('filesystem::free')),
            total: Number(info.get_attribute_uint64('filesystem::size')),
        };
    } catch {
        return null;
    }
}

function thresholds() {
    const cfg = readJson(CONFIG, {});
    const th = [...new Set(cfg.lowSpaceThresholdsGo ?? [60, 30, 15, 7])].sort((a, b) => b - a);
    return th;
}

function severity(free, th) {
    if (!th.length) return 'normal';
    const g = free / 1e9;
    const severe = th.length >= 2 ? th[1] : th[0];
    return g < severe ? 'critical' : g < th[0] ? 'warning' : 'normal';
}

function sampleAgo(hist, ago) {
    const target = Date.now() / 1000 - ago;
    const tol = Math.max(900, ago * 0.25);
    let best = null;
    for (const s of hist) {
        const d = Math.abs(s.t - target);
        if (d <= tol && (!best || d < Math.abs(best.t - target))) best = s;
    }
    return best;
}

function trend(hist) {
    const t = {free: 0, total: 0, d1h: null, d24h: null, d7d: null, rate: null};
    const last = hist.at(-1);
    if (!last) return t;
    t.free = last.free;
    t.total = last.total;
    for (const [k, a] of [['d1h', 3600], ['d24h', 86400], ['d7d', 604800]]) {
        const s = sampleAgo(hist, a);
        if (s) t[k] = last.free - s.free;
    }
    const recent = hist.filter(s => s.t >= Date.now() / 1000 - 3 * 3600);
    if (recent.length >= 3) {
        const hours = (recent.at(-1).t - recent[0].t) / 3600;
        if (hours > 0.2) t.rate = (recent.at(-1).free - recent[0].free) / hours;
    }
    return t;
}

function timeToFull(t) {
    if (t.rate === null || t.rate >= -1e8) return null;
    const s = t.free / -t.rate * 3600;
    return s < 365 * 86400 ? s : null;
}

function folderRows(folders) {
    const cur = folders.current, prev = folders.previous;
    if (!cur) return [];
    const rows = Object.entries(cur.sizes).map(([path, sz]) => ({
        path, size: sz, delta: prev && path in prev.sizes ? sz - prev.sizes[path] : null,
    }));
    const key = r => r.delta !== null && r.delta >= NOISE ? r.delta : 0;
    return rows.sort((a, b) => key(b) - key(a) || b.size - a.size);
}

function loadAll() {
    const now = Date.now() / 1000;
    const hist = readLines(GLib.build_filenamev([DATA, 'history.jsonl']), now - 31 * 86400);
    const d = diskNow();
    if (d) hist.push(d);
    const live = Object.values(readJson(GLib.build_filenamev([DATA, 'agents-live.json']), {}));
    const finished = readLines(GLib.build_filenamev([DATA, 'agents.jsonl']), now - 31 * 86400);
    const folders = readJson(GLib.build_filenamev([DATA, 'folders.json']), {});
    const cleanups = readLines(GLib.build_filenamev([DATA, 'cleanups.jsonl']));
    const t = trend(hist);
    return {
        hist, live, finished, folders, t,
        rows: folderRows(folders),
        lastCleanup: cleanups.reduce((a, c) => !a || c.t > a.t ? c : a, null),
        usedRatio: t.total ? (t.total - t.free) / t.total : 0,
        sev: severity(t.free, thresholds()),
    };
}

function sessionsSince(d, start) {
    const now = Date.now() / 1000;
    const out = d.finished.filter(s => (s.end ?? 0) >= start).map(s => [s.agent, s.start, s.end ?? now]);
    for (const s of d.live) out.push([s.agent, s.start, now]);
    return out;
}

// ─────────────────────────────────────────────────────────── Cairo ──

const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);

function roundedRect(cr, x, y, w, h, r) {
    r = Math.min(r, h / 2, w / 2);
    cr.newSubPath();
    cr.arc(x + w - r, y + r, r, -Math.PI / 2, 0);
    cr.arc(x + w - r, y + h - r, r, 0, Math.PI / 2);
    cr.arc(x + r, y + h - r, r, Math.PI / 2, Math.PI);
    cr.arc(x + r, y + r, r, Math.PI, 3 * Math.PI / 2);
    cr.closePath();
}

function text(cr, s, x, y, {size: sz = 9.5, color = [1, 1, 1], alpha = 0.5, bold = false, anchor = 'left'} = {}) {
    cr.selectFontFace(FONT, Cairo.FontSlant.NORMAL, bold ? Cairo.FontWeight.BOLD : Cairo.FontWeight.NORMAL);
    cr.setFontSize(sz);
    const e = cr.textExtents(s);
    if (anchor === 'center') x -= e.width / 2 + e.xBearing;
    else if (anchor === 'right') x -= e.width + e.xBearing;
    cr.setSourceRGBA(...color, alpha);
    cr.moveTo(x, y);
    cr.showText(s);
}

function drawingArea(w, h, draw) {
    const area = new St.DrawingArea({width: w, height: h});
    area.connect('repaint', a => {
        const cr = a.get_context();
        const [aw, ah] = a.get_surface_size();
        try {
            draw(cr, aw, ah);
        } catch (e) {
            logError(e, 'DiskWatch');
        }
        cr.$dispose();
    });
    return area;
}

function drawRing(cr, w, h, ratio, sev, {thin = false, label = true} = {}) {
    const [c1, c2] = SEV[sev];
    const cx = w / 2, cy = h / 2;
    const lw = thin ? 2.6 : 8;
    const r = Math.min(w, h) / 2 - (thin ? 2 : 8);
    cr.setLineWidth(lw);
    cr.setSourceRGBA(1, 1, 1, thin ? 0.25 : 0.07);
    cr.arc(cx, cy, r, 0, 2 * Math.PI);
    cr.stroke();
    ratio = Math.max(0.01, Math.min(1, ratio));
    const start = -Math.PI / 2, span = 2 * Math.PI * ratio;
    if (!thin) {
        cr.setLineCap(Cairo.LineCap.ROUND);
        for (const [lwx, a] of [[lw + 10, 0.10], [lw + 5, 0.16]]) {
            cr.setLineWidth(lwx);
            cr.setSourceRGBA(...mix(c1, c2, 0.5), a);
            cr.arc(cx, cy, r, start, start + span);
            cr.stroke();
        }
    }
    cr.setLineWidth(lw);
    cr.setLineCap(Cairo.LineCap.BUTT);
    const steps = Math.max(12, Math.floor(160 * ratio));
    for (let i = 0; i < steps; i++) {
        cr.setSourceRGB(...mix(c1, c2, i / steps));
        cr.arc(cx, cy, r, start + span * i / steps, start + span * (i + 1) / steps + 0.01);
        cr.stroke();
    }
    for (const [ang, col] of [[start, c1], [start + span, c2]]) {
        cr.setSourceRGB(...col);
        cr.arc(cx + r * Math.cos(ang), cy + r * Math.sin(ang), lw / 2, 0, 2 * Math.PI);
        cr.fill();
    }
    if (!label) return;
    const ex = cx + r * Math.cos(start + span), ey = cy + r * Math.sin(start + span);
    cr.setSourceRGBA(1, 1, 1, 0.95);
    cr.arc(ex, ey, 2.5, 0, 2 * Math.PI);
    cr.fill();
    text(cr, `${Math.round(ratio * 100)}`, cx, cy + 5, {size: 22, alpha: 0.96, bold: true, anchor: 'center'});
    text(cr, '% OCCUPÉ', cx, cy + 18, {size: 7.5, alpha: 0.5, bold: true, anchor: 'center'});
}

function downsample(pts, n) {
    if (pts.length <= n) return pts;
    const step = pts.length / n, out = [];
    for (let i = 0; i < n; i++) {
        const c = pts.slice(Math.floor(i * step), Math.floor((i + 1) * step));
        const chunk = c.length ? c : [pts.at(-1)];
        out.push([chunk.reduce((a, p) => a + p[0], 0) / chunk.length,
            chunk.reduce((a, p) => a + p[1], 0) / chunk.length]);
    }
    return out;
}

function laneNames(d, start) {
    const tot = {};
    for (const [a, s, e] of sessionsSince(d, start)) tot[a] = (tot[a] ?? 0) + e - s;
    return Object.keys(tot).sort((a, b) => tot[b] - tot[a]).slice(0, 4);
}

function drawChart(cr, w, h, d, hours) {
    const now = Date.now() / 1000;
    let start = now - hours * 3600;
    let pts = d.hist.filter(s => s.t >= start).map(s => [s.t, s.free]);
    if (pts.length >= 2 && pts[0][0] > start) start = pts[0][0] - (now - pts[0][0]) * 0.02;
    const sessions = sessionsSince(d, start);
    const lanes = laneNames(d, start);
    const laneH = 7, laneGap = 6;
    const lanesH = lanes.length ? lanes.length * (laneH + laneGap) + 8 : 0;
    const right = 56, top = 8, axisH = 20;
    const pw = w - right, ph = h - top - axisH - lanesH;
    const [c1, c2] = SEV[d.sev];

    cr.setLineWidth(1);
    cr.setDash([2, 4], 0);
    for (let k = 0; k < 4; k++) {
        const y = top + ph * k / 3;
        cr.setSourceRGBA(1, 1, 1, 0.07);
        cr.moveTo(0, y);
        cr.lineTo(pw, y);
        cr.stroke();
    }
    cr.setDash([], 0);

    const X = t => (t - start) / (now - start) * pw;
    if (pts.length < 2) {
        text(cr, 'Historique en cours de constitution…', pw / 2, top + ph / 2 + 4,
            {size: 10, alpha: 0.45, anchor: 'center'});
    } else {
        pts = downsample(pts, Math.floor(pw / 2));
        let lo = Math.min(...pts.map(p => p[1])), hi = Math.max(...pts.map(p => p[1]));
        if (hi - lo < 1e9) {
            const mid = (hi + lo) / 2;
            lo = mid - 5e8;
            hi = mid + 5e8;
        }
        const pad = (hi - lo) * 0.18;
        lo -= pad;
        hi += pad;
        const Y = v => top + (1 - (v - lo) / (hi - lo)) * ph;
        const xy = pts.map(([t, v]) => [X(t), Y(v)]);
        const path = () => {
            cr.moveTo(...xy[0]);
            for (let i = 1; i < xy.length; i++) {
                const [x0, y0] = xy[i - 1], [x1, y1] = xy[i];
                const xm = (x0 + x1) / 2;
                cr.curveTo(xm, y0, xm, y1, x1, y1);
            }
        };
        path();
        cr.lineTo(xy.at(-1)[0], top + ph);
        cr.lineTo(xy[0][0], top + ph);
        cr.closePath();
        const g = new Cairo.LinearGradient(0, top, 0, top + ph);
        g.addColorStopRGBA(0, ...c1, 0.38);
        g.addColorStopRGBA(0.6, ...c1, 0.10);
        g.addColorStopRGBA(1, ...c1, 0);
        cr.setSource(g);
        cr.fill();
        cr.setLineJoin(Cairo.LineJoin.ROUND);
        cr.setLineCap(Cairo.LineCap.ROUND);
        for (const [lw, a] of [[7, 0.10], [4, 0.18]]) {
            path();
            cr.setSourceRGBA(...mix(c1, c2, 0.5), a);
            cr.setLineWidth(lw);
            cr.stroke();
        }
        const line = new Cairo.LinearGradient(0, 0, pw, 0);
        line.addColorStopRGB(0, ...c1);
        line.addColorStopRGB(1, ...c2);
        path();
        cr.setSource(line);
        cr.setLineWidth(2.2);
        cr.stroke();
        const [lx, ly] = xy.at(-1);
        for (const [rad, a] of [[9, 0.15], [6, 0.3]]) {
            cr.setSourceRGBA(...c2, a);
            cr.arc(lx, ly, rad, 0, 2 * Math.PI);
            cr.fill();
        }
        cr.setSourceRGB(1, 1, 1);
        cr.arc(lx, ly, 3.2, 0, 2 * Math.PI);
        cr.fill();
        for (const v of [hi - pad, lo + pad])
            text(cr, size(v), pw + 8, Y(v) + 4, {size: 10.5, alpha: 0.55, bold: true});
    }

    const fmt = now - start <= 36 * 3600 ? hhmm : ddmm;
    for (let k = 0; k < 4; k++) {
        const t = start + (now - start) * (k + 0.5) / 4;
        text(cr, fmt(t), X(t), top + ph + 14, {size: 9.5, alpha: 0.4, bold: true, anchor: 'center'});
    }

    const y0 = top + ph + axisH + 6;
    lanes.forEach((name, i) => {
        const y = y0 + i * (laneH + laneGap);
        roundedRect(cr, 0, y, pw, laneH, laneH / 2);
        cr.setSourceRGBA(1, 1, 1, 0.045);
        cr.fill();
        const [a1, a2] = agentStyle(name);
        for (const [a, s0, s1] of sessions) {
            if (a !== name) continue;
            let x0 = Math.max(0, X(s0));
            const x1 = Math.min(pw, X(s1));
            if (x1 - x0 < laneH) x0 = Math.max(0, x1 - laneH);
            const g = new Cairo.LinearGradient(x0, 0, x1, 0);
            g.addColorStopRGB(0, ...a1);
            g.addColorStopRGB(1, ...a2);
            roundedRect(cr, x0, y, x1 - x0, laneH, laneH / 2);
            cr.setSource(g);
            cr.fill();
        }
        text(cr, name.split(' ')[0], pw + 8, y + laneH + 1, {size: 9.5, color: a2, alpha: 0.95, bold: true});
    });
}

function drawBar(cr, w, h, fraction, [c1, c2]) {
    roundedRect(cr, 0, 0, w, h, h / 2);
    cr.setSourceRGBA(1, 1, 1, 0.06);
    cr.fill();
    const bw = Math.max(h, w * Math.max(0, Math.min(1, fraction)));
    const g = new Cairo.LinearGradient(0, 0, bw, 0);
    g.addColorStopRGB(0, ...c1);
    g.addColorStopRGB(1, ...c2);
    roundedRect(cr, 0, 0, bw, h, h / 2);
    cr.setSource(g);
    cr.fill();
}

// ─────────────────────────────────────────────────────────── Widgets ──

const lbl = (t, style = '', props = {}) => new St.Label({text: t, style_class: style, y_align: Clutter.ActorAlign.CENTER, ...props});
const hbox = (style = '', props = {}) => new St.BoxLayout({style_class: style, ...props});
const vbox = (style = '', props = {}) => new St.BoxLayout({style_class: style, vertical: true, ...props});

function pill(value, {invert = false, override = null, live = false} = {}) {
    const p = lbl(override ?? deltaOrDash(value), 'dw-pill');
    if (live) p.add_style_class_name('live');
    else if (value !== null && value !== undefined && Math.abs(value) >= NOISE)
        p.add_style_class_name((invert ? value < 0 : value > 0) ? 'up' : 'down');
    else if (override === null) p.add_style_class_name('none');
    return p;
}

function eyebrow(t, extra = null) {
    const row = hbox();
    row.add_child(lbl(t.toUpperCase(), 'dw-eyebrow', {x_expand: true}));
    if (extra) row.add_child(extra);
    return row;
}

function avatar(name) {
    const [a1, a2, initial] = agentStyle(name);
    const css = c => `rgb(${c.map(v => Math.round(v * 255)).join(',')})`;
    const bin = new St.Bin({
        style_class: 'dw-avatar',
        style: `background-gradient-direction: vertical; background-gradient-start: ${css(a1)}; background-gradient-end: ${css(a2)};`,
        child: lbl(initial, 'dw-avatar-label', {x_align: Clutter.ActorAlign.CENTER}),
        y_align: Clutter.ActorAlign.CENTER,
    });
    return bin;
}

// ─────────────────────────────────────────────────────────── Indicateur ──

const Indicator = GObject.registerClass(
class DiskWatchIndicator extends PanelMenu.Button {
    _init(ext) {
        super._init(0.5, 'DiskWatch', false);
        this._ext = ext;
        this._hours = 24;
        this._busy = null;
        this.menu.actor.add_style_class_name('dw-popup');

        const box = hbox('dw-panel-button');
        this._gauge = drawingArea(16, 16, (cr, w, h) =>
            drawRing(cr, w, h, this._ratio ?? 0, this._sev ?? 'normal', {thin: true, label: false}));
        this._gauge.y_align = Clutter.ActorAlign.CENTER;
        this._label = lbl('…', 'dw-panel-label');
        this._badge = lbl('', 'dw-panel-badge');
        this._badge.hide();
        box.add_child(this._gauge);
        box.add_child(this._label);
        box.add_child(this._badge);
        this.add_child(box);

        this._root = vbox('dw-root');
        this.menu.box.add_child(this._root);
        this.menu.connect('open-state-changed', (_m, open) => {
            if (open) this._rebuild();
            else this._preview = null;
        });

        this._updatePanel();
        this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 30, () => {
            this._updatePanel();
            if (this.menu.isOpen) this._rebuild();
            return GLib.SOURCE_CONTINUE;
        });
    }

    _updatePanel() {
        const d = diskNow();
        if (!d) return;
        const sev = severity(d.free, thresholds());
        this._ratio = d.total ? (d.total - d.free) / d.total : 0;
        this._sev = sev;
        this._label.text = size(d.free);
        for (const s of ['warning', 'critical'])
            this._label[s === sev ? 'add_style_class_name' : 'remove_style_class_name'](s);
        this._gauge.queue_repaint();
        const live = Object.keys(readJson(GLib.build_filenamev([DATA, 'agents-live.json']), {})).length;
        if (live) {
            this._badge.text = `${live}`;
            this._badge.show();
        } else {
            this._badge.hide();
        }
    }

    _rebuild() {
        this._root.destroy_all_children();
        let d;
        try {
            d = loadAll();
        } catch (e) {
            logError(e, 'DiskWatch');
            this._root.add_child(lbl('Données DiskWatch illisibles', 'dw-sub'));
            return;
        }
        this._data = d;
        this._root.add_child(this._hero(d));
        this._root.add_child(this._chartCard(d));
        this._root.add_child(this._agentsCard(d));
        const f = this._foldersCard(d);
        if (f) this._root.add_child(f);
        if (this._preview) {
            const card = vbox('dw-card');
            card.add_child(lbl(`ESTIMATION · ${this._preview.total}`, 'dw-eyebrow'));
            for (const line of this._preview.categories)
                card.add_child(lbl(line, 'dw-sub'));
            if (this._preview.errors)
                card.add_child(lbl('Estimation partielle · voir le tableau de bord', 'dw-dim'));
            this._root.add_child(card);
        }
        this._root.add_child(this._actions(d));
    }

    _hero(d) {
        const c = vbox(`dw-card dw-hero ${d.sev}`);
        const row = hbox('', {style: 'spacing: 16px;'});
        row.add_child(drawingArea(84, 84, (cr, w, h) => drawRing(cr, w, h, d.usedRatio, d.sev)));
        const col = vbox('', {y_align: Clutter.ActorAlign.CENTER});
        col.add_child(lbl('ESPACE LIBRE', 'dw-eyebrow'));
        const big = hbox('', {style: 'spacing: 6px;'});
        big.add_child(lbl(size(d.t.free).replace(' Go', ''), 'dw-big'));
        big.add_child(lbl('Go', 'dw-big-unit', {y_align: Clutter.ActorAlign.END}));
        col.add_child(big);
        col.add_child(lbl(`sur ${size(d.t.total)} · ${Math.round(d.usedRatio * 100)} % occupé`, 'dw-sub'));
        row.add_child(col);
        c.add_child(row);
        const ttf = timeToFull(d.t);
        if (ttf)
            c.add_child(lbl(`⏱  Saturation dans ${duration(ttf)} à ce rythme`, `dw-warn-line${ttf < 7 * 86400 ? ' crit' : ''}`));
        else if (d.sev !== 'normal')
            c.add_child(lbl(d.sev === 'critical' ? 'Espace critique' : 'Espace à surveiller',
                `dw-warn-line${d.sev === 'critical' ? ' crit' : ''}`));
        return c;
    }

    _chartCard(d) {
        const c = vbox('dw-card');
        const top = hbox();
        const seg = hbox('dw-seg');
        const buttons = [];
        for (const [hours, t] of [[24, '24 h'], [168, '7 j'], [720, '30 j']]) {
            const b = new St.Button({label: t, style_class: 'dw-seg-btn', toggle_mode: true,
                checked: hours === this._hours, can_focus: true});
            b.connect('clicked', () => {
                this._hours = hours;
                buttons.forEach(([h, bb]) => (bb.checked = h === hours));
                this._chartArea.height = this._chartHeight(d);
                this._chartArea.queue_repaint();
            });
            buttons.push([hours, b]);
            seg.add_child(b);
        }
        top.add_child(seg);
        top.add_child(new St.Widget({x_expand: true}));
        if (d.t.rate !== null) {
            const p = lbl(rate(d.t.rate), 'dw-pill');
            if (Math.abs(d.t.rate) > 1e8) p.add_style_class_name(d.t.rate < 0 ? 'down' : 'up');
            top.add_child(p);
        }
        c.add_child(top);
        this._chartArea = drawingArea(358, this._chartHeight(d), (cr, w, h) => drawChart(cr, w, h, d, this._hours));
        c.add_child(this._chartArea);

        const tiles = hbox('', {style: 'spacing: 8px;'});
        for (const [k, t] of [['d1h', '1 H'], ['d24h', '24 H'], ['d7d', '7 J']]) {
            const v = d.t[k];
            const tile = vbox('dw-tile', {x_expand: true});
            tile.add_child(lbl(t, 'dw-eyebrow'));
            const val = lbl(deltaOrDash(v), 'dw-tile-value');
            if (v !== null && Math.abs(v) >= NOISE) val.add_style_class_name(v > 0 ? 'dw-up' : 'dw-down');
            tile.add_child(val);
            tiles.add_child(tile);
        }
        c.add_child(tiles);
        return c;
    }

    _chartHeight(d) {
        const n = laneNames(d, Date.now() / 1000 - this._hours * 3600).length;
        return 118 + (n ? n * 13 + 8 : 0);
    }

    _agentsCard(d) {
        const c = vbox('dw-card', {style: 'spacing: 6px;'});
        c.add_child(eyebrow('Agents IA', pill(null, {override: `${d.live.length} actif${d.live.length > 1 ? 's' : ''}`,
            live: d.live.length > 0})));
        if (!d.live.length)
            c.add_child(lbl('Aucune session en cours — repérées toutes les 30 s.', 'dw-dim'));
        const groups = new Map();
        for (const s of d.live) {
            const key = `${s.agent}|${s.cwd}`;
            const g = groups.get(key) ?? {agent: s.agent, cwd: s.cwd, start: s.start, n: 0, used: null};
            g.n++;
            g.start = Math.min(g.start, s.start);
            // Espace du volume entier : on garde la plus forte baisse, sans additionner.
            if (s.freeStart != null && s.freeNow != null) {
                const u = s.freeNow - s.freeStart;
                g.used = g.used === null ? u : Math.min(g.used, u);
            }
            groups.set(key, g);
        }
        const now = Date.now() / 1000;
        for (const g of [...groups.values()].sort((a, b) => b.n - a.n || a.start - b.start).slice(0, 4)) {
            const row = hbox('dw-agent-row');
            row.add_child(avatar(g.agent));
            const col = vbox('', {x_expand: true, y_align: Clutter.ActorAlign.CENTER});
            const name = hbox('', {style: 'spacing: 6px;'});
            name.add_child(lbl(g.agent, 'dw-agent-name'));
            if (g.n > 1) name.add_child(lbl(`×${g.n}`, 'dw-pill'));
            col.add_child(name);
            col.add_child(lbl(abbreviate(g.cwd) || '?', 'dw-dim'));
            row.add_child(col);
            const right = vbox('', {y_align: Clutter.ActorAlign.CENTER, style: 'spacing: 3px;'});
            right.add_child(lbl(duration(now - g.start), 'dw-num', {x_align: Clutter.ActorAlign.END}));
            const significant = g.used !== null && Math.abs(g.used) >= NOISE;
            const p = pill(g.used, {override: significant ? null : 'disque —'});
            p.x_align = Clutter.ActorAlign.END;
            right.add_child(p);
            row.add_child(right);
            c.add_child(row);
        }
        const recent = d.live.length >= 3 ? [] : d.finished.slice(-2).reverse();
        if (recent.length) {
            c.add_child(lbl('TERMINÉES', 'dw-eyebrow', {style: 'padding-top: 4px;'}));
            for (const s of recent) {
                const row = hbox('', {style: 'spacing: 8px;'});
                row.add_child(lbl(`${s.agent} · ${abbreviate(s.cwd)}`, 'dw-sub', {x_expand: true}));
                row.add_child(lbl(age(s.end), 'dw-dim'));
                const proj = s.projectStart != null && s.projectEnd != null ? s.projectEnd - s.projectStart : null;
                row.add_child(pill(proj, {invert: true}));
                c.add_child(row);
            }
        }
        return c;
    }

    _foldersCard(d) {
        if (!d.rows.length) return null;
        const c = vbox('dw-card', {style: 'spacing: 8px;'});
        const refresh = new St.Button({style_class: 'dw-icon-btn', can_focus: true,
            child: new St.Icon({icon_name: 'view-refresh-symbolic'}), reactive: this._busy === null});
        refresh.connect('clicked', () => this._run('scan', ['scan']));
        c.add_child(eyebrow(`Dossiers · mesurés ${age(d.folders.current.t)}`, refresh));
        const biggest = Math.max(...d.rows.map(r => r.size)) || 1;
        const top = d.rows[0].delta !== null && d.rows[0].delta >= NOISE ? d.rows[0].path : null;
        for (const r of d.rows.slice(0, 4)) {
            const box = vbox('dw-folder-row');
            const row = hbox('', {style: 'spacing: 10px;'});
            row.add_child(lbl(abbreviate(expand(r.path)), 'dw-strong', {x_expand: true}));
            row.add_child(lbl(size(r.size), 'dw-num'));
            const p = pill(r.delta, {invert: true});
            p.style = 'min-width: 58px; text-align: center;';
            row.add_child(p);
            box.add_child(row);
            const colors = r.path === top ? [ORANGE, AMBER] : [BLUE, VIOLET];
            box.add_child(drawingArea(358, 5, (cr, w, h) => drawBar(cr, w, h, r.size / biggest, colors)));
            c.add_child(box);
        }
        return c;
    }

    _actions(d) {
        const row = hbox('dw-actions');
        const lc = d.lastCleanup;
        const status = this._busy === 'clean' ? 'Nettoyage en cours…'
            : this._busy === 'preview' ? 'Estimation…'
            : this._busy === 'scan' ? 'Mesure en cours…'
                : lc ? `Nettoyé ${age(lc.t)} · ${lc.freed ? `${nbytes(lc.freed)} libérés` : 'rien à nettoyer'}`
                    : 'Jamais nettoyé';
        const col = vbox('', {x_expand: true, y_align: Clutter.ActorAlign.CENTER});
        col.add_child(lbl('NETTOYAGE', 'dw-eyebrow'));
        col.add_child(lbl(status, 'dw-dim'));
        row.add_child(col);

        const dash = new St.Button({style_class: 'dw-icon-btn', can_focus: true,
            child: new St.Icon({icon_name: 'utilities-system-monitor-symbolic'})});
        dash.connect('clicked', () => {
            this.menu.close();
            this._spawn(['panel']);
        });
        row.add_child(dash);
        const settings = new St.Button({style_class: 'dw-icon-btn', can_focus: true,
            child: new St.Icon({icon_name: 'emblem-system-symbolic'})});
        settings.connect('clicked', () => {
            this.menu.close();
            Gio.AppInfo.launch_default_for_uri(`file://${CONFIG}`, null);
        });
        row.add_child(settings);
        const preview = new St.Button({label: this._preview ? 'Fermer' : 'Aperçu',
            style_class: 'dw-btn-primary', can_focus: true, reactive: this._busy === null,
            y_align: Clutter.ActorAlign.CENTER});
        preview.connect('clicked', () => {
            if (this._preview) {
                this._preview = null;
                this._rebuild();
            } else {
                this._run('preview', ['clean', '--dry-run', '--json']);
            }
        });
        row.add_child(preview);
        const clean = new St.Button({label: 'Nettoyer', style_class: 'dw-btn-primary', can_focus: true,
            reactive: this._busy === null, y_align: Clutter.ActorAlign.CENTER});
        clean.connect('clicked', () => this._run('clean', ['clean', '--json']));
        row.add_child(clean);
        return row;
    }

    _spawn(args) {
        try {
            Gio.Subprocess.new([CLI, ...args], Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE);
        } catch (e) {
            logError(e, 'DiskWatch');
        }
    }

    _run(kind, args) {
        if (this._busy) return;
        this._busy = kind;
        this._rebuild();
        let proc;
        try {
            proc = Gio.Subprocess.new([CLI, ...args], Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE);
        } catch (e) {
            logError(e, 'DiskWatch');
            this._busy = null;
            return;
        }
        proc.communicate_utf8_async(null, null, (p, res) => {
            let out = '';
            try {
                [, out] = p.communicate_utf8_finish(res);
            } catch {}
            this._busy = null;
            if (kind === 'clean' || kind === 'preview') {
                this._preview = null;
                try {
                    const report = JSON.parse(out);
                    if (kind === 'preview')
                        this._preview = report;
                    else
                        Main.notify('DiskWatch', `${report.total} libérés · ${report.errors} erreur(s)`);
                } catch {
                    Main.notify('DiskWatch', out?.trim() || 'Opération impossible');
                }
            }
            if (this.menu.isOpen) this._rebuild();
        });
    }

    destroy() {
        if (this._timer) GLib.source_remove(this._timer);
        this._timer = null;
        super.destroy();
    }
});

export default class DiskWatchExtension extends Extension {
    enable() {
        this._indicator = new Indicator(this);
        Main.panel.addToStatusArea(this.uuid, this._indicator, 0, 'right');

        // Capture de contrôle, seulement quand la variable est posée (tests).
        const shot = GLib.getenv('DISKWATCH_EXTENSION_SHOT');
        if (shot) {
            GLib.timeout_add(GLib.PRIORITY_DEFAULT, 2500, () => {
                this._indicator.menu.open();
                GLib.timeout_add(GLib.PRIORITY_DEFAULT, 1500, () => {
                    const stream = Gio.File.new_for_path(shot).replace(null, false, Gio.FileCreateFlags.NONE, null);
                    new Shell.Screenshot().screenshot(false, stream, (o, res) => {
                        try {
                            o.screenshot_finish(res);
                        } finally {
                            stream.close(null);
                        }
                    });
                    return GLib.SOURCE_REMOVE;
                });
                return GLib.SOURCE_REMOVE;
            });
        }
    }

    disable() {
        this._indicator?.destroy();
        this._indicator = null;
    }
}
