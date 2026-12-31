"""Reusable Home dashboard cards and carousel shelf widgets."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from rondino.artwork import load_item_cover_async
from rondino.cover_generator import get_playlist_cover_manager
from rondino.i18n import _
from rondino.models import Album, Playlist, Track
from rondino.widgets.content_badge import ContentRatingBadge

_HERO_WIDTH = 376
_HERO_HEIGHT = 188
_SHELF_COVER_SIZE = 168
_COMPACT_COL_WIDTH = 286
_COMPACT_COVER_SIZE = 46


class _FeaturedPosterCard(Gtk.Box):
    """Wide full-bleed Split Editorial Hero card with seamless color-bleed."""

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
                    tooltip_text=_("Shuffle {title}").format(title=title),
                )
                shuf_btn.add_css_class("home-hero-action-btn")
                shuf_btn.connect("clicked", lambda _b: on_shuffle())
                btn_row.append(shuf_btn)
            if on_play is not None:
                play_btn = Gtk.Button(
                    icon_name="media-playback-start-symbolic",
                    tooltip_text=_("Play {title}").format(title=title),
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
    """Compact horizontal track row inside a 4-row column."""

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
            tooltip_text=_("More options"),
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
    """Fixed-width vertical stack of up to 4 compact track rows."""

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
    """Fixed-width square media card matching Rondino's Albums/Playlists design."""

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
                    tooltip_text=_("Shuffle {title}").format(title=title),
                )
                shuf_btn.add_css_class("home-card-overlay-btn")
                shuf_btn.connect("clicked", lambda _b: on_shuffle())
                action_row.append(shuf_btn)
            if on_play is not None:
                play_btn = Gtk.Button(
                    icon_name="media-playback-start-symbolic",
                    tooltip_text=_("Play {title}").format(title=title),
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
    """Horizontal carousel shelf with header, optional link, and smooth nav arrows."""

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
        self._scroll_anim: Adw.Animation | None = None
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
                tooltip_text=action_label or _("Open {title}").format(title=title),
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
            tooltip_text=_("Scroll left"),
            valign=Gtk.Align.CENTER,
            visible=False,
        )
        self._prev_btn.add_css_class("flat")
        self._prev_btn.add_css_class("home-shelf-nav-btn")
        self._prev_btn.connect("clicked", lambda _b: self._scroll_by(-1))
        controls.append(self._prev_btn)

        self._next_btn = Gtk.Button(
            icon_name="go-next-symbolic",
            tooltip_text=_("Scroll right"),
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
        spring = Adw.SpringParams.new(0.96, 1.0, 220.0)
        anim = Adw.SpringAnimation.new(self._scrolled, cur, target, spring, anim_target)
        anim.set_clamp(True)
        self._scroll_anim = anim
        anim.play()
