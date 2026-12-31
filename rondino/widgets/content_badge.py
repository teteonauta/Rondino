"""Reusable GNOME HIG / Libadwaita Explicit (E) / Clean (C) content rating badge."""

from __future__ import annotations

import weakref

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from rondino.i18n import _


class ContentRatingBadge(Gtk.Label):
    """Discreet badge displaying 'E' (Explicit) or 'C' (Clean) next to a track title.

    Hidden automatically (`visible = False`) when ``content_rating`` is ``None``
    or when globally disabled in Preferences.
    """

    _global_enabled: bool = True
    _instances: weakref.WeakSet[ContentRatingBadge] = weakref.WeakSet()

    @classmethod
    def set_global_enabled(cls, enabled: bool) -> None:
        flag = bool(enabled)
        if cls._global_enabled == flag:
            return
        cls._global_enabled = flag
        for inst in list(cls._instances):
            inst._sync_visibility()

    def __init__(self, rating: str | None = None) -> None:
        super().__init__(
            xalign=0.5,
            yalign=0.5,
            halign=Gtk.Align.START,
            valign=Gtk.Align.CENTER,
            hexpand=False,
            vexpand=False,
            width_request=16,
            height_request=16,
            width_chars=1,
            max_width_chars=1,
            single_line_mode=True,
            visible=False,
        )
        self._has_rating: bool = False
        self.add_css_class("content-rating-badge")
        ContentRatingBadge._instances.add(self)
        self.set_rating(rating)

    def _sync_visibility(self) -> None:
        self.set_visible(self._has_rating and ContentRatingBadge._global_enabled)

    def set_rating(self, rating: str | None) -> None:
        if rating == "explicit":
            self._has_rating = True
            self.set_label("E")
            self.set_tooltip_text(_("Explicit content"))
            self.add_css_class("explicit")
            self.remove_css_class("clean")
            self._sync_visibility()
        elif rating == "clean":
            self._has_rating = True
            self.set_label("C")
            self.set_tooltip_text(_("Clean version"))
            self.add_css_class("clean")
            self.remove_css_class("explicit")
            self._sync_visibility()
        else:
            self._has_rating = False
            self.set_label("")
            self.set_tooltip_text(None)
            self.remove_css_class("explicit")
            self.remove_css_class("clean")
            self.set_visible(False)
