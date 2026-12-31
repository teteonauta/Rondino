"""Reusable Apple Music–inspired Lossless / Hi-Res audio quality badge widget."""

from __future__ import annotations

import weakref

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from rondino.i18n import _
from rondino.models import Album, Track


class AudioQualityBadge(Gtk.Box):
    """Discreet pill badge showing 'Lossless' or 'Hi-Res Lossless' for high-quality tracks.

    Automatically hides itself (`visible = False`) for non-lossless tracks or when
    globally disabled in Preferences.
    """

    _global_enabled: bool = True
    _instances: weakref.WeakSet[AudioQualityBadge] = weakref.WeakSet()

    @classmethod
    def set_global_enabled(cls, enabled: bool) -> None:
        flag = bool(enabled)
        if cls._global_enabled == flag:
            return
        cls._global_enabled = flag
        for inst in list(cls._instances):
            inst._sync_visibility()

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
        self._has_tier: bool = False
        self.add_css_class("audio-quality-badge")
        if compact:
            self.add_css_class("compact")

        self._icon = Gtk.Image.new_from_icon_name("audio-x-generic-symbolic")
        self._icon.set_pixel_size(10 if compact else 11)
        self.append(self._icon)

        self._label = Gtk.Label(single_line_mode=True, valign=Gtk.Align.CENTER)
        self._label.add_css_class("audio-quality-label")
        self.append(self._label)

        AudioQualityBadge._instances.add(self)
        self.set_item(item)

    def _sync_visibility(self) -> None:
        self.set_visible(self._has_tier and AudioQualityBadge._global_enabled)

    def set_item(self, item: Track | Album | None) -> None:
        if item is None:
            self._has_tier = False
            self.set_visible(False)
            self.set_tooltip_text(None)
            return

        tier = getattr(item, "quality_tier", "") or ""
        detail = getattr(item, "quality_detail_str", "") or ""

        if tier == "hi-res":
            self._has_tier = True
            self._label.set_label(_("Hi-Res") if self._compact else _("Hi-Res Lossless"))
            self.add_css_class("hi-res")
            self.remove_css_class("lossless")
            self.set_tooltip_text(
                _("Hi-Res Lossless audio • {detail}").format(detail=detail)
                if detail
                else _("Hi-Res Lossless audio")
            )
            self._sync_visibility()
        elif tier == "lossless":
            self._has_tier = True
            self._label.set_label(_("Lossless"))
            self.add_css_class("lossless")
            self.remove_css_class("hi-res")
            self.set_tooltip_text(
                _("Lossless audio • {detail}").format(detail=detail)
                if detail
                else _("Lossless audio")
            )
            self._sync_visibility()
        else:
            self._has_tier = False
            self._label.set_label("")
            self.remove_css_class("hi-res")
            self.remove_css_class("lossless")
            self.set_tooltip_text(detail or None)
            self.set_visible(False)
