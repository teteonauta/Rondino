"""Adw.Application subclass for Rondino."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gst", "1.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gst, Gtk

from rondino import APP_ID, APP_NAME, VERSION
from rondino.window import RondinoWindow

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


class RondinoApplication(Adw.Application):
    """Main Libadwaita application entry point."""

    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        GLib.set_application_name(APP_NAME)
        GLib.set_prgname(APP_ID)

        self._window: RondinoWindow | None = None
        self._setup_actions()

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        self._configure_logging()
        # Initialize GStreamer once on the main thread before any worker threads start
        if not Gst.is_initialized():
            Gst.init(None)
        self._register_icons()
        self._load_css()

    @staticmethod
    def _configure_logging() -> None:
        debug = os.environ.get("RONDINO_DEBUG", "").strip().lower() in ("1", "true", "yes")
        level = logging.DEBUG if debug else logging.WARNING
        logging.basicConfig(
            level=level,
            format="[%(levelname)s] %(name)s: %(message)s",
        )

    def do_activate(self) -> None:
        if self._window is None:
            self._window = RondinoWindow(application=self)
        self._window.restore_from_background()

    def quit_app(self) -> None:
        if self._window is not None:
            self._window.prepare_for_quit()
            self._window.shutdown()
        self.quit()

    def do_shutdown(self) -> None:
        if self._window is not None:
            self._window.prepare_for_quit()
            self._window.shutdown()
        Adw.Application.do_shutdown(self)

    def _register_icons(self) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            return
        icon_theme = Gtk.IconTheme.get_for_display(display)
        icons_dir = DATA_DIR / "icons"
        if icons_dir.is_dir():
            icon_theme.add_search_path(str(icons_dir))
        Gtk.Window.set_default_icon_name(APP_ID)

    def _load_css(self) -> None:
        display = Gdk.Display.get_default()
        css_path = DATA_DIR / "style.css"
        if display is None or not css_path.is_file():
            return

        provider = Gtk.CssProvider()
        provider.load_from_path(str(css_path))
        Gtk.StyleContext.add_provider_for_display(
            display,
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _setup_actions(self) -> None:
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_a: self.quit_app())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Primary>q"])

        about_action = Gio.SimpleAction.new("about", None)
        about_action.connect("activate", self._on_about)
        self.add_action(about_action)

    def _on_about(self, *_args: object) -> None:
        about = Adw.AboutDialog(
            application_name=APP_NAME,
            application_icon=APP_ID,
            version=VERSION,
            developer_name="teteonauta",
            comments="Player de música local para GNOME, inspirado no Apple Music com o design do GNOME.",
            license_type=Gtk.License.GPL_3_0,
            website="https://github.com/teteonauta/Rondino",
        )
        about.present(self._window)
