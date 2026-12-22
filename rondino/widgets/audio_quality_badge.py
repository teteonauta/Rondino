"""Reusable Apple Music–inspired Lossless / Hi-Res audio quality badge widget."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from rondino.models import Album, Track


class AudioQualityBadge(Gtk.Box):
    """Discreet pill badge showing 'Lossless' or 'Hi-Res Lossless' for high-quality tracks.

    Automatically hides itself (`visible = False`) for non-lossless tracks unless
    `show_lossy` is True. Tooltip always displays full codec / bit-depth / sample-rate info.
    """

    def __init__(self, item: Track | Album | None = None, *, compact: bool = False) -> None:
        super().__init__(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=4,
            halign=Gtk.Align.START,
            valign=Gtk.Align.CENTER,
            hexpand=False,
            vexpand=False,
            visible=False,
        )
        self._compact = compact
        self.add_css_class("audio-quality-badge")
        if compact:
            self.add_css_class("compact")

        self._icon = Gtk.Image.new_from_icon_name("audio-x-generic-symbolic")
        self._icon.set_pixel_size(10 if compact else 11)
        self.append(self._icon)

        self._label = Gtk.Label(single_line_mode=True, valign=Gtk.Align.CENTER)
        self._label.add_css_class("audio-quality-label")
        self.append(self._label)

        self.set_item(item)

    def set_item(self, item: Track | Album | None) -> None:
        if item is None:
            self.set_visible(False)
            self.set_tooltip_text(None)
            return

        tier = getattr(item, "quality_tier", "") or ""
        detail = getattr(item, "quality_detail_str", "") or ""

        if tier == "hi-res":
            self._label.set_label("Hi-Res" if self._compact else "Hi-Res Lossless")
            self.add_css_class("hi-res")
            self.remove_css_class("lossless")
            self.set_tooltip_text(f"Áudio Hi-Res Lossless • {detail}" if detail else "Áudio Hi-Res Lossless")
            self.set_visible(True)
        elif tier == "lossless":
            self._label.set_label("Lossless")
            self.add_css_class("lossless")
            self.remove_css_class("hi-res")
            self.set_tooltip_text(f"Áudio Lossless • {detail}" if detail else "Áudio Lossless")
            self.set_visible(True)
        else:
            self._label.set_label("")
            self.remove_css_class("hi-res")
            self.remove_css_class("lossless")
            self.set_tooltip_text(detail or None)
            self.set_visible(False)
