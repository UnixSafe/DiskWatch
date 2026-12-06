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

if [ "${1:-}" = "--uninstall" ]; then
  systemctl --user disable --now diskwatch-tray.service diskwatch.service 2>/dev/null || true
  rm -f "$UNIT_DIR/diskwatch.service" "$UNIT_DIR/diskwatch-tray.service" "$BIN/diskwatch"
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
install -m 644 "$SRC/diskwatch_panel.py" "$LIB/diskwatch_panel.py"
ln -sf "$LIB/diskwatch.py" "$BIN/diskwatch"

echo "▸ Service systemd utilisateur…"
sed "s|@LIB@|$LIB|g" "$SRC/diskwatch.service" > "$UNIT_DIR/diskwatch.service"
systemctl --user daemon-reload
systemctl --user enable diskwatch.service >/dev/null
systemctl --user restart diskwatch.service

# Icône de la barre du haut : il faut un bureau qui affiche les StatusNotifierItem
# (KDE, ou GNOME avec l'extension AppIndicator) et la bibliothèque Dbusmenu.
if python3 -c "import gi, cairo; gi.require_version('Dbusmenu','0.4'); gi.require_version('Gtk','4.0'); gi.require_version('Adw','1')" 2>/dev/null; then
  echo "▸ Icône de la barre du haut…"
  sed "s|@LIB@|$LIB|g" "$SRC/diskwatch-tray.service" > "$UNIT_DIR/diskwatch-tray.service"
  systemctl --user daemon-reload
  systemctl --user enable diskwatch-tray.service >/dev/null
  systemctl --user restart diskwatch-tray.service
  if [ "${XDG_CURRENT_DESKTOP:-}" != "${XDG_CURRENT_DESKTOP/GNOME/}" ] \
     && ! gnome-extensions list --enabled 2>/dev/null | grep -qi appindicator; then
    echo "⚠ GNOME n'affiche l'icône qu'avec l'extension AppIndicator (paquet gnome-shell-extension-appindicator)."
  fi
else
  echo "⚠ Icône et tableau de bord non installés : il manque des paquets."
  echo "  sudo apt install gir1.2-dbusmenu-glib-0.4 gir1.2-gtk-4.0 gir1.2-adw-1 python3-cairo"
fi

sleep 1
systemctl --user --no-pager --lines=5 status diskwatch.service | head -12
echo
echo "DiskWatch est installé. Essayez : diskwatch status · diskwatch agents · diskwatch clean --dry-run"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "⚠ $BIN n'est pas dans le PATH." ;; esac
