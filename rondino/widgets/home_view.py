"""Home view ('Início'): Apple Music macOS–inspired shelves adapted to Rondino & Libadwaita."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import heapq
import os
import pwd

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("GObject", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from rondino.artwork import load_item_cover_async
from rondino.cover_generator import get_playlist_cover_manager
from rondino.library import LibraryManager
from rondino.models import Album, Playlist, Track, natural_sort_key
from rondino.player import PlayerController
from rondino.widgets.content_badge import ContentRatingBadge
from rondino.widgets.context_menu import popup_context_menu
from rondino.widgets.track_menu import TrackContextMenuController

_HERO_WIDTH = 376
_HERO_HEIGHT = 188
_SHELF_COVER_SIZE = 168
_COMPACT_COL_WIDTH = 286
_COMPACT_COVER_SIZE = 46


def _get_user_first_name() -> str:
    """Resolve the Linux system user's first name cleanly."""
    candidates: list[str] = []
    try:
        real = GLib.get_real_name()
        if real and real != "Unknown":
            candidates.append(real)
    except Exception:
        pass
    try:
        gecos = pwd.getpwuid(os.getuid()).pw_gecos.split(",", 1)[0].strip()
        if gecos:
            candidates.append(gecos)
    except Exception:
        pass
    try:
        uname = GLib.get_user_name()
        if uname:
            candidates.append(uname)
    except Exception:
        pass

    for raw in candidates:
        parts = [p for p in raw.replace("_", " ").replace(".", " ").split() if p]
        if parts:
            first = parts[0]
            return first[0].upper() + first[1:] if first.islower() else first
    return ""


def _build_time_greeting() -> str:
    """Return a warm time-of-day Portuguese greeting with the user's first name."""
    hour = datetime.now().hour
    if 5 <= hour < 12:
        prefix = "Bom dia"
    elif 12 <= hour < 18:
        prefix = "Boa tarde"
    elif 18 <= hour <= 23:
        prefix = "Boa noite"
    else:
        prefix = "Boa madrugada"

    first_name = _get_user_first_name()
    return f"{prefix}, {first_name}" if first_name else prefix


def _primary_genre_tokens(genre_str: str) -> list[str]:
    """Split compound genre strings (e.g. 'Pop; Dance') into clean non-empty tokens."""
    if not genre_str or not genre_str.strip():
        return []
    parts: list[str] = []
    for chunk in genre_str.replace("/", ";").replace(",", ";").split(";"):
        clean = chunk.strip()
        if clean:
            parts.append(clean)
    return parts


class _FeaturedPosterCard(Gtk.Box):
    """Apple Music–style wide full-bleed Split Editorial Hero card.

    Left half: full-height edge-to-edge album/playlist artwork (zero floating box).
    Right half: seamless horizontal color-bleed with crisp editorial typography & Shuffle/Play buttons.
    """

    def __init__(
        self,
        eyebrow: str,
        title: str,
        subtitle: str,
        on_open,
        on_play=None,
        on_shuffle=None,
        on_right_click=None,
        content_rating: str | None = None,
        meta_caption: str = "",
        search_text: str = "",
    ) -> None:
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=0,
            halign=Gtk.Align.START,
            valign=Gtk.Align.START,
            hexpand=False,
            vexpand=False,
        )
        self._poster_token = 0
        self.search_text = (search_text or f"{eyebrow} {title} {subtitle}").casefold()
        self.add_css_class("home-hero-slot")

        # Clean uppercase editorial eyebrow above the card (just like Apple Music Home)
        eyebrow_lbl = Gtk.Label(
            label=eyebrow.upper(),
            xalign=0.0,
            halign=Gtk.Align.FILL,
            hexpand=True,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            max_width_chars=40,
            margin_bottom=6,
            margin_start=2,
        )
        eyebrow_lbl.add_css_class("home-hero-eyebrow")
        self.append(eyebrow_lbl)

        # Wide 376×188 full-bleed split editorial card
        hero_frame = Gtk.Box(
            overflow=Gtk.Overflow.HIDDEN,
            halign=Gtk.Align.START,
            valign=Gtk.Align.START,
            hexpand=False,
            vexpand=False,
        )
        hero_frame.add_css_class("home-hero-card")
        hero_frame.set_size_request(_HERO_WIDTH, _HERO_HEIGHT)

        overlay = Gtk.Overlay(
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.FILL,
            hexpand=True,
            vexpand=True,
        )

        self._bg_picture = Gtk.Picture(
            can_shrink=True,
            content_fit=Gtk.ContentFit.COVER,
            hexpand=True,
            vexpand=True,
        )
        self._bg_picture.set_size_request(_HERO_WIDTH, _HERO_HEIGHT)
        pic_vclamp = Adw.Clamp(
            orientation=Gtk.Orientation.VERTICAL,
            maximum_size=_HERO_HEIGHT,
            tightening_threshold=_HERO_HEIGHT,
            child=self._bg_picture,
        )
        pic_hclamp = Adw.Clamp(
            orientation=Gtk.Orientation.HORIZONTAL,
            maximum_size=_HERO_WIDTH,
            tightening_threshold=_HERO_WIDTH,
            child=pic_vclamp,
        )
        overlay.set_child(pic_hclamp)

        # Right-hand editorial content panel over the seamless color-bleed
        right_panel_w = _HERO_WIDTH - _HERO_HEIGHT
        self._panel = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=4,
            halign=Gtk.Align.END,
            valign=Gtk.Align.FILL,
            hexpand=False,
            vexpand=True,
            width_request=right_panel_w,
        )
        self._panel.add_css_class("home-hero-panel")
        self._panel.add_css_class("light-text")

        text_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=3,
            vexpand=True,
            valign=Gtk.Align.CENTER,
        )
        title_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=5,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.CENTER,
            hexpand=True,
        )
        self._title_lbl = Gtk.Label(
            label=title,
            xalign=0.0,
            wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
            lines=2,
            ellipsize=Pango.EllipsizeMode.END,
            width_chars=1,
            max_width_chars=18,
            hexpand=False,
        )
        self._title_lbl.add_css_class("home-hero-card-title")
        title_row.append(self._title_lbl)
        if content_rating in ("explicit", "clean"):
            badge = ContentRatingBadge(content_rating)
            badge.add_css_class("on-poster")
            title_row.append(badge)

        self._sub_lbl = Gtk.Label(
            label=subtitle,
            xalign=0.0,
            wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
            lines=2,
            ellipsize=Pango.EllipsizeMode.END,
            width_chars=1,
            max_width_chars=22,
        )
        self._sub_lbl.add_css_class("home-hero-card-subtitle")

        text_col.append(title_row)
        text_col.append(self._sub_lbl)
        if meta_caption:
            cap_lbl = Gtk.Label(
                label=meta_caption,
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                single_line_mode=True,
                width_chars=1,
                max_width_chars=24,
                margin_top=2,
            )
            cap_lbl.add_css_class("home-hero-card-meta")
            text_col.append(cap_lbl)

        self._panel.append(text_col)

        # Hover action buttons: Shuffle + Play cleanly docked at bottom-right
        if on_play is not None or on_shuffle is not None:
            btn_row = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=6,
                halign=Gtk.Align.END,
                valign=Gtk.Align.END,
            )
            btn_row.add_css_class("home-hero-actions")
            if on_shuffle is not None:
                shuf_btn = Gtk.Button(
                    icon_name="media-playlist-shuffle-symbolic",
                    tooltip_text=f"Reproduzir {title} em ordem aleatória",
                )
                shuf_btn.add_css_class("home-hero-action-btn")
                shuf_btn.connect("clicked", lambda _b: on_shuffle())
                btn_row.append(shuf_btn)
            if on_play is not None:
                play_btn = Gtk.Button(
                    icon_name="media-playback-start-symbolic",
                    tooltip_text=f"Reproduzir {title}",
                )
                play_btn.add_css_class("home-hero-action-btn")
                play_btn.add_css_class("primary-play")
                play_btn.connect("clicked", lambda _b: on_play())
                btn_row.append(play_btn)
            self._panel.append(btn_row)

        panel_clamp = Adw.Clamp(
            maximum_size=right_panel_w,
            tightening_threshold=right_panel_w,
            halign=Gtk.Align.END,
            valign=Gtk.Align.FILL,
        )
        panel_clamp.set_child(self._panel)
        overlay.add_overlay(panel_clamp)

        click = Gtk.GestureClick.new()
        click.connect("released", lambda _g, _n, _x, _y: on_open())
        self._bg_picture.add_controller(click)

        text_click = Gtk.GestureClick.new()
        text_click.connect("released", lambda _g, _n, _x, _y: on_open())
        text_col.add_controller(text_click)

        if on_right_click is not None:
            rclick = Gtk.GestureClick.new()
            rclick.set_button(Gdk.BUTTON_SECONDARY)
            rclick.connect("pressed", lambda _g, _n, x, y: on_right_click(self, x, y))
            self.add_controller(rclick)

        hero_frame.append(overlay)
        self.append(hero_frame)

    def _apply_hero(self, tex: Gdk.Texture, is_dark_panel: bool, expected: int) -> None:
        if self._poster_token != expected:
            return
        self._bg_picture.set_paintable(tex)
        if is_dark_panel:
            self._panel.add_css_class("light-text")
            self._panel.remove_css_class("dark-text")
        else:
            self._panel.add_css_class("dark-text")
            self._panel.remove_css_class("light-text")

    def load_album_poster(self, album: Album) -> None:
        self._poster_token += 1
        tok = self._poster_token
        get_playlist_cover_manager().load_editorial_hero_async(
            image_path=album.cover_path,
            width=_HERO_WIDTH * 2,
            height=_HERO_HEIGHT * 2,
            on_ready=lambda tex, dark, t=tok: self._apply_hero(tex, dark, t),
        )

    def update_text(self, title: str, subtitle: str) -> None:
        self._title_lbl.set_label(title)
        self._sub_lbl.set_label(subtitle)
        self.search_text = f"{title} {subtitle}".casefold()

    def load_playlist_poster(self, playlist: Playlist) -> None:
        self._poster_token += 1
        tok = self._poster_token
        get_playlist_cover_manager().load_editorial_hero_async(
            playlist=playlist,
            width=_HERO_WIDTH * 2,
            height=_HERO_HEIGHT * 2,
            on_ready=lambda tex, dark, t=tok: self._apply_hero(tex, dark, t),
        )


