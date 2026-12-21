"""Reusable GNOME HIG / Libadwaita Explicit (E) / Clean (C) content rating badge."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk


class ContentRatingBadge(Gtk.Label):
    """Discreet badge displaying 'E' (Explicit) or 'C' (Clean) next to a track title.

    Hidden automatically (`visible = False`) when ``content_rating`` is ``None``.
    """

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
        self.add_css_class("content-rating-badge")
        self.set_rating(rating)

    def set_rating(self, rating: str | None) -> None:
        if rating == "explicit":
            self.set_label("E")
            self.set_tooltip_text("Conteúdo explícito")
            self.add_css_class("explicit")
            self.remove_css_class("clean")
            self.set_visible(True)
        elif rating == "clean":
            self.set_label("C")
            self.set_tooltip_text("Versão limpa (Clean)")
            self.add_css_class("clean")
            self.remove_css_class("explicit")
            self.set_visible(True)
        else:
            self.set_label("")
            self.set_tooltip_text(None)
            self.remove_css_class("explicit")
            self.remove_css_class("clean")
            self.set_visible(False)
