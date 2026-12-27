#!/usr/bin/env python3
"""Icône de DiskWatch dans la barre du haut (GNOME, KDE, et tout bureau qui
affiche les StatusNotifierItem — sous GNOME, via l'extension AppIndicator).

Parle directement le protocole StatusNotifierItem sur D-Bus, avec Dbusmenu pour
le menu : aucune bibliothèque AppIndicator n'est nécessaire. Lit les données du
service `diskwatch` ; n'a aucun état propre.

Clic : menu. Double-clic ou clic molette : tableau de bord graphique (GTK 4),
aussi accessible par la première entrée du menu.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

import gi

gi.require_version("Dbusmenu", "0.4")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Dbusmenu, Gio, GLib  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import diskwatch as dw  # noqa: E402

REFRESH_S = 30
DISKWATCH = [sys.executable, os.path.join(os.path.dirname(os.path.realpath(__file__)), "diskwatch.py")]

SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="XAyatanaLabel" type="s" access="read"/>
    <property name="XAyatanaLabelGuide" type="s" access="read"/>
    <method name="Activate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="SecondaryActivate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="ContextMenu"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="Scroll"><arg name="delta" type="i" direction="in"/><arg name="orientation" type="s" direction="in"/></method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewAttentionIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus"><arg name="status" type="s"/></signal>
    <signal name="XAyatanaNewLabel"><arg name="label" type="s"/><arg name="guide" type="s"/></signal>
  </interface>
</node>
"""

ITEM_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"


def severity(free: int, cfg: dict) -> str:
    th = dw.sorted_thresholds(cfg)
    if not th:
        return "normal"
    severe = th[1] if len(th) >= 2 else th[0]
    g = dw.go(free)
    return "critical" if g < severe else "warning" if g < th[0] else "normal"


