#!/bin/bash
# Installe DiskWatch pour Linux : commande « diskwatch » dans ~/.local/bin et
# service systemd utilisateur lancé à l'ouverture de session.
#   ./install.sh             installe ou met à jour, puis (re)démarre le service
#   ./install.sh --uninstall arrête et retire le service et la commande (les données restent)
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
BIN="$HOME/.local/bin"
LIB="$HOME/.local/lib/diskwatch"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"

if [ "${1:-}" = "--uninstall" ]; then
  gnome-extensions disable diskwatch@unixsafe.github.io 2>/dev/null || true
  rm -rf "${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/diskwatch@unixsafe.github.io"
  systemctl --user disable --now diskwatch-tray.service diskwatch.service 2>/dev/null || true
  rm -f "$UNIT_DIR/diskwatch.service" "$UNIT_DIR/diskwatch-tray.service" "$BIN/diskwatch" \
        "$APPS/io.github.unixsafe.DiskWatch.desktop" "$ICONS/io.github.unixsafe.DiskWatch.png"
  rm -rf "$LIB"
  systemctl --user daemon-reload
  echo "DiskWatch désinstallé. Données conservées dans ~/.local/share/diskwatch et ~/.config/diskwatch."
  exit 0
fi

command -v python3 >/dev/null || { echo "python3 est requis" >&2; exit 1; }
command -v notify-send >/dev/null || echo "⚠ notify-send absent (paquet libnotify-bin) : pas de notifications de bureau."

echo "▸ Installation de la commande…"
mkdir -p "$BIN" "$LIB" "$UNIT_DIR"
install -m 755 "$SRC/diskwatch.py" "$LIB/diskwatch.py"
install -m 755 "$SRC/diskwatch-tray.py" "$LIB/diskwatch-tray.py"
ln -sf "$LIB/diskwatch.py" "$BIN/diskwatch"

echo "▸ Service systemd utilisateur…"
sed "s|@LIB@|$LIB|g" "$SRC/diskwatch.service" > "$UNIT_DIR/diskwatch.service"
systemctl --user daemon-reload
systemctl --user enable diskwatch.service >/dev/null
systemctl --user restart diskwatch.service

# Barre du haut.
#  - GNOME : extension DiskWatch, un menu déroulant graphique dessiné par GNOME
#    lui-même (jauge, courbe, agents, dossiers).
#  - Autres bureaux (KDE…) : icône StatusNotifierItem et menu texte.
# Dans les deux cas, « diskwatch panel » ouvre le grand tableau de bord GTK.
EXT_UUID="diskwatch@unixsafe.github.io"
EXT_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/$EXT_UUID"
GUI_OK=0
python3 -c "import gi, cairo; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1')" 2>/dev/null && GUI_OK=1
if [ "$GUI_OK" = 1 ]; then
  install -m 644 "$SRC/diskwatch_panel.py" "$LIB/diskwatch_panel.py"
  echo "▸ Entrée dans le menu des applications…"
  mkdir -p "$APPS" "$ICONS"
  install -m 644 "$SRC/../docs/icon.png" "$ICONS/io.github.unixsafe.DiskWatch.png"
  sed "s|@BIN@|$BIN|g" "$SRC/io.github.unixsafe.DiskWatch.desktop" > "$APPS/io.github.unixsafe.DiskWatch.desktop"
  update-desktop-database "$APPS" 2>/dev/null || true
  gtk-update-icon-cache -q -t "${ICONS%/256x256/apps}" 2>/dev/null || true
fi

if [ "${XDG_CURRENT_DESKTOP:-}" != "${XDG_CURRENT_DESKTOP/GNOME/}" ] && command -v gnome-extensions >/dev/null; then
  echo "▸ Extension GNOME Shell…"
  mkdir -p "$EXT_DIR"
  cp "$SRC/gnome-extension/$EXT_UUID/"* "$EXT_DIR/"
  # L'icône AppIndicator ferait doublon avec l'extension.
  systemctl --user disable --now diskwatch-tray.service 2>/dev/null || true
  rm -f "$UNIT_DIR/diskwatch-tray.service"
  systemctl --user daemon-reload
  if gnome-extensions enable "$EXT_UUID" 2>/dev/null; then
    echo "  extension activée."
  else
    # GNOME ne découvre une nouvelle extension qu'à l'ouverture de session.
    python3 - "$EXT_UUID" <<'PY'
import ast, subprocess, sys
uuid = sys.argv[1]
cur = ast.literal_eval(subprocess.run(["gsettings", "get", "org.gnome.shell", "enabled-extensions"],
                                      capture_output=True, text=True).stdout.strip().lstrip("@as ") or "[]")
if uuid not in cur:
    subprocess.run(["gsettings", "set", "org.gnome.shell", "enabled-extensions", str(cur + [uuid])])
PY
    # D'ici là, l'icône AppIndicator assure l'intérim, sans redémarrer ensuite.
    if python3 -c "import gi; gi.require_version('Dbusmenu','0.4')" 2>/dev/null && [ "$GUI_OK" = 1 ]; then
      sed "s|@LIB@|$LIB|g" "$SRC/diskwatch-tray.service" > "$UNIT_DIR/diskwatch-tray.service"
      systemctl --user daemon-reload
      systemctl --user start diskwatch-tray.service
    fi
    echo "⚠ Déconnectez-vous puis reconnectez-vous : GNOME charge les nouvelles extensions à l'ouverture de session."
  fi
elif python3 -c "import gi; gi.require_version('Dbusmenu','0.4')" 2>/dev/null && [ "$GUI_OK" = 1 ]; then
  echo "▸ Icône de la barre du haut…"
  sed "s|@LIB@|$LIB|g" "$SRC/diskwatch-tray.service" > "$UNIT_DIR/diskwatch-tray.service"
  systemctl --user daemon-reload
  systemctl --user enable diskwatch-tray.service >/dev/null
  systemctl --user restart diskwatch-tray.service
else
  echo "⚠ Icône et tableau de bord non installés : il manque des paquets."
  echo "  sudo apt install gir1.2-dbusmenu-glib-0.4 gir1.2-gtk-4.0 gir1.2-adw-1 python3-cairo"
fi

sleep 1
systemctl --user --no-pager --lines=5 status diskwatch.service | head -12
echo
echo "DiskWatch est installé. Essayez : diskwatch status · diskwatch agents · diskwatch clean --dry-run"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "⚠ $BIN n'est pas dans le PATH." ;; esac
