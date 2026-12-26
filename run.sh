#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Register local desktop entry & hicolor icons on Wayland/GNOME when running from source
# so GNOME Shell shows the official Rondino icon in the Dock, Overview, and Alt+Tab.
APP_ID="io.github.teteonauta.Rondino"
LOCAL_APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
LOCAL_ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor"

if [ ! -f "/usr/share/applications/${APP_ID}.desktop" ]; then
    mkdir -p "$LOCAL_APPS" "$LOCAL_ICONS"
    if [ ! -f "$LOCAL_ICONS/128x128/apps/${APP_ID}.png" ] || \
       [ "$SCRIPT_DIR/data/icons/hicolor/128x128/apps/${APP_ID}.png" -nt "$LOCAL_ICONS/128x128/apps/${APP_ID}.png" ]; then
        cp -a "$SCRIPT_DIR/data/icons/hicolor/"* "$LOCAL_ICONS/"
        if command -v gtk4-update-icon-cache >/dev/null 2>&1; then
            gtk4-update-icon-cache -q -f -t "$LOCAL_ICONS" 2>/dev/null || true
        elif command -v gtk-update-icon-cache >/dev/null 2>&1; then
            gtk-update-icon-cache -q -f -t "$LOCAL_ICONS" 2>/dev/null || true
        fi
    fi

    DESKTOP_TARGET="$LOCAL_APPS/${APP_ID}.desktop"
    if [ ! -f "$DESKTOP_TARGET" ] || ! grep -q "Exec=$SCRIPT_DIR/run.sh" "$DESKTOP_TARGET" 2>/dev/null; then
        sed "s|^Exec=rondino|Exec=$SCRIPT_DIR/run.sh|" \
            "$SCRIPT_DIR/data/${APP_ID}.desktop" > "$DESKTOP_TARGET"
        if command -v update-desktop-database >/dev/null 2>&1; then
            update-desktop-database -q "$LOCAL_APPS" 2>/dev/null || true
        fi
    fi
fi

exec python3 -m rondino "$@"