class _CompactTrackRow(Gtk.Box):
    """Apple Music–style compact horizontal track row inside a 4-row column."""

    def __init__(
        self,
        track: Track,
        on_play,
        on_context_menu,
    ) -> None:
        super().__init__(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.CENTER,
            hexpand=True,
        )
        self.track = track
        self.search_text = f"{track.title} {track.artist} {track.album} {track.genre}".casefold()
        self._cover_token = 0
        self.add_css_class("home-compact-track-row")

        cover_overlay = Gtk.Overlay(valign=Gtk.Align.CENTER, halign=Gtk.Align.START)
        cover_frame = Gtk.Box(
            overflow=Gtk.Overflow.HIDDEN,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        cover_frame.add_css_class("home-compact-cover")
        cover_frame.set_size_request(_COMPACT_COVER_SIZE, _COMPACT_COVER_SIZE)
        self._cover_img = Gtk.Image(pixel_size=_COMPACT_COVER_SIZE)
        cover_frame.append(self._cover_img)
        cover_overlay.set_child(cover_frame)

        play_badge = Gtk.Image.new_from_icon_name("media-playback-start-symbolic")
        play_badge.set_pixel_size(16)
        play_badge.set_halign(Gtk.Align.CENTER)
        play_badge.set_valign(Gtk.Align.CENTER)
        play_badge.add_css_class("home-compact-play-overlay")
        cover_overlay.add_overlay(play_badge)
        self.append(cover_overlay)

        text_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=2,
            valign=Gtk.Align.CENTER,
            hexpand=True,
        )
        title_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=5,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.CENTER,
            hexpand=True,
        )
        t_lbl = Gtk.Label(
            label=track.title,
            xalign=0.0,
            valign=Gtk.Align.CENTER,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
            hexpand=False,
        )
        t_lbl.add_css_class("home-compact-title")
        title_row.append(t_lbl)
        if track.content_rating in ("explicit", "clean"):
            title_row.append(ContentRatingBadge(track.content_rating))

        a_lbl = Gtk.Label(
            label=track.artist,
            xalign=0.0,
            valign=Gtk.Align.CENTER,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
            hexpand=True,
        )
        a_lbl.add_css_class("caption")
        a_lbl.add_css_class("dim-label")
        a_lbl.add_css_class("home-compact-artist")

        text_col.append(title_row)
        text_col.append(a_lbl)
        self.append(text_col)

        more_btn = Gtk.Button(
            icon_name="view-more-horizontal-symbolic",
            tooltip_text="Mais opções",
            valign=Gtk.Align.CENTER,
        )
        more_btn.add_css_class("flat")
        more_btn.add_css_class("circular")
        more_btn.add_css_class("home-compact-more-btn")
        more_btn.connect(
            "clicked",
            lambda b: on_context_menu(b, b.get_width() / 2.0, b.get_height() / 2.0, track),
        )
        self.append(more_btn)

        click = Gtk.GestureClick.new()
        click.set_button(Gdk.BUTTON_PRIMARY)
        click.connect("released", lambda _g, _n, _x, _y: on_play(track))
        cover_overlay.add_controller(click)

        text_click = Gtk.GestureClick.new()
        text_click.set_button(Gdk.BUTTON_PRIMARY)
        text_click.connect("released", lambda _g, _n, _x, _y: on_play(track))
        text_col.add_controller(text_click)

        rclick = Gtk.GestureClick.new()
        rclick.set_button(Gdk.BUTTON_SECONDARY)
        rclick.connect("pressed", lambda _g, _n, x, y: on_context_menu(self, x, y, track))
        self.add_controller(rclick)

        self._load_cover(track)

    def _load_cover(self, track: Track) -> None:
        self._cover_token += 1
        tok = self._cover_token
        initial = load_item_cover_async(
            track,
            size=_COMPACT_COVER_SIZE * 2,
            on_ready=lambda tex, t=tok: self._cover_img.set_from_paintable(tex)
            if self._cover_token == t
            else None,
        )
        self._cover_img.set_from_paintable(initial)


class _CompactTrackColumn(Gtk.Box):
    """Fixed-width vertical stack of up to 4 compact track rows (Apple Music Home style)."""

    def __init__(self, rows: list[_CompactTrackRow]) -> None:
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=0,
            halign=Gtk.Align.START,
            valign=Gtk.Align.START,
            hexpand=False,
            vexpand=False,
        )
        self.set_size_request(_COMPACT_COL_WIDTH, -1)
        self.add_css_class("home-compact-col")
        self._rows = rows
        self.search_text = " ".join(r.search_text for r in rows)

        clamp = Adw.Clamp(
            maximum_size=_COMPACT_COL_WIDTH,
            tightening_threshold=_COMPACT_COL_WIDTH,
            hexpand=True,
        )
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0, hexpand=True)
        for idx, row in enumerate(rows):
            if idx > 0:
                sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
                sep.add_css_class("home-compact-sep")
                inner.append(sep)
            inner.append(row)
        clamp.set_child(inner)
        self.append(clamp)