class Tray:
    def __init__(self, app) -> None:
        self.app = app
        self.panel = None
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self.props = {
            "Category": GLib.Variant("s", "SystemServices"),
            "Id": GLib.Variant("s", "diskwatch"),
            "Title": GLib.Variant("s", "DiskWatch"),
            "Status": GLib.Variant("s", "Active"),
            "WindowId": GLib.Variant("i", 0),
            "IconName": GLib.Variant("s", "drive-harddisk-symbolic"),
            "IconPixmap": GLib.Variant("a(iiay)", []),
            "AttentionIconName": GLib.Variant("s", "dialog-warning-symbolic"),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", ("drive-harddisk-symbolic", [], "DiskWatch", "")),
            "ItemIsMenu": GLib.Variant("b", True),
            "Menu": GLib.Variant("o", MENU_PATH),
            "XAyatanaLabel": GLib.Variant("s", ""),
            "XAyatanaLabelGuide": GLib.Variant("s", "000 Go"),
        }
        node = Gio.DBusNodeInfo.new_for_xml(SNI_XML)
        self.bus.register_object(ITEM_PATH, node.interfaces[0], self._call, self._get, None)
        self.menu = Dbusmenu.Server.new(MENU_PATH)
        self.busy: str | None = None
        self.refresh()
        Gio.bus_own_name_on_connection(self.bus, self.name, Gio.BusNameOwnerFlags.NONE, None, None)
        # Le gestionnaire de la barre peut redémarrer (extension rechargée,
        # session GNOME relancée) : on se réenregistre à chaque apparition.
        Gio.bus_watch_name_on_connection(self.bus, "org.kde.StatusNotifierWatcher",
                                         Gio.BusNameWatcherFlags.NONE, self._register, None)
        GLib.timeout_add_seconds(REFRESH_S, self._tick)

    # D-Bus
    def _register(self, *_a) -> None:
        self.bus.call("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher",
                      "org.kde.StatusNotifierWatcher", "RegisterStatusNotifierItem",
                      GLib.Variant("(s)", (self.name,)), None, Gio.DBusCallFlags.NONE, -1, None, None)

    def _get(self, _conn, _sender, _path, _iface, prop):
        return self.props.get(prop)

    def _call(self, _conn, _sender, _path, _iface, method, _params, invocation):
        if method in ("Activate", "SecondaryActivate"):
            GLib.idle_add(self.toggle_panel)
        invocation.return_value(None)

    def _emit(self, signal: str, params=None) -> None:
        self.bus.emit_signal(None, ITEM_PATH, "org.kde.StatusNotifierItem", signal, params)

    def _set(self, key: str, value: GLib.Variant, signal: str | None, params=None) -> None:
        if self.props[key].equal(value):
            return
        self.props[key] = value
        if signal:
            self._emit(signal, params)

    def _tick(self) -> bool:
        try:
            self.refresh()
        except Exception as e:  # une donnée corrompue ne doit pas faire disparaître l'icône
            print(f"rafraîchissement : {e}", file=sys.stderr, flush=True)
        return True

    # Données
    def refresh(self) -> None:
        cfg = dw.load_config()
        store = dw.Store()
        hist = store.load_lines(store.history)[-3000:]
        s = dw.disk_sample()
        if s:
            hist.append(s)
        t = dw.trend(hist)
        live = store.load_json(store.live, {})
        sev = severity(t["free"], cfg)
        used_ratio = (t["total"] - t["free"]) / t["total"] if t["total"] else 0

        icon = {"normal": "drive-harddisk-symbolic", "warning": "dialog-warning-symbolic",
                "critical": "dialog-error-symbolic"}[sev]
        label = f"{dw.size(t['free'])}"
        self._set("IconName", GLib.Variant("s", icon), "NewIcon")
        self._set("Status", GLib.Variant("s", "NeedsAttention" if sev == "critical" else "Active"),
                  "NewStatus", GLib.Variant("(s)", ("NeedsAttention" if sev == "critical" else "Active",)))
        self._set("XAyatanaLabel", GLib.Variant("s", label), "XAyatanaNewLabel",
                  GLib.Variant("(ss)", (label, "000 Go")))
        tip = f"{dw.size(t['free'])} libres · {len(live)} agent{'s' if len(live) > 1 else ''} IA actif{'s' if len(live) > 1 else ''}"
        self._set("ToolTip", GLib.Variant("(sa(iiay)ss)", (icon, [], "DiskWatch", tip)), "NewToolTip")
        self.build_menu(cfg, store, t, used_ratio, live)

    def build_menu(self, cfg, store, t, used_ratio, live) -> None:
        root = Dbusmenu.Menuitem.new()

        def first_item():
            it = Dbusmenu.Menuitem.new()
            it.property_set(Dbusmenu.MENUITEM_PROP_LABEL, "Ouvrir le tableau de bord")
            it.property_set(Dbusmenu.MENUITEM_PROP_ICON_NAME, "utilities-system-monitor-symbolic")
            it.connect("item-activated", lambda *_a: GLib.idle_add(self.show_panel))
            root.child_append(it)

        def info(text: str, parent=root):
            it = Dbusmenu.Menuitem.new()
            it.property_set(Dbusmenu.MENUITEM_PROP_LABEL, text.replace("_", "__"))
            it.property_set_bool(Dbusmenu.MENUITEM_PROP_ENABLED, False)
            parent.child_append(it)
            return it

        def action(text: str, cb, enabled: bool = True, parent=root):
            it = Dbusmenu.Menuitem.new()
            it.property_set(Dbusmenu.MENUITEM_PROP_LABEL, text.replace("_", "__"))
            it.property_set_bool(Dbusmenu.MENUITEM_PROP_ENABLED, enabled)
            it.connect("item-activated", lambda *_a: cb())
            parent.child_append(it)
            return it

        def sep():
            it = Dbusmenu.Menuitem.new()
            it.property_set(Dbusmenu.MENUITEM_PROP_TYPE, Dbusmenu.CLIENT_TYPES_SEPARATOR)
            root.child_append(it)

        def submenu(text: str):
            it = Dbusmenu.Menuitem.new()
            it.property_set(Dbusmenu.MENUITEM_PROP_LABEL, text.replace("_", "__"))
            it.property_set(Dbusmenu.MENUITEM_PROP_CHILD_DISPLAY, Dbusmenu.MENUITEM_CHILD_DISPLAY_SUBMENU)
            root.child_append(it)
            return it

        first_item()
        sep()
        info(f"{dw.size(t['free'])} libres sur {dw.size(t['total'])} — {dw.percent(used_ratio)} occupé")
        parts = []
        if t["d1h"] is not None:
            parts.append(f"1 h {dw.delta_or_dash(t['d1h'])}")
        if t["d24h"] is not None:
            parts.append(f"24 h {dw.delta_or_dash(t['d24h'])}")
        if t["rate"] is not None:
            parts.append(f"tendance {dw.rate(t['rate'])}")
        if parts:
            info(" · ".join(parts))
        ttf = dw.time_to_full(t)
        if ttf:
            info(f"⚠ Saturation dans {dw.duration(ttf)} à ce rythme")

        sep()
        agents = submenu(f"Agents IA actifs : {len(live)}")
        for s in sorted(live.values(), key=lambda x: x["start"]):
            used = None
            if s.get("freeStart") is not None and s.get("freeNow") is not None:
                used = s["freeStart"] - s["freeNow"]
            disk = f" · disque {dw.delta_or_dash(-used)}" if used is not None else ""
            info(f"{s['agent']} — {dw.abbreviate(s['cwd']) or '?'} · {dw.duration(time.time() - s['start'])}{disk}",
                 parent=agents)
        if not live:
            info("(aucun)", parent=agents)
        done = store.load_lines(store.agents)[-8:]
        if done:
            info("— Dernières sessions terminées —", parent=agents)
            for s in reversed(done):
                proj = ""
                if s.get("projectStart") is not None and s.get("projectEnd") is not None:
                    proj = f" · projet {dw.delta_or_dash(s['projectEnd'] - s['projectStart'])}"
                info(f"{s['agent']} — {dw.abbreviate(s['cwd'])} · {dw.age(s['end'])}{proj}", parent=agents)

        folders = store.load_json(store.folders, {})
        rows = dw.folder_rows(folders)
        if rows:
            fm = submenu(f"Dossiers surveillés (mesurés {dw.age(folders['current']['t'])})")
            for r in rows[:15]:
                info(f"{dw.size(r['size'])}   {dw.delta_or_dash(r['delta'])}   {dw.abbreviate(dw.expand(r['path']))}",
                     parent=fm)

        cl = store.load_lines(store.cleanups)
        last = max(cl, key=lambda c: c["t"]) if cl else None
        if last:
            freed = f"{dw.nbytes(last['freed'])} libérés" if last["freed"] else "rien à nettoyer"
            info(f"Dernier nettoyage {dw.age(last['t'])} — {freed}")
        else:
            info("Nettoyage : jamais lancé")

        sep()
        action("Voir le rapport complet", self.open_report)
        action("Mesurer les dossiers maintenant", lambda: self.run_bg("scan", ["scan"]),
               enabled=self.busy is None)
        action("Aperçu du nettoyage…", self.open_preview, enabled=self.busy is None)
        action("Nettoyer maintenant", lambda: self.run_bg("clean", ["clean"]), enabled=self.busy is None)
        if self.busy:
            info(f"{'Mesure' if self.busy == 'scan' else 'Nettoyage'} en cours…")
        sep()
        action("Réglages (config.json)", lambda: self.xdg_open(str(dw.CONFIG_DIR / "config.json")))
        action("Dossier des données", lambda: self.xdg_open(str(dw.DATA_DIR)))
        action("Masquer l'icône", self.quit)
        self.menu.set_root(root)

    # Tableau de bord
    def _ensure_panel(self):
        if self.panel is None:
            import diskwatch_panel
            self.panel = diskwatch_panel.Panel(self.app, DISKWATCH)
            self.panel.set_hide_on_close(True)
        return self.panel

    def show_panel(self) -> bool:
        p = self._ensure_panel()
        p.refresh()
        p.present()
        return False

    def toggle_panel(self) -> bool:
        if self.panel is not None and self.panel.get_visible():
            self.panel.close()
        else:
            self.show_panel()
        return False

    # Actions
    @staticmethod
    def xdg_open(target: str) -> None:
        subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _show_text(self, name: str, text: str) -> None:
        d = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
        p = os.path.join(d, name)
        with open(p, "w") as f:
            f.write(text)
        self.xdg_open(p)

    def open_report(self) -> None:
        out = subprocess.run(DISKWATCH + ["status"], capture_output=True, text=True).stdout
        out += "\n\n" + subprocess.run(DISKWATCH + ["agents"], capture_output=True, text=True).stdout
        self._show_text("diskwatch-rapport.txt", out)

    def open_preview(self) -> None:
        def done(text: str):
            self._show_text("diskwatch-apercu-nettoyage.txt", text)
        self.run_bg("clean", ["clean", "--dry-run"], on_done=done, quiet=True)

    def run_bg(self, kind: str, args: list[str], on_done=None, quiet: bool = False) -> None:
        if self.busy:
            return
        self.busy = kind
        self._tick()
        proc = Gio.Subprocess.new(DISKWATCH + args, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)

        def finished(p, res):
            try:
                _ok, out, _err = p.communicate_utf8_finish(res)
            except GLib.Error:
                out = ""
            self.busy = None
            if on_done:
                on_done(out or "")
            elif not quiet and kind == "clean":
                total = next((ln for ln in (out or "").splitlines() if ln.strip().startswith("Total")), "")
                freed = total.replace("Total", "").strip() or "?"
                subprocess.run(["notify-send", "--app-name=DiskWatch", "--icon=drive-harddisk",
                                "Nettoyage terminé", f"{freed} libérés."])
            self._tick()

        proc.communicate_utf8_async(None, None, finished)

    def quit(self) -> None:
        subprocess.Popen(["systemctl", "--user", "stop", "diskwatch-tray.service"])
        GLib.timeout_add_seconds(2, lambda: self.app.quit())


def main() -> int:
    app = Adw.Application(application_id="io.github.unixsafe.DiskWatch",
                          flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
    state = {}
    panel_only = "--panel" in sys.argv

    def startup(a):
        if panel_only:
            # Tableau de bord seul (extension GNOME, ou icône absente) : pas
            # d'icône de barre, et l'application s'arrête quand on le ferme.
            import diskwatch_panel
            state["panel"] = diskwatch_panel.Panel(a, DISKWATCH)
            return
        a.hold()  # pas de fenêtre au démarrage : l'icône suffit
        state["tray"] = Tray(a)

    def activate(_a):
        if panel_only and "panel" in state:
            state["panel"].refresh()
            state["panel"].present()
            return
        # Le premier « activate » est celui du démarrage : la session s'ouvre
        # sans fenêtre. Les suivants viennent d'un second lancement
        # (« diskwatch panel ») : on montre le panneau.
        if state.get("booted"):
            state["tray"].show_panel()
        state["booted"] = True

    app.connect("startup", startup)
    app.connect("activate", activate)
    return app.run([])


if __name__ == "__main__":
    sys.exit(main())
