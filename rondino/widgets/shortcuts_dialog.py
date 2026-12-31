"""Native GNOME Keyboard Shortcuts dialog (Adw.ShortcutsDialog, Ctrl+?)."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gtk

from rondino.i18n import _


def present_shortcuts_dialog(parent: Gtk.Window | None) -> None:
    """Present the native Libadwaita Keyboard Shortcuts dialog."""
    dlg = Adw.ShortcutsDialog()

    sections: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
        (
            _("Playback"),
            (
                (_("Play / Pause"), "space"),
                (_("Next track"), "<Primary>Right"),
                (_("Previous track"), "<Primary>Left"),
                (_("Toggle fullscreen"), "F11"),
            ),
        ),
        (
            _("Navigation and Panels"),
            (
                (_("Search library"), "<Primary>f"),
                (_("Toggle Lyrics"), "<Primary>l"),
                (_("Toggle Up Next queue"), "<Primary>u"),
                (_("Go back / close view"), "Escape"),
                (_("Zoom in covers"), "<Primary>plus"),
                (_("Zoom out covers"), "<Primary>minus"),
                (_("Reset cover size"), "<Primary>0"),
            ),
        ),
        (
            _("Library and Playlists"),
            (
                (_("New playlist"), "<Primary>n"),
                (_("Refresh library"), "F5 <Primary>r"),
            ),
        ),
        (
            _("Application"),
            (
                (_("Preferences"), "<Primary>comma"),
                (_("Keyboard Shortcuts"), "<Primary>question"),
                (_("Close window"), "<Primary>w"),
                (_("Quit Rondino"), "<Primary>q"),
            ),
        ),
    )

    for sec_title, items in sections:
        sec = Adw.ShortcutsSection(title=sec_title)
        for title, accel in items:
            sec.add(Adw.ShortcutsItem(title=title, accelerator=accel))
        dlg.add(sec)

    dlg.present(parent)