class _HomeCard(Gtk.Box):
    """Strict fixed-width square media card matching Rondino's Albums/Playlists design."""

    def __init__(
        self,
        title: str,
        subtitle: str,
        cover_size: int,
        on_open,
        on_play=None,
        on_shuffle=None,
        on_right_click=None,
        content_rating: str | None = None,
        search_text: str = "",
    ) -> None:
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=2,
            halign=Gtk.Align.START,
            valign=Gtk.Align.START,
            hexpand=False,
            vexpand=False,
        )
        self._cover_size = cover_size
        self._cover_token = 0
        self.search_text = (search_text or f"{title} {subtitle}").casefold()
        self.add_css_class("album-card")

        overlay = Gtk.Overlay(
            halign=Gtk.Align.START,
            valign=Gtk.Align.START,
            hexpand=False,
            vexpand=False,
        )

        cover_frame = Gtk.Box(
            overflow=Gtk.Overflow.HIDDEN,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            hexpand=False,
            vexpand=False,
        )
        cover_frame.add_css_class("album-cover-frame")
        cover_frame.set_size_request(cover_size, cover_size)

        self._cover_img = Gtk.Image(pixel_size=cover_size)
        cover_frame.append(self._cover_img)
        overlay.set_child(cover_frame)

        if on_play is not None or on_shuffle is not None:
            action_row = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=6,
                halign=Gtk.Align.END,
                valign=Gtk.Align.END,
                margin_end=8,
                margin_bottom=8,
            )
            if on_shuffle is not None:
                shuf_btn = Gtk.Button(
                    icon_name="media-playlist-shuffle-symbolic",
                    tooltip_text=f"Reproduzir {title} em ordem aleatória",
                )
                shuf_btn.add_css_class("home-card-overlay-btn")
                shuf_btn.connect("clicked", lambda _b: on_shuffle())
                action_row.append(shuf_btn)
            if on_play is not None:
                play_btn = Gtk.Button(
                    icon_name="media-playback-start-symbolic",
                    tooltip_text=f"Reproduzir {title}",
                )
                play_btn.add_css_class("home-card-overlay-btn")
                play_btn.connect("clicked", lambda _b: on_play())
                action_row.append(play_btn)
            overlay.add_overlay(action_row)

        open_gesture = Gtk.GestureClick.new()
        open_gesture.connect("released", lambda _g, _n, _x, _y: on_open())
        cover_frame.add_controller(open_gesture)

        if on_right_click is not None:
            rclick = Gtk.GestureClick.new()
            rclick.set_button(Gdk.BUTTON_SECONDARY)
            rclick.connect("pressed", lambda _g, _n, x, y: on_right_click(self, x, y))
            self.add_controller(rclick)

        self.append(overlay)

        # Clamp text strictly to `cover_size` so long titles ellipsize cleanly
        # and NEVER widen the card or distort spacing inside the horizontal carousel!
        text_clamp = Adw.Clamp(
            maximum_size=cover_size,
            tightening_threshold=cover_size,
            halign=Gtk.Align.START,
            hexpand=False,
        )
        text_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=1,
            halign=Gtk.Align.FILL,
            hexpand=True,
        )

        title_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=5,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.CENTER,
            hexpand=True,
        )
        self._title_lbl = Gtk.Label(
            label=title,
            xalign=0.0,
            halign=Gtk.Align.FILL,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
            hexpand=False,
        )
        self._title_lbl.add_css_class("album-card-title")
        title_row.append(self._title_lbl)
        if content_rating in ("explicit", "clean"):
            badge = ContentRatingBadge(content_rating)
            badge.set_margin_top(6)
            title_row.append(badge)

        self._sub_lbl = Gtk.Label(
            label=subtitle,
            xalign=0.0,
            halign=Gtk.Align.FILL,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
            hexpand=True,
        )
        self._sub_lbl.add_css_class("album-card-artist")

        text_col.append(title_row)
        text_col.append(self._sub_lbl)

        text_click = Gtk.GestureClick.new()
        text_click.connect("released", lambda _g, _n, _x, _y: on_open())
        text_col.add_controller(text_click)

        text_clamp.set_child(text_col)
        self.append(text_clamp)

    def update_text(self, title: str, subtitle: str) -> None:
        self._title_lbl.set_label(title)
        self._sub_lbl.set_label(subtitle)
        self.search_text = f"{title} {subtitle}".casefold()

    def load_media_cover(self, item: Album | Track) -> None:
        self._cover_token += 1
        token = self._cover_token

        def _apply(tex, expected=token) -> None:
            if self._cover_token == expected:
                self._cover_img.set_from_paintable(tex)

        initial = load_item_cover_async(item, size=self._cover_size * 2, on_ready=_apply)
        self._cover_img.set_from_paintable(initial)

    def load_playlist_cover(self, playlist: Playlist) -> None:
        self._cover_token += 1
        token = self._cover_token

        def _apply(tex, expected=token) -> None:
            if self._cover_token == expected:
                self._cover_img.set_from_paintable(tex)

        get_playlist_cover_manager().load_texture_async(
            playlist, size=self._cover_size * 2, on_ready=_apply
        )

    def load_genre_cover(self, genre_name: str) -> None:
        self._cover_token += 1
        token = self._cover_token

        def _apply(tex, expected=token) -> None:
            if self._cover_token == expected:
                self._cover_img.set_from_paintable(tex)

        get_playlist_cover_manager().load_genre_texture_async(
            genre_name, size=self._cover_size * 2, on_ready=_apply
        )


class _HomeShelf(Gtk.Box):
    """Horizontal carousel shelf with header, optional 'Ver tudo' link, and smooth nav arrows."""

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        action_label: str = "",
        on_action=None,
        card_spacing: int = 8,
    ) -> None:
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            hexpand=True,
            vexpand=False,
        )
        self._scroll_anim: Adw.TimedAnimation | None = None
        self._nav_sync_idle_id: int = 0
        self.cards: list[Gtk.Widget] = []

        header = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            valign=Gtk.Align.CENTER,
            hexpand=True,
        )
        header.add_css_class("home-shelf-header")

        title_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=1,
            hexpand=True,
            valign=Gtk.Align.CENTER,
        )
        if on_action is not None:
            title_btn = Gtk.Button(
                halign=Gtk.Align.START,
                tooltip_text=action_label or f"Abrir {title}",
            )
            title_btn.add_css_class("flat")
            title_btn.add_css_class("home-shelf-title-btn")
            t_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, valign=Gtk.Align.CENTER)
            title_lbl = Gtk.Label(
                label=title,
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                single_line_mode=True,
                width_chars=1,
            )
            title_lbl.add_css_class("home-shelf-title")
            chev = Gtk.Image.new_from_icon_name("go-next-symbolic")
            chev.set_pixel_size(14)
            chev.add_css_class("dim-label")
            t_inner.append(title_lbl)
            t_inner.append(chev)
            title_btn.set_child(t_inner)
            title_btn.connect("clicked", lambda _b: on_action())
            title_col.append(title_btn)
        else:
            title_lbl = Gtk.Label(
                label=title,
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                single_line_mode=True,
                width_chars=1,
            )
            title_lbl.add_css_class("home-shelf-title")
            title_col.append(title_lbl)

        if subtitle:
            sub_lbl = Gtk.Label(
                label=subtitle,
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                single_line_mode=True,
                width_chars=1,
            )
            sub_lbl.add_css_class("caption")
            sub_lbl.add_css_class("dim-label")
            title_col.append(sub_lbl)

        header.append(title_col)

        controls = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=4,
            valign=Gtk.Align.CENTER,
        )

        self._prev_btn = Gtk.Button(
            icon_name="go-previous-symbolic",
            tooltip_text="Rolar para a esquerda",
            valign=Gtk.Align.CENTER,
            visible=False,
        )
        self._prev_btn.add_css_class("flat")
        self._prev_btn.add_css_class("home-shelf-nav-btn")
        self._prev_btn.connect("clicked", lambda _b: self._scroll_by(-1))
        controls.append(self._prev_btn)

        self._next_btn = Gtk.Button(
            icon_name="go-next-symbolic",
            tooltip_text="Rolar para a direita",
            valign=Gtk.Align.CENTER,
            visible=False,
        )
        self._next_btn.add_css_class("flat")
        self._next_btn.add_css_class("home-shelf-nav-btn")
        self._next_btn.connect("clicked", lambda _b: self._scroll_by(1))
        controls.append(self._next_btn)

        header.append(controls)
        self.append(header)

        self._track = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=card_spacing,
            hexpand=False,
            vexpand=False,
        )
        self._track.add_css_class("home-carousel-track")

        self._scrolled = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.EXTERNAL,
            vscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True,
            propagate_natural_width=False,
            hexpand=True,
            vexpand=False,
        )
        self._scrolled.set_child(self._track)
        vp = self._scrolled.get_child()
        if isinstance(vp, Gtk.Viewport):
            vp.set_scroll_to_focus(False)
        self.append(self._scrolled)

        hadj = self._scrolled.get_hadjustment()
        hadj.connect("changed", lambda _a: self._schedule_nav_sync())
        hadj.connect("value-changed", lambda _a: self._schedule_nav_sync())

    def append_card(self, card: Gtk.Widget) -> None:
        self.cards.append(card)
        self._track.append(card)

    def apply_search_filter(self, query: str) -> bool:
        """Show/hide cards matching `query`; return True if at least one card remains visible."""
        any_vis = False
        for card in self.cards:
            stext = getattr(card, "search_text", "")
            match = (not query) or (query in stext)
            card.set_visible(match)
            if match:
                any_vis = True
        self.set_visible(any_vis)
        self._schedule_nav_sync()
        return any_vis

    def cleanup(self) -> None:
        """Pause any running scroll animation and cancel pending idle callbacks."""
        if self._scroll_anim is not None:
            self._scroll_anim.pause()
            self._scroll_anim = None
        if self._nav_sync_idle_id != 0:
            GLib.source_remove(self._nav_sync_idle_id)
            self._nav_sync_idle_id = 0

    def _schedule_nav_sync(self) -> None:
        if self._nav_sync_idle_id != 0:
            return

        def _run() -> bool:
            self._nav_sync_idle_id = 0
            self._sync_nav_buttons()
            return False

        self._nav_sync_idle_id = GLib.idle_add(_run)

    def _sync_nav_buttons(self) -> None:
        hadj = self._scrolled.get_hadjustment()
        upper = hadj.get_upper()
        page = hadj.get_page_size()
        val = hadj.get_value()
        overflow = upper > page + 4.0
        self._prev_btn.set_visible(overflow)
        self._next_btn.set_visible(overflow)
        if overflow:
            self._prev_btn.set_sensitive(val > 1.0)
            self._next_btn.set_sensitive(val < upper - page - 1.0)

    def _scroll_by(self, direction: int) -> None:
        hadj = self._scrolled.get_hadjustment()
        page = hadj.get_page_size()
        upper = hadj.get_upper()
        if page <= 0 or upper <= page:
            return
        step = max(240.0, page * 0.78)
        cur = hadj.get_value()
        target = max(0.0, min(upper - page, cur + direction * step))
        if abs(target - cur) < 1.0:
            return

        if self._scroll_anim is not None:
            self._scroll_anim.pause()
        anim_target = Adw.CallbackAnimationTarget.new(lambda v: hadj.set_value(v))
        self._scroll_anim = Adw.TimedAnimation.new(self._scrolled, cur, target, 240, anim_target)
        self._scroll_anim.set_easing(Adw.Easing.EASE_OUT_CUBIC)
        self._scroll_anim.play()


class HomeView(Adw.Bin):
    """Dynamic Home ('Início') dashboard built with Rondino's native Libadwaita components."""

    __gsignals__ = {
        "navigate-album": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "navigate-playlist": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "navigate-artist": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "navigate-genre": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "navigate-view": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "open-preferences": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "toast-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "create-playlist-with-track": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "create-playlist-with-tracks": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "edit-playlist": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "delete-playlist": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    def __init__(self, library: LibraryManager, player: PlayerController) -> None:
        super().__init__(vexpand=True, hexpand=True)
        self._library = library
        self._player = player
        self._cover_manager = get_playlist_cover_manager()
        self._query = ""
        self._dirty = True
        self._refresh_idle_id = 0
        self._restore_scroll_idle_id = 0
        self._shelves: list[tuple[_HomeShelf, Gtk.Separator | None]] = []
        self._playlist_cards: dict[str, list[tuple[bool, _FeaturedPosterCard | _HomeCard]]] = defaultdict(list)
        self._ctx_album: Album | None = None
        self._ctx_playlist: Playlist | None = None
        self._ctx_genre: tuple[str, list[Track]] | None = None

        # Full track context menu for track cards on Home
        self._track_menu = TrackContextMenuController(
            owner=self,
            library=self._library,
            player=self._player,
            action_prefix="home-trk",
            show_album_nav=True,
            on_toast=lambda msg: self.emit("toast-requested", msg),
            on_create_playlist_with_track=lambda t: self.emit("create-playlist-with-track", t),
            on_navigate_album=lambda aid: self.emit("navigate-album", aid),
            on_navigate_artist=lambda art: self.emit("navigate-artist", art),
        )

        # Context menu actions (matching AlbumsView & PlaylistsOverview)
        self._album_actions = Gio.SimpleActionGroup()
        for name, cb in (
            ("play", self._on_ctx_album_play),
            ("shuffle", self._on_ctx_album_shuffle),
            ("play-next", self._on_ctx_album_play_next),
            ("play-later", self._on_ctx_album_play_later),
            ("toggle-favorites", self._on_ctx_album_toggle_favorites),
            ("new-playlist", self._on_ctx_album_new_playlist),
            ("open", self._on_ctx_album_open),
            ("go-artist", self._on_ctx_album_artist),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self._album_actions.add_action(act)
        alb_to_pl = Gio.SimpleAction.new("to-playlist", GLib.VariantType.new("s"))
        alb_to_pl.connect("activate", self._on_ctx_album_to_playlist)
        self._album_actions.add_action(alb_to_pl)

        self._pl_actions = Gio.SimpleActionGroup()
        for name, cb in (
            ("play", self._on_ctx_pl_play),
            ("shuffle", self._on_ctx_pl_shuffle),
            ("play-next", self._on_ctx_pl_play_next),
            ("play-later", self._on_ctx_pl_play_later),
            ("open", self._on_ctx_pl_open),
            ("edit", self._on_ctx_pl_edit),
            ("delete", self._on_ctx_pl_delete),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self._pl_actions.add_action(act)

        self._genre_actions = Gio.SimpleActionGroup()
        for name, cb in (
            ("play", self._on_ctx_genre_play),
            ("shuffle", self._on_ctx_genre_shuffle),
            ("play-next", self._on_ctx_genre_play_next),
            ("play-later", self._on_ctx_genre_play_later),
            ("open", self._on_ctx_genre_open),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self._genre_actions.add_action(act)

        # Single vertical ScrolledWindow so the greeting scrolls naturally with the shelves
        # (just like Apple Music on macOS) and never feels cramped above the first row!
        self._stack = Gtk.Stack(vexpand=True, hexpand=True)
        self.set_child(self._stack)

        content_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=0,
            hexpand=True,
            vexpand=False,
        )

        greeting_header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        greeting_header.add_css_class("home-greeting-header")
        self._greeting_lbl = Gtk.Label(
            label=_build_time_greeting(),
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        self._greeting_lbl.add_css_class("title-1")
        greeting_header.append(self._greeting_lbl)
        content_col.append(greeting_header)

        self._sections_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=20,
            hexpand=True,
            vexpand=False,
        )
        self._sections_box.add_css_class("home-sections-container")
        content_col.append(self._sections_box)

        self._main_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
        )
        self._main_scroll.set_child(content_col)
        main_vp = self._main_scroll.get_child()
        if isinstance(main_vp, Gtk.Viewport):
            main_vp.set_scroll_to_focus(False)
        self._stack.add_named(self._main_scroll, "content")

        # Empty library state
        empty_lib = Adw.StatusPage(
            icon_name="folder-music-symbolic",
            title="Sua biblioteca ainda está vazia",
            description="Adicione pastas com suas músicas em Configurações para explorar seu acervo aqui.",
            vexpand=True,
        )
        open_prefs_btn = Gtk.Button(label="Abrir Configurações", halign=Gtk.Align.CENTER)
        open_prefs_btn.add_css_class("pill")
        open_prefs_btn.add_css_class("suggested-action")
        open_prefs_btn.connect("clicked", lambda _b: self.emit("open-preferences"))
        empty_lib.set_child(open_prefs_btn)
        self._stack.add_named(empty_lib, "empty-library")

        # Empty search state
        empty_search = Adw.StatusPage(
            icon_name="edit-find-symbolic",
            title="Nenhum resultado no Início",
            description="Tente buscar por outro álbum, artista, gênero ou playlist.",
            vexpand=True,
        )
        self._stack.add_named(empty_search, "empty-search")

        self._stack.set_visible_child_name("content")

        # Reactive signals:
        # Structural changes rebuild shelves; live interactions (favorite toggle, play history)
        # update existing cards in-place and defer full shelf reordering until next visit so the
        # page never pulses or jumps under the user's cursor.
        self.connect("map", self._on_mapped)
        self.connect("unmap", lambda *_a: self.pause_animations())
        library.connect("library-reloaded", lambda *_a: self._schedule_refresh())
        library.connect("favorite-changed", lambda *_a: self._mark_deferred_dirty())
        library.connect("track-updated", lambda *_a: self._mark_deferred_dirty())
        library.connect("artist-updated", lambda *_a: self._schedule_refresh())
        library.connect("playlist-added", lambda *_a: self._schedule_refresh())
        library.connect("playlist-updated", self._on_playlist_updated_in_place)
        library.connect("playlist-removed", lambda *_a: self._schedule_refresh())
        library.connect("play-history-changed", lambda *_a: self._mark_deferred_dirty())
        self._cover_manager.connect("accent-changed", lambda *_a: self._schedule_refresh())

    # ------------------------------------------------------------------
    # Lifecycle & Search
    # ------------------------------------------------------------------

    def _on_mapped(self, _widget: Gtk.Widget) -> None:
        self._greeting_lbl.set_label(_build_time_greeting())
        if self._dirty:
            self._rebuild_shelves()

    def _mark_deferred_dirty(self) -> None:
        self._dirty = True

    @staticmethod
    def _format_playlist_subtitle(playlist: Playlist, *, featured: bool) -> str:
        count = len(playlist.tracks)
        word = "faixa" if count == 1 else "faixas"
        if featured:
            if playlist.description:
                return playlist.description
            if playlist.is_smart:
                return f"Playlist Inteligente • {count} {word}"
            return f"{count} {word}"
        if playlist.is_favorites:
            return f"Favoritas • {count} {word}"
        if playlist.is_smart:
            return f"Playlist Inteligente • {count} {word}"
        if playlist.description:
            return playlist.description
        return f"{count} {word}"

    def _on_playlist_updated_in_place(self, _lib: LibraryManager, playlist: Playlist) -> None:
        self._dirty = True
        if not self.get_mapped():
            return
        entries = self._playlist_cards.get(playlist.playlist_id)
        if not entries:
            return
        for is_featured, card in entries:
            sub = self._format_playlist_subtitle(playlist, featured=is_featured)
            card.update_text(playlist.name, sub)
            if not playlist.is_favorites:
                if isinstance(card, _FeaturedPosterCard):
                    card.load_playlist_poster(playlist)
                else:
                    card.load_playlist_cover(playlist)

    def _schedule_refresh(self) -> None:
        self._dirty = True
        if not self.get_mapped():
            return
        if self._refresh_idle_id != 0:
            return

        def _run() -> bool:
            self._refresh_idle_id = 0
            if self._dirty and self.get_mapped():
                self._rebuild_shelves()
            return False

        self._refresh_idle_id = GLib.idle_add(_run, priority=GLib.PRIORITY_DEFAULT_IDLE)

    def set_search_query(self, query: str) -> None:
        normalized = query.strip().casefold()
        if normalized == self._query:
            return
        self._query = normalized
        if self._dirty and self.get_mapped():
            self._rebuild_shelves()
        else:
            self._apply_search_filter()

    def _apply_search_filter(self) -> None:
        if not self._library.tracks:
            self._stack.set_visible_child_name("empty-library")
            return
        visible_shelves = 0
        for shelf, sep in self._shelves:
            has_match = shelf.apply_search_filter(self._query)
            if sep is not None:
                sep.set_visible(has_match and visible_shelves > 0)
            if has_match:
                visible_shelves += 1
        self._stack.set_visible_child_name("content" if visible_shelves > 0 else "empty-search")

    # ------------------------------------------------------------------
    # Dynamic Shelf Construction
    # ------------------------------------------------------------------

    def pause_animations(self) -> None:
        for shelf, _sep in self._shelves:
            shelf.cleanup()
        if self._refresh_idle_id != 0:
            GLib.source_remove(self._refresh_idle_id)
            self._refresh_idle_id = 0
        if self._restore_scroll_idle_id != 0:
            GLib.source_remove(self._restore_scroll_idle_id)
            self._restore_scroll_idle_id = 0

    def _clear_shelves(self) -> None:
        if self._restore_scroll_idle_id != 0:
            GLib.source_remove(self._restore_scroll_idle_id)
            self._restore_scroll_idle_id = 0
        # Safely detach focus & stop animations before removing child widgets
        root = self.get_root()
        if isinstance(root, Gtk.Window):
            focus = root.get_focus()
            if focus is not None and focus.is_ancestor(self._sections_box):
                root.set_focus(None)

        for shelf, _sep in self._shelves:
            shelf.cleanup()
        self._shelves.clear()
        self._playlist_cards.clear()
        child = self._sections_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._sections_box.remove(child)
            child = nxt

    def _append_shelf(self, shelf: _HomeShelf) -> None:
        if not shelf.cards:
            return
        sep: Gtk.Separator | None = None
        if self._shelves:
            sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
            sep.add_css_class("home-shelf-separator")
            self._sections_box.append(sep)
        self._sections_box.append(shelf)
        self._shelves.append((shelf, sep))

    def _rebuild_shelves(self) -> None:
        self._dirty = False
        saved_vscroll = self._main_scroll.get_vadjustment().get_value()
        self._clear_shelves()
        self._greeting_lbl.set_label(_build_time_greeting())

        if not self._library.tracks:
            self._stack.set_visible_child_name("empty-library")
            return

        # Precompute common library projections
        recent_played = self._library.get_recently_played(limit=14)
        most_played_albums = self._library.get_most_played_albums(limit=8)
        recent_added_albums = sorted(
            self._library.albums, key=lambda a: a.added_order, reverse=True
        )
        recent_3_album_ids = {
            obj.album_id
            for kind, obj in recent_played[:3]
            if kind == "album" and isinstance(obj, Album)
        }
        rediscovery_albums = self._library.get_rediscovery_albums(
            exclude_album_ids=recent_3_album_ids, limit=12
        )

        # 1. Principais Escolhas (Apple Music–style wide editorial hero cards)
        picks_shelf = self._build_top_picks_shelf(
            most_played_albums=most_played_albums,
            rediscovery_albums=rediscovery_albums,
            recent_added_albums=recent_added_albums,
        )
        self._append_shelf(picks_shelf)

        # 2. Tocados Recentemente (shown only when playback history exists)
        if recent_played:
            self._append_shelf(self._build_recently_played_shelf(recent_played))

        # 3. Músicas em Destaque (Apple Music 4-row multi-column compact tracks shelf!)
        featured_tracks_shelf = self._build_featured_tracks_shelf()
        if featured_tracks_shelf is not None:
            self._append_shelf(featured_tracks_shelf)

        # 4. Favoritas e Playlists
        if self._library.playlists:
            self._append_shelf(self._build_playlists_shelf())

        # 4. Adicionadas Recentemente (same data source as the 'Adicionadas Recentemente' tab)
        if recent_added_albums:
            self._append_shelf(self._build_recently_added_shelf(recent_added_albums[:16]))

        # 5. Prateleiras Contextuais do Acervo:
        because_shelf = self._build_because_you_listened_shelf(
            recent_played=recent_played,
            most_played_albums=most_played_albums,
        )
        if because_shelf is not None:
            self._append_shelf(because_shelf)

        more_artist_shelf = self._build_more_from_artist_shelf(
            recent_played=recent_played,
            most_played_albums=most_played_albums,
        )
        if more_artist_shelf is not None:
            self._append_shelf(more_artist_shelf)

        rediscovery_shelf = self._build_rediscovery_shelf(
            rediscovery_albums=rediscovery_albums,
            recent_added_albums=recent_added_albums,
        )
        if rediscovery_shelf is not None:
            self._append_shelf(rediscovery_shelf)

        genres_shelf = self._build_genres_shelf()
        if genres_shelf is not None:
            self._append_shelf(genres_shelf)

        self._apply_search_filter()

        if saved_vscroll > 0.5:
            def _restore_scroll(target: float = saved_vscroll) -> bool:
                self._restore_scroll_idle_id = 0
                if not self.get_mapped():
                    return False
                adj = self._main_scroll.get_vadjustment()
                max_v = max(0.0, adj.get_upper() - adj.get_page_size())
                adj.set_value(min(target, max_v))
                return False

            self._restore_scroll_idle_id = GLib.idle_add(
                _restore_scroll, priority=GLib.PRIORITY_LOW
            )

    # ------------------------------------------------------------------
    # Individual Shelf Builders
    # ------------------------------------------------------------------

    def _build_top_picks_shelf(
        self,
        most_played_albums: list[Album],
        rediscovery_albums: list[Album],
        recent_added_albums: list[Album],
    ) -> _HomeShelf:
        shelf = _HomeShelf(
            title="Principais Escolhas",
            card_spacing=12,
        )
        used_albums: set[str] = set()
        used_playlists: set[str] = set()
        max_picks = 6

        def _add_playlist_pick(pl: Playlist, eyebrow: str) -> None:
            if len(shelf.cards) >= max_picks or pl.playlist_id in used_playlists:
                return
            used_playlists.add(pl.playlist_id)
            shelf.append_card(self._make_featured_playlist_card(pl, eyebrow=eyebrow))

        def _add_album_pick(alb: Album, eyebrow: str) -> None:
            if len(shelf.cards) >= max_picks or alb.album_id in used_albums:
                return
            used_albums.add(alb.album_id)
            shelf.append_card(self._make_featured_album_card(alb, eyebrow=eyebrow))

        # 1. Favoritas (if populated)
        fav = self._library.favorites_playlist
        if fav is not None and fav.tracks:
            _add_playlist_pick(fav, "Feito para você")

        # 2. Featured Smart Playlist (if any has tracks)
        smart_pls = [pl for pl in self._library.playlists if pl.is_smart and pl.tracks]
        if smart_pls:
            _add_playlist_pick(smart_pls[0], "Playlist Inteligente")

        # 3. Most played album
        if most_played_albums:
            _add_album_pick(most_played_albums[0], "Mais Ouvido")

        # 4. Rediscovery album (distinct from most played)
        for alb in rediscovery_albums:
            if alb.album_id not in used_albums:
                _add_album_pick(alb, "Redescoberta")
                break

        # 5. User manual playlist (if any has tracks)
        user_pls = [pl for pl in self._library.get_user_playlists() if pl.tracks]
        if user_pls:
            _add_playlist_pick(user_pls[0], "Sua Playlist")

        # 6. Latest added album
        for alb in recent_added_albums:
            if alb.album_id not in used_albums:
                _add_album_pick(alb, "Adicionado Recentemente")
                break

        # Fill remaining picks up to 6 cards with rich albums from the library
        if len(shelf.cards) < max_picks:
            candidates = sorted(
                self._library.albums,
                key=lambda a: (bool(a.cover_path), len(a.tracks), a.added_order),
                reverse=True,
            )
            for alb in candidates:
                if len(shelf.cards) >= max_picks:
                    break
                eyebrow = f"Álbum • {alb.genre.split(';')[0].strip()}" if alb.genre.strip() else "Do seu acervo"
                _add_album_pick(alb, eyebrow)

        return shelf

    def _build_featured_tracks_shelf(self) -> _HomeShelf | None:
        """Build Apple Music–style horizontal 4-row multi-column compact tracks carousel."""
        tracks = list(self._library.tracks)
        if len(tracks) < 4:
            return None

        # Use heapq.nlargest (O(N log K)) instead of sorting all N tracks so 20k+ libraries stay instant!
        top_candidates = heapq.nlargest(
            64,
            tracks,
            key=lambda t: (
                t.play_count > 0,
                t.play_count,
                t.is_favorite,
                t.rating,
                t.added_order,
            ),
        )
        chosen: list[Track] = []
        album_counts: dict[str, int] = defaultdict(int)
        for trk in top_candidates:
            if album_counts[trk.album_id] >= 2 and len(top_candidates) > 16:
                continue
            chosen.append(trk)
            album_counts[trk.album_id] += 1
            if len(chosen) >= 16:
                break
        if len(chosen) < 4:
            chosen = top_candidates[:16]

        has_plays = any(t.play_count > 0 for t in chosen)
        title = "Suas Mais Ouvidas" if has_plays else "Músicas em Destaque"
        shelf = _HomeShelf(
            title=title,
            action_label="Ver todas as músicas",
            on_action=lambda: self.emit("navigate-view", "songs"),
            card_spacing=18,
        )
        for i in range(0, len(chosen), 4):
            chunk = chosen[i : i + 4]
            rows = [
                _CompactTrackRow(
                    track=t,
                    on_play=self._play_track,
                    on_context_menu=lambda w, x, y, trk: self._track_menu.popup(w, x, y, trk),
                )
                for t in chunk
            ]
            shelf.append_card(_CompactTrackColumn(rows))
        return shelf

    def _build_recently_played_shelf(
        self, recent_items: list[tuple[str, Album | Playlist | Track]]
    ) -> _HomeShelf:
        shelf = _HomeShelf(title="Tocados Recentemente")
        for kind, obj in recent_items:
            if kind == "album" and isinstance(obj, Album):
                shelf.append_card(self._make_album_card(obj, cover_size=_SHELF_COVER_SIZE))
            elif kind == "playlist" and isinstance(obj, Playlist):
                shelf.append_card(self._make_playlist_card(obj, cover_size=_SHELF_COVER_SIZE))
            elif kind == "track" and isinstance(obj, Track):
                shelf.append_card(self._make_track_card(obj, cover_size=_SHELF_COVER_SIZE))
        return shelf

    def _build_playlists_shelf(self) -> _HomeShelf:
        shelf = _HomeShelf(
            title="Favoritas e Playlists",
            action_label="Ver tudo",
            on_action=lambda: self.emit("navigate-view", "all-playlists"),
        )
        for pl in self._library.playlists:
            shelf.append_card(self._make_playlist_card(pl, cover_size=_SHELF_COVER_SIZE))
        return shelf

    def _build_recently_added_shelf(self, albums: list[Album]) -> _HomeShelf:
        shelf = _HomeShelf(
            title="Adicionadas Recentemente",
            action_label="Ver tudo",
            on_action=lambda: self.emit("navigate-view", "recent"),
        )
        for alb in albums:
            shelf.append_card(self._make_album_card(alb, cover_size=_SHELF_COVER_SIZE))
        return shelf

    def _build_because_you_listened_shelf(
        self,
        recent_played: list[tuple[str, Album | Playlist | Track]],
        most_played_albums: list[Album],
    ) -> _HomeShelf | None:
        genre_to_albums: dict[str, list[Album]] = defaultdict(list)
        exact_genre_label: dict[str, str] = {}
        for alb in self._library.albums:
            raw_genre = alb.genre.strip()
            if not raw_genre:
                continue
            for tok in _primary_genre_tokens(raw_genre):
                key = tok.casefold()
                exact_genre_label.setdefault(key, tok)
                genre_to_albums[key].append(alb)

        if not genre_to_albums:
            return None

        anchor_album: Album | None = None
        for kind, obj in recent_played:
            if kind == "album" and isinstance(obj, Album) and obj.genre.strip():
                anchor_album = obj
                break
            if kind == "track" and isinstance(obj, Track) and obj.genre.strip():
                alb = self._library.get_album(obj.album_id)
                if alb is not None:
                    anchor_album = alb
                    break
        if anchor_album is None:
            for alb in most_played_albums:
                if alb.genre.strip():
                    anchor_album = alb
                    break

        chosen_genre_key = ""
        shelf_title = ""
        shelf_sub = ""
        exclude_id = ""
        nav_genre = ""

        if anchor_album is not None:
            for tok in _primary_genre_tokens(anchor_album.genre):
                key = tok.casefold()
                others = [
                    a for a in genre_to_albums.get(key, []) if a.album_id != anchor_album.album_id
                ]
                if len(others) >= 2:
                    chosen_genre_key = key
                    nav_genre = anchor_album.genre
                    exclude_id = anchor_album.album_id
                    shelf_title = f"Porque você ouviu {anchor_album.artist}"
                    shelf_sub = f"Mais de {exact_genre_label[key]} no seu acervo"
                    break

        if not chosen_genre_key:
            ranked = sorted(genre_to_albums.items(), key=lambda kv: len(kv[1]), reverse=True)
            for key, albs in ranked:
                if len(albs) >= 3:
                    chosen_genre_key = key
                    nav_genre = albs[0].genre
                    shelf_title = f"Em destaque: {exact_genre_label[key]}"
                    break

        if not chosen_genre_key:
            return None

        related = [a for a in genre_to_albums[chosen_genre_key] if a.album_id != exclude_id]
        related.sort(
            key=lambda a: (sum(t.play_count for t in a.tracks), a.added_order),
            reverse=True,
        )
        related = related[:14]
        if len(related) < 2:
            return None

        shelf = _HomeShelf(
            title=shelf_title,
            subtitle=shelf_sub,
            action_label="Ver gênero" if nav_genre else "",
            on_action=(lambda g=nav_genre: self.emit("navigate-genre", g)) if nav_genre else None,
        )
        for alb in related:
            shelf.append_card(self._make_album_card(alb, cover_size=_SHELF_COVER_SIZE))
        return shelf

    def _build_more_from_artist_shelf(
        self,
        recent_played: list[tuple[str, Album | Playlist | Track]],
        most_played_albums: list[Album],
    ) -> _HomeShelf | None:
        by_artist: dict[str, list[Album]] = defaultdict(list)
        for alb in self._library.albums:
            if not alb.artist or alb.is_compilation:
                continue
            by_artist[alb.artist].append(alb)

        eligible = {art: albs for art, albs in by_artist.items() if len(albs) >= 2}
        if not eligible:
            return None

        chosen_artist = ""
        for kind, obj in recent_played:
            cand = ""
            if kind == "album" and isinstance(obj, Album):
                cand = obj.artist
            elif kind == "track" and isinstance(obj, Track):
                cand = obj.artist
            if cand in eligible:
                chosen_artist = cand
                break

        if not chosen_artist:
            for alb in most_played_albums:
                if alb.artist in eligible:
                    chosen_artist = alb.artist
                    break

        if not chosen_artist:
            chosen_artist = max(
                eligible.keys(),
                key=lambda a: (len(eligible[a]), sum(len(x.tracks) for x in eligible[a])),
            )

        artist_albums = sorted(
            eligible[chosen_artist],
            key=lambda a: (a.year, a.added_order),
            reverse=True,
        )
        shelf = _HomeShelf(
            title=f"Mais de {chosen_artist}",
            action_label="Ver artista",
            on_action=lambda art=chosen_artist: self.emit("navigate-artist", art),
        )
        for alb in artist_albums[:14]:
            shelf.append_card(self._make_album_card(alb, cover_size=_SHELF_COVER_SIZE))
        return shelf

    def _build_rediscovery_shelf(
        self,
        rediscovery_albums: list[Album],
        recent_added_albums: list[Album],
    ) -> _HomeShelf | None:
        if len(rediscovery_albums) >= 2:
            shelf = _HomeShelf(
                title="Redescoberta",
                subtitle="Faz tempo que não tocam por aqui",
            )
            for alb in rediscovery_albums[:12]:
                shelf.append_card(self._make_album_card(alb, cover_size=_SHELF_COVER_SIZE))
            return shelf

        if len(recent_added_albums) >= 6:
            recent_top_ids = {a.album_id for a in recent_added_albums[:6]}
            older = [
                a for a in reversed(recent_added_albums) if a.album_id not in recent_top_ids
            ][:12]
            if len(older) >= 2:
                shelf = _HomeShelf(
                    title="Redescoberta",
                    subtitle="Guardados há mais tempo na biblioteca",
                )
                for alb in older:
                    shelf.append_card(self._make_album_card(alb, cover_size=_SHELF_COVER_SIZE))
                return shelf
        return None

    def _build_genres_shelf(self) -> _HomeShelf | None:
        genre_tracks: dict[str, list[Track]] = defaultdict(list)
        genre_album_ids: dict[str, set[str]] = defaultdict(set)
        for trk in self._library.tracks:
            g = trk.genre.strip()
            if not g:
                continue
            genre_tracks[g].append(trk)
            if trk.album_id:
                genre_album_ids[g].add(trk.album_id)

        if len(genre_tracks) < 3:
            return None

        top_genres = sorted(
            genre_tracks.keys(),
            key=lambda g: (len(genre_tracks[g]), natural_sort_key(g)),
            reverse=True,
        )[:12]

        shelf = _HomeShelf(
            title="Explorar por Gênero",
            action_label="Ver tudo",
            on_action=lambda: self.emit("navigate-view", "genres"),
        )
        for gname in top_genres:
            trks = genre_tracks[gname]
            n_alb = len(genre_album_ids[gname])
            a_word = "álbum" if n_alb == 1 else "álbuns"
            t_word = "faixa" if len(trks) == 1 else "faixas"
            card = _HomeCard(
                title=gname,
                subtitle=f"{n_alb} {a_word} • {len(trks)} {t_word}",
                cover_size=_SHELF_COVER_SIZE,
                on_open=lambda g=gname: self.emit("navigate-genre", g),
                on_play=lambda ts=trks: self._play_tracks(ts),
                on_shuffle=lambda ts=trks: self._player.play_shuffled(ts),
                on_right_click=lambda w, x, y, g=gname, ts=trks: self._on_genre_right_click(w, g, ts, x, y),
                search_text=gname,
            )
            card.load_genre_cover(gname)
            shelf.append_card(card)
        return shelf

    # ------------------------------------------------------------------
    # Card Factories & Playback Helpers
    # ------------------------------------------------------------------

    def _make_featured_album_card(self, album: Album, eyebrow: str) -> _FeaturedPosterCard:
        sub_parts = [album.artist]
        if album.year > 0:
            sub_parts.append(str(album.year))
        t_word = "faixa" if len(album.tracks) == 1 else "faixas"
        meta_parts = [f"{len(album.tracks)} {t_word}"]
        if album.quality_tier == "hi-res":
            meta_parts.append("Hi-Res Lossless")
        elif album.quality_tier == "lossless":
            meta_parts.append("Lossless")
        card = _FeaturedPosterCard(
            eyebrow=eyebrow,
            title=album.title,
            subtitle=" • ".join(sub_parts),
            meta_caption=" • ".join(meta_parts),
            on_open=lambda aid=album.album_id: self.emit("navigate-album", aid),
            on_play=lambda a=album: self._play_album(a),
            on_shuffle=(lambda a=album: self._player.play_shuffled(a.tracks)) if album.tracks else None,
            on_right_click=lambda w, x, y, a=album: self._on_album_right_click(w, a, x, y),
            content_rating=album.content_rating,
            search_text=f"{eyebrow} {album.title} {album.artist} {album.genre} {album.year}",
        )
        card.load_album_poster(album)
        return card

    def _make_featured_playlist_card(self, playlist: Playlist, eyebrow: str) -> _FeaturedPosterCard:
        sub = self._format_playlist_subtitle(playlist, featured=True)
        card = _FeaturedPosterCard(
            eyebrow=eyebrow,
            title=playlist.name,
            subtitle=sub,
            on_open=lambda pl=playlist: self.emit("navigate-playlist", pl),
            on_play=(lambda pl=playlist: self._play_playlist(pl)) if playlist.tracks else None,
            on_shuffle=(lambda pl=playlist: self._shuffle_playlist(pl)) if playlist.tracks else None,
            on_right_click=lambda w, x, y, pl=playlist: self._on_playlist_right_click(w, pl, x, y),
            search_text=f"{eyebrow} {playlist.name} {playlist.description} {sub}",
        )
        card.load_playlist_poster(playlist)
        self._playlist_cards[playlist.playlist_id].append((True, card))
        return card

    def _make_album_card(self, album: Album, cover_size: int) -> _HomeCard:
        card = _HomeCard(
            title=album.title,
            subtitle=album.artist,
            cover_size=cover_size,
            on_open=lambda aid=album.album_id: self.emit("navigate-album", aid),
            on_play=lambda a=album: self._play_album(a),
            on_shuffle=(lambda a=album: self._player.play_shuffled(a.tracks)) if album.tracks else None,
            on_right_click=lambda w, x, y, a=album: self._on_album_right_click(w, a, x, y),
            content_rating=album.content_rating,
            search_text=f"{album.title} {album.artist} {album.genre} {album.year}",
        )
        card.load_media_cover(album)
        return card

    def _make_playlist_card(self, playlist: Playlist, cover_size: int) -> _HomeCard:
        sub = self._format_playlist_subtitle(playlist, featured=False)
        card = _HomeCard(
            title=playlist.name,
            subtitle=sub,
            cover_size=cover_size,
            on_open=lambda pl=playlist: self.emit("navigate-playlist", pl),
            on_play=(lambda pl=playlist: self._play_playlist(pl)) if playlist.tracks else None,
            on_shuffle=(lambda pl=playlist: self._shuffle_playlist(pl)) if playlist.tracks else None,
            on_right_click=lambda w, x, y, pl=playlist: self._on_playlist_right_click(w, pl, x, y),
            search_text=f"{playlist.name} {playlist.description} {sub}",
        )
        card.load_playlist_cover(playlist)
        self._playlist_cards[playlist.playlist_id].append((False, card))
        return card

    def _shuffle_playlist(self, playlist: Playlist) -> None:
        if playlist.tracks:
            self._player.play_shuffled(playlist.tracks)
            self._library.record_recent_playback(playlist=playlist)

    def _make_track_card(self, track: Track, cover_size: int) -> _HomeCard:
        card = _HomeCard(
            title=track.title,
            subtitle=track.artist,
            cover_size=cover_size,
            on_open=lambda aid=track.album_id, t=track: (
                self.emit("navigate-album", aid) if aid else self._play_track(t)
            ),
            on_play=lambda t=track: self._play_track(t),
            on_right_click=lambda w, x, y, t=track: self._track_menu.popup(w, x, y, t),
            content_rating=track.content_rating,
            search_text=f"{track.title} {track.artist} {track.album} {track.genre}",
        )
        card.load_media_cover(track)
        return card

    def _play_album(self, album: Album) -> None:
        if album.tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(album.tracks, start_index=0, autoplay=True)

    def _play_playlist(self, playlist: Playlist) -> None:
        if playlist.tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(playlist.tracks, start_index=0, autoplay=True)
            self._library.record_recent_playback(playlist=playlist)

    def _play_track(self, track: Track) -> None:
        self._player.play_track(track, context_tracks=self._library.tracks)

    def _play_tracks(self, tracks: list[Track]) -> None:
        if tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(tracks, start_index=0, autoplay=True)

    # ------------------------------------------------------------------
    # Context Menus
    # ------------------------------------------------------------------

    def _on_album_right_click(self, widget: Gtk.Widget, album: Album, x: float, y: float) -> None:
        self._ctx_album = album
        menu = Gio.Menu()
        if album.tracks:
            queue_sec = Gio.Menu()
            queue_sec.append("Reproduzir a Seguir", "home-alb.play-next")
            queue_sec.append("Reproduzir por Último", "home-alb.play-later")
            menu.append_section(None, queue_sec)

            lib_sec = Gio.Menu()
            all_fav = all(t.is_favorite for t in album.tracks)
            lib_sec.append(
                "Remover dos Favoritos" if all_fav else "Adicionar aos Favoritos",
                "home-alb.toggle-favorites",
            )
            pl_sub = Gio.Menu()
            new_sec = Gio.Menu()
            new_sec.append("Nova Playlist…", "home-alb.new-playlist")
            pl_sub.append_section(None, new_sec)
            user_pls = self._library.get_user_playlists()
            if user_pls:
                ex_sec = Gio.Menu()
                for pl in user_pls:
                    item = Gio.MenuItem.new(pl.name, None)
                    item.set_action_and_target_value(
                        "home-alb.to-playlist", GLib.Variant.new_string(pl.playlist_id)
                    )
                    ex_sec.append_item(item)
                pl_sub.append_section(None, ex_sec)
            lib_sec.append_submenu("Adicionar à Playlist", pl_sub)
            menu.append_section(None, lib_sec)

        nav_sec = Gio.Menu()
        nav_sec.append("Ir para o Álbum", "home-alb.open")
        nav_sec.append("Ir para o Artista", "home-alb.go-artist")
        menu.append_section(None, nav_sec)

        popup_context_menu(
            anchor_widget=widget,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={"home-alb": self._album_actions},
        )

    def _on_playlist_right_click(
        self, widget: Gtk.Widget, playlist: Playlist, x: float, y: float
    ) -> None:
        self._ctx_playlist = playlist
        menu = Gio.Menu()
        if playlist.tracks:
            queue_sec = Gio.Menu()
            queue_sec.append("Reproduzir a Seguir", "home-pl.play-next")
            queue_sec.append("Reproduzir por Último", "home-pl.play-later")
            menu.append_section(None, queue_sec)

        nav_sec = Gio.Menu()
        nav_sec.append("Abrir Playlist", "home-pl.open")
        menu.append_section(None, nav_sec)

        if not playlist.is_favorites:
            edit_sec = Gio.Menu()
            edit_sec.append(
                "Editar Regras…" if playlist.is_smart else "Editar Playlist…",
                "home-pl.edit",
            )
            edit_sec.append("Excluir Playlist…", "home-pl.delete")
            menu.append_section(None, edit_sec)

        popup_context_menu(
            anchor_widget=widget,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={"home-pl": self._pl_actions},
        )

    def _on_genre_right_click(
        self, widget: Gtk.Widget, genre_name: str, tracks: list[Track], x: float, y: float
    ) -> None:
        self._ctx_genre = (genre_name, list(tracks))
        menu = Gio.Menu()
        queue_sec = Gio.Menu()
        queue_sec.append("Reproduzir a Seguir", "home-genre.play-next")
        queue_sec.append("Reproduzir por Último", "home-genre.play-later")
        menu.append_section(None, queue_sec)

        nav_sec = Gio.Menu()
        nav_sec.append("Explorar Gênero", "home-genre.open")
        menu.append_section(None, nav_sec)

        popup_context_menu(
            anchor_widget=widget,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={"home-genre": self._genre_actions},
        )

    def _on_ctx_album_play(self, *_a: object) -> None:
        if self._ctx_album is not None:
            self._play_album(self._ctx_album)

    def _on_ctx_album_shuffle(self, *_a: object) -> None:
        if self._ctx_album is not None and self._ctx_album.tracks:
            self._player.play_shuffled(self._ctx_album.tracks)

    def _on_ctx_album_play_next(self, *_a: object) -> None:
        if self._ctx_album is not None and self._ctx_album.tracks:
            self._player.play_next(self._ctx_album.tracks)
            self.emit("toast-requested", f'"{self._ctx_album.title}" tocará a seguir')

    def _on_ctx_album_play_later(self, *_a: object) -> None:
        if self._ctx_album is not None and self._ctx_album.tracks:
            self._player.play_later(self._ctx_album.tracks)
            self.emit("toast-requested", f'"{self._ctx_album.title}" adicionado ao final da fila')

    def _on_ctx_album_toggle_favorites(self, *_a: object) -> None:
        alb = self._ctx_album
        if alb is None or not alb.tracks:
            return
        target = not all(t.is_favorite for t in alb.tracks)
        self._library.set_tracks_favorite(alb.tracks, target)
        msg = (
            f'"{alb.title}" adicionado aos Favoritos'
            if target
            else f'"{alb.title}" removido dos Favoritos'
        )
        self.emit("toast-requested", msg)

    def _on_ctx_album_new_playlist(self, *_a: object) -> None:
        alb = self._ctx_album
        if alb is not None and alb.tracks:
            self.emit("create-playlist-with-tracks", list(alb.tracks))

    def _on_ctx_album_to_playlist(self, _act: Gio.SimpleAction, param: GLib.Variant) -> None:
        alb = self._ctx_album
        if alb is None or not alb.tracks:
            return
        pl = self._library.get_playlist(param.get_string())
        if pl is None:
            return
        added = self._library.add_tracks_to_playlist(alb.tracks, pl)
        if added > 0:
            self.emit("toast-requested", f'"{alb.title}" adicionado a "{pl.name}"')
        else:
            self.emit("toast-requested", f'"{alb.title}" já está em "{pl.name}"')

    def _on_ctx_album_open(self, *_a: object) -> None:
        if self._ctx_album is not None:
            self.emit("navigate-album", self._ctx_album.album_id)

    def _on_ctx_album_artist(self, *_a: object) -> None:
        if self._ctx_album is not None and self._ctx_album.artist:
            self.emit("navigate-artist", self._ctx_album.artist)

    def _on_ctx_pl_play(self, *_a: object) -> None:
        if self._ctx_playlist is not None:
            self._play_playlist(self._ctx_playlist)

    def _on_ctx_pl_shuffle(self, *_a: object) -> None:
        if self._ctx_playlist is not None and self._ctx_playlist.tracks:
            self._player.play_shuffled(self._ctx_playlist.tracks)
            self._library.record_recent_playback(playlist=self._ctx_playlist)

    def _on_ctx_pl_play_next(self, *_a: object) -> None:
        if self._ctx_playlist is not None and self._ctx_playlist.tracks:
            self._player.play_next(self._ctx_playlist.tracks)
            self.emit("toast-requested", f'"{self._ctx_playlist.name}" tocará a seguir')

    def _on_ctx_pl_play_later(self, *_a: object) -> None:
        if self._ctx_playlist is not None and self._ctx_playlist.tracks:
            self._player.play_later(self._ctx_playlist.tracks)
            self.emit("toast-requested", f'"{self._ctx_playlist.name}" adicionada ao final da fila')

    def _on_ctx_pl_open(self, *_a: object) -> None:
        if self._ctx_playlist is not None:
            self.emit("navigate-playlist", self._ctx_playlist)

    def _on_ctx_pl_edit(self, *_a: object) -> None:
        if self._ctx_playlist is not None and not self._ctx_playlist.is_favorites:
            self.emit("edit-playlist", self._ctx_playlist)

    def _on_ctx_pl_delete(self, *_a: object) -> None:
        if self._ctx_playlist is not None and not self._ctx_playlist.is_favorites:
            self.emit("delete-playlist", self._ctx_playlist)

    def _on_ctx_genre_play(self, *_a: object) -> None:
        if self._ctx_genre is not None:
            self._play_tracks(self._ctx_genre[1])

    def _on_ctx_genre_shuffle(self, *_a: object) -> None:
        if self._ctx_genre is not None and self._ctx_genre[1]:
            self._player.play_shuffled(self._ctx_genre[1])

    def _on_ctx_genre_play_next(self, *_a: object) -> None:
        if self._ctx_genre is not None and self._ctx_genre[1]:
            self._player.play_next(self._ctx_genre[1])
            self.emit("toast-requested", f'Gênero "{self._ctx_genre[0]}" tocará a seguir')

    def _on_ctx_genre_play_later(self, *_a: object) -> None:
        if self._ctx_genre is not None and self._ctx_genre[1]:
            self._player.play_later(self._ctx_genre[1])
            self.emit("toast-requested", f'Gênero "{self._ctx_genre[0]}" adicionado ao final da fila')

    def _on_ctx_genre_open(self, *_a: object) -> None:
        if self._ctx_genre is not None:
            self.emit("navigate-genre", self._ctx_genre[0])
