"""Fixed-size Albums grid with zero-flicker harmonic layout and integrated detail subpage."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GObject", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from rondino.artwork import load_item_cover_async
from rondino.i18n import _, n_
from rondino.library import LibraryManager
from rondino.models import Album, Track, format_duration, natural_sort_key
from rondino.player import PlayerController
from rondino.widgets.audio_quality_badge import AudioQualityBadge
from rondino.widgets.content_badge import ContentRatingBadge
from rondino.widgets.context_menu import popup_context_menu
from rondino.widgets.harmonic_grid import (
    CARD_HORIZONTAL_PADDING,
    GRID_COVER_SIZES,
    GRID_ROW_SPACING,
    HarmonicGrid,
)
from rondino.widgets.songs_view import SongsTable
from rondino.widgets.track_menu import (
    TrackContextMenuController,
    confirm_remove_tracks_dialog,
)


class _AlbumCard(Gtk.Box):
    """Fixed-size 1:1 album tile with crisp HiDPI cover and left-aligned metadata."""

    def __init__(self, album: Album, cover_size: int, on_play, on_click, on_right_click) -> None:
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=2,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.START,
            hexpand=False,
            vexpand=False,
        )
        self.album = album
        self._cover_size = cover_size
        self._cover_token: int = 0
        self._selected: bool = False
        self.add_css_class("album-card")

        overlay = Gtk.Overlay(
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.START,
            hexpand=False,
            vexpand=False,
        )

        self._cover_frame = Gtk.Box(
            overflow=Gtk.Overflow.HIDDEN,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            hexpand=False,
            vexpand=False,
        )
        self._cover_frame.add_css_class("album-cover-frame")
        self._cover_frame.set_size_request(cover_size, cover_size)

        self._cover_img = Gtk.Image(pixel_size=cover_size)
        self._cover_frame.append(self._cover_img)
        overlay.set_child(self._cover_frame)

        play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text=_("Play {title}").format(title=album.title),
            halign=Gtk.Align.END,
            valign=Gtk.Align.END,
        )
        play_btn.add_css_class("album-play-overlay-btn")
        play_btn.connect("clicked", lambda _b: on_play(album))
        overlay.add_overlay(play_btn)

        gesture = Gtk.GestureClick.new()
        gesture.set_button(Gdk.BUTTON_PRIMARY)
        gesture.connect(
            "released",
            lambda g, _n, _x, _y: on_click(album, g.get_current_event_state()),
        )
        self.add_controller(gesture)

        right_click = Gtk.GestureClick.new()
        right_click.set_button(Gdk.BUTTON_SECONDARY)
        right_click.connect("pressed", lambda _g, _n, x, y: on_right_click(self, album, x, y))
        self.add_controller(right_click)

        self.append(overlay)

        title_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=5,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.CENTER,
            hexpand=True,
        )
        self._title_lbl = Gtk.Label(
            label=album.title,
            xalign=0.0,
            halign=Gtk.Align.FILL,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
            hexpand=False,
        )
        self._title_lbl.add_css_class("album-card-title")
        title_row.append(self._title_lbl)

        self._rating_badge = ContentRatingBadge(album.content_rating)
        self._rating_badge.set_margin_top(6)
        title_row.append(self._rating_badge)
        self.append(title_row)

        self._artist_lbl = Gtk.Label(
            label=album.artist,
            xalign=0.0,
            halign=Gtk.Align.FILL,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
            hexpand=True,
        )
        self._artist_lbl.add_css_class("album-card-artist")
        self.append(self._artist_lbl)

        self.refresh_artwork()

    def set_cover_size(self, cover_size: int) -> None:
        if cover_size == self._cover_size:
            return
        self._cover_size = cover_size
        self._cover_frame.set_size_request(cover_size, cover_size)
        self._cover_img.set_pixel_size(cover_size)
        self.refresh_artwork()

    def refresh_rating(self) -> None:
        self._rating_badge.set_rating(self.album.content_rating)

    def refresh_artwork(self) -> None:
        self._cover_token += 1
        token = self._cover_token

        def _apply(tex, expected=token) -> None:
            if self._cover_token == expected:
                self._cover_img.set_from_paintable(tex)

        initial = load_item_cover_async(
            self.album, size=self._cover_size * 2, on_ready=_apply
        )
        self._cover_img.set_from_paintable(initial)

    def set_selected(self, selected: bool) -> None:
        flag = bool(selected)
        if flag == self._selected:
            return
        self._selected = flag
        if flag:
            self.add_css_class("selected")
        else:
            self.remove_css_class("selected")

    def set_subtitle_for_sort(self, sort_mode: str) -> None:
        if sort_mode == "genre" and self.album.genre:
            self._artist_lbl.set_label(f"{self.album.genre} • {self.album.artist}")
        elif sort_mode == "year" and self.album.year > 0:
            self._artist_lbl.set_label(f"{self.album.year} • {self.album.artist}")
        else:
            self._artist_lbl.set_label(self.album.artist)


class AlbumsView(Adw.Bin):
    """Fixed-size Albums grid with zero-flicker harmonic spacing, detail page, and sorting."""

    __gsignals__ = {
        "navigate-artist": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "toast-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "detail-state-changed": (GObject.SignalFlags.RUN_FIRST, None, (bool, str)),
        "create-playlist-with-track": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "create-playlist-with-tracks": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    def __init__(
        self,
        albums: list[Album],
        library: LibraryManager,
        player: PlayerController,
        title: str | None = None,
        subtitle: str = "",
        zoom_level: str = "medium",
        detail_zoom_level: str | None = None,
        show_track_covers: bool = True,
        sort_mode: str = "title",
        allow_sort: bool = True,
    ) -> None:
        super().__init__(vexpand=True, hexpand=True)
        resolved_title = _("Albums") if title is None else title
        self._albums = list(albums)
        self._albums_by_id = {a.album_id: a for a in self._albums}
        self._library = library
        self._player = player
        self._zoom_level = zoom_level if zoom_level in GRID_COVER_SIZES else "medium"
        self._detail_zoom_level = (
            detail_zoom_level if detail_zoom_level in GRID_COVER_SIZES else self._zoom_level
        )
        self._show_track_covers = show_track_covers
        self._sort_mode = sort_mode
        self._allow_sort = allow_sort
        self._custom_subtitle = subtitle
        self._query = ""
        self._selected_album: Album | None = None
        self._context_album: Album | None = None
        self._context_albums: list[Album] = []
        self._selected_album_ids: set[str] = set()
        self._selection_anchor_id: str | None = None
        self._drag_active: bool = False
        self._just_dragged: bool = False
        self._drag_start_x: float = 0.0
        self._drag_start_y: float = 0.0
        self._drag_initial_sel: set[str] = set()
        self._rubberband_rect: tuple[float, float, float, float] | None = None
        self._disc_track_rows: list[tuple[Track, Gtk.Image, Gtk.Label]] = []
        self._cards: list[_AlbumCard] = []
        self._grid_dirty: bool = True
        self._populate_token: int = 0
        self._pending_albums: list[Album] = []
        self._detail_cover_token: int = 0

        self._disc_track_menu = TrackContextMenuController(
            owner=self,
            library=self._library,
            player=self._player,
            action_prefix="disc-track",
            show_album_nav=False,
            on_toast=lambda msg: self.emit("toast-requested", msg),
            on_create_playlist_with_track=lambda t: self.emit("create-playlist-with-track", t),
            on_create_playlist_with_tracks=lambda trks: self.emit(
                "create-playlist-with-tracks", trks
            ),
            on_navigate_artist=lambda a: self.emit("navigate-artist", a),
        )

        self._album_actions = Gio.SimpleActionGroup()
        for name, cb in (
            ("play", self._ctx_play),
            ("play-next", self._ctx_play_next),
            ("play-later", self._ctx_play_later),
            ("toggle-favorites", self._ctx_toggle_favorites),
            ("new-playlist", self._ctx_new_playlist),
            ("open", self._ctx_open),
            ("go-artist", self._ctx_go_artist),
            ("edit-batch", self._ctx_edit_batch),
            ("remove-library", self._ctx_remove_from_library),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self._album_actions.add_action(act)

        alb_to_pl = Gio.SimpleAction.new("to-playlist", GLib.VariantType.new("s"))
        alb_to_pl.connect("activate", self._ctx_to_playlist)
        self._album_actions.add_action(alb_to_pl)

        self._stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT,
            transition_duration=240,
            hhomogeneous=False,
            vhomogeneous=False,
            vexpand=True,
            hexpand=True,
        )
        self.set_child(self._stack)

        self._grid_page = self._build_grid_page(resolved_title, subtitle)
        self._detail_page = self._build_detail_page()

        self._stack.add_named(self._grid_page, "grid")
        self._stack.add_named(self._detail_page, "detail")
        self._stack.set_visible_child_name("grid")

        self.connect("map", self._on_mapped)
        self._library.connect("track-updated", self._on_track_updated)
        self._player.connect("track-changed", self._on_player_track_changed)

    def _on_mapped(self, _widget: Gtk.Widget) -> None:
        if self._grid_dirty:
            self._populate_cards()

    def prewarm(self) -> None:
        if self._grid_dirty:
            self._populate_cards()

    def _set_detail_cover_async(self, album: Album) -> None:
        self._detail_cover_token += 1
        token = self._detail_cover_token

        def _apply(tex, expected=token) -> None:
            if self._detail_cover_token == expected:
                self._detail_cover.set_from_paintable(tex)

        self._detail_cover.set_from_paintable(
            load_item_cover_async(album, size=344, on_ready=_apply)
        )

    def _on_track_updated(self, _lib: LibraryManager, track) -> None:
        for card in self._cards:
            if card.album.album_id == track.album_id:
                card.refresh_artwork()
                card.refresh_rating()
        if self._selected_album is not None and self._selected_album.album_id == track.album_id:
            self._set_detail_cover_async(self._selected_album)
            self._detail_rating_badge.set_rating(self._selected_album.content_rating)
            self._detail_quality_badge.set_item(self._selected_album)
            if self._selected_album.has_multiple_discs:
                self._render_multi_disc_tracks(self._selected_album)

    def _on_player_track_changed(self, _player: PlayerController, current: Track | None) -> None:
        cur_id = current.track_id if current is not None else ""
        for track, ind, lbl in self._disc_track_rows:
            is_cur = track.track_id == cur_id
            ind.set_visible(is_cur)
            if is_cur:
                lbl.add_css_class("is-playing")
            else:
                lbl.remove_css_class("is-playing")

    def _build_grid_page(self, title: str, subtitle: str) -> Gtk.Widget:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)

        header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        header.add_css_class("content-view-header")

        title_lbl = Gtk.Label(label=title, xalign=0.0)
        title_lbl.add_css_class("title-2")
        header.append(title_lbl)

        self._meta_lbl = Gtk.Label(xalign=0.0)
        self._meta_lbl.add_css_class("caption")
        self._meta_lbl.add_css_class("dim-label")
        header.append(self._meta_lbl)
        root.append(header)

        cover_size = GRID_COVER_SIZES[self._zoom_level]
        self._grid = HarmonicGrid(
            cover_size=cover_size,
            row_spacing=GRID_ROW_SPACING[self._zoom_level],
        )
        self._grid.set_focusable(True)

        # Rubberband drag-selection overlay on the album grid (GNOME Files style)
        self._rubberband_area = Gtk.DrawingArea(
            can_target=False,
            hexpand=True,
            vexpand=True,
        )
        self._rubberband_area.set_draw_func(self._draw_rubberband)

        self._grid_overlay = Gtk.Overlay(child=self._grid)
        self._grid_overlay.add_overlay(self._rubberband_area)

        drag = Gtk.GestureDrag.new()
        drag.set_button(Gdk.BUTTON_PRIMARY)
        drag.connect("drag-begin", self._on_grid_drag_begin)
        drag.connect("drag-update", self._on_grid_drag_update)
        drag.connect("drag-end", self._on_grid_drag_end)
        self._grid.add_controller(drag)

        bg_click = Gtk.GestureClick.new()
        bg_click.set_button(Gdk.BUTTON_PRIMARY)
        bg_click.connect("pressed", self._on_grid_bg_pressed)
        self._grid.add_controller(bg_click)

        key_ctrl = Gtk.EventControllerKey.new()
        key_ctrl.connect("key-pressed", self._on_grid_key_pressed)
        root.add_controller(key_ctrl)

        self._scrolled = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
        )
        self._scrolled.set_child(self._grid_overlay)
        self._scrolled.get_vadjustment().connect("value-changed", self._on_grid_scrolled)
        vp = self._scrolled.get_child()
        if isinstance(vp, Gtk.Viewport):
            vp.set_scroll_to_focus(False)

        self._empty_status = Adw.StatusPage(
            icon_name="folder-music-symbolic",
            title=_("No albums found"),
            description="",
            vexpand=True,
        )

        self._grid_stack = Gtk.Stack(vexpand=True, hexpand=True)
        self._grid_stack.add_named(self._scrolled, "results")
        self._grid_stack.add_named(self._empty_status, "empty")
        root.append(self._grid_stack)

        self._update_header_meta()
        self._sync_empty_state()
        return root

    def _populate_cards(self) -> None:
        self._grid_dirty = False
        self._populate_token += 1
        token = self._populate_token

        for card in self._cards:
            card._cover_img.set_from_paintable(None)
            self._grid.remove(card)
        self._cards.clear()

        ordered_albums = (
            sorted(self._albums, key=self._album_sort_key)
            if self._allow_sort
            else list(self._albums)
        )
        if self._query:
            ordered_albums = [a for a in ordered_albums if self._matches_album(a)]
        self._pending_albums = ordered_albums
        self._update_header_meta()
        self._sync_empty_state()

        # Render only the visible viewport chunk immediately (~28 cards, <15ms);
        # remaining albums stream on demand as the user scrolls so 200+ or 5,000+
        # album libraries never allocate thousands of offscreen GTK widgets & textures.
        self._append_card_batch(token, batch_size=28)

    def _on_grid_scrolled(self, adj: Gtk.Adjustment) -> None:
        if not self._pending_albums:
            return
        upper = adj.get_upper()
        page = adj.get_page_size()
        val = adj.get_value()
        if upper <= page + 1.0 or (val + page) >= (upper - 480.0):
            self._append_card_batch(self._populate_token, batch_size=24)

    def _append_card_batch(self, token: int, batch_size: int = 24) -> bool:
        if token != self._populate_token or not self._pending_albums:
            return False

        cover_size = GRID_COVER_SIZES[self._zoom_level]
        chunk = self._pending_albums[:batch_size]
        del self._pending_albums[:batch_size]

        for album in chunk:
            card = _AlbumCard(
                album=album,
                cover_size=cover_size,
                on_play=self._on_play_album,
                on_click=self._on_card_clicked,
                on_right_click=self._on_album_right_click,
            )
            if self._allow_sort:
                card.set_subtitle_for_sort(self._sort_mode)
            card.set_selected(album.album_id in self._selected_album_ids)
            card.set_visible(self._matches_album(album))
            self._cards.append(card)
            self._grid.append(card)

        return False

    def release_offscreen_widgets(self) -> None:
        """Drop offscreen album cards & textures when this view is hidden to keep RAM low."""
        if self.get_mapped():
            return
        self._populate_token += 1
        self._detail_cover_token += 1
        self._pending_albums.clear()
        for card in self._cards:
            card._cover_img.set_from_paintable(None)
            self._grid.remove(card)
        self._cards.clear()
        self._grid_dirty = True
        if self.visible_page_name != "detail":
            self._detail_cover.set_from_paintable(None)
            self._disc_track_rows.clear()
            child = self._discs_container.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                self._discs_container.remove(child)
                child = nxt

    def _update_header_meta(self) -> None:
        sel_albums = self.get_selected_albums()
        if sel_albums:
            n_alb = len(sel_albums)
            n_trk = sum(len(a.tracks) for a in sel_albums)
            alb_txt = n_("{count} album selected", "{count} albums selected", n_alb).format(
                count=n_alb
            )
            trk_txt = n_("{count} track", "{count} tracks", n_trk).format(count=n_trk)
            self._meta_lbl.set_label(
                _("{albums} ({tracks}) • Delete to remove • Esc to clear").format(
                    albums=alb_txt, tracks=trk_txt
                )
            )
            return
        if self._custom_subtitle:
            self._meta_lbl.set_label(self._custom_subtitle)
        else:
            count = len(self._albums)
            self._meta_lbl.set_label(
                n_("{count} album in library", "{count} albums in library", count).format(
                    count=count
                )
            )

    def _sync_empty_state(self) -> None:
        if not self._albums:
            self._empty_status.set_icon_name("folder-music-symbolic")
            self._empty_status.set_title(_("Empty library"))
            if not self._library.music_dirs:
                desc = _("No music folders selected. Add folders in Preferences.")
            else:
                desc = _(
                    "Add audio files to {folder} or manage folders in Preferences."
                ).format(folder=self._library.music_dir)
            self._empty_status.set_description(GLib.markup_escape_text(desc))
            self._grid_stack.set_visible_child_name("empty")
            return
        any_match = any(self._matches_album(a) for a in self._albums)
        if not any_match:
            self._empty_status.set_icon_name("edit-find-symbolic")
            self._empty_status.set_title(_("No albums found"))
            self._empty_status.set_description(_("Try adjusting your search query."))
            self._grid_stack.set_visible_child_name("empty")
        else:
            self._grid_stack.set_visible_child_name("results")

    def set_albums(self, albums: list[Album]) -> None:
        self._albums = list(albums)
        self._albums_by_id = {a.album_id: a for a in self._albums}
        # Prune selection to albums that still exist
        self._selected_album_ids &= set(self._albums_by_id.keys())
        if self._selection_anchor_id not in self._albums_by_id:
            self._selection_anchor_id = None
        if self.get_mapped():
            self._populate_cards()
        else:
            self._grid_dirty = True
            self._update_header_meta()
            self._sync_empty_state()
        if self._selected_album is not None:
            refreshed = self._albums_by_id.get(self._selected_album.album_id)
            if refreshed is not None:
                self._open_album_detail(refreshed)
            else:
                self._selected_album = None
                self.show_grid()

    def set_sort_mode(self, mode: str) -> None:
        if not self._allow_sort or mode == self._sort_mode:
            return
        self._sort_mode = mode
        if self._grid_dirty:
            return
        if self._pending_albums:
            self._populate_cards()
            return
        for card in self._cards:
            card.set_subtitle_for_sort(mode)
        self._cards.sort(key=lambda c: self._album_sort_key(c.album))
        self._grid.reorder_children(self._cards)

    def _album_sort_key(self, album: Album) -> tuple:
        if self._sort_mode == "artist":
            return (natural_sort_key(album.artist), natural_sort_key(album.title))
        if self._sort_mode == "genre":
            return (natural_sort_key(album.genre or "—"), natural_sort_key(album.title))
        if self._sort_mode == "year":
            return (-album.year, natural_sort_key(album.title))
        return (natural_sort_key(album.title), natural_sort_key(album.artist))

    def _build_detail_page(self) -> Gtk.Widget:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)

        banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        banner.add_css_class("detail-banner")

        cover_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        cover_frame.add_css_class("detail-cover-frame")
        cover_frame.set_size_request(172, 172)

        self._detail_cover = Gtk.Image(pixel_size=172)
        cover_frame.append(self._detail_cover)
        banner.append(cover_frame)

        meta_col = Gtk.CenterBox(
            orientation=Gtk.Orientation.VERTICAL,
            valign=Gtk.Align.FILL,
            hexpand=True,
            vexpand=False,
        )

        text_top = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=4,
            valign=Gtk.Align.START,
            margin_top=4,
        )
        detail_title_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.CENTER,
            hexpand=True,
        )
        self._detail_title = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            width_chars=1,
            hexpand=False,
        )
        self._detail_title.add_css_class("detail-title")
        self._detail_rating_badge = ContentRatingBadge()
        detail_title_row.append(self._detail_title)
        detail_title_row.append(self._detail_rating_badge)

        self._detail_artist = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            width_chars=1,
        )
        self._detail_artist.add_css_class("detail-subtitle")

        meta_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            halign=Gtk.Align.START,
            valign=Gtk.Align.CENTER,
        )
        self._detail_meta = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            width_chars=1,
        )
        self._detail_meta.add_css_class("detail-meta")
        self._detail_quality_badge = AudioQualityBadge(compact=False)
        meta_row.append(self._detail_meta)
        meta_row.append(self._detail_quality_badge)

        text_top.append(detail_title_row)
        text_top.append(self._detail_artist)
        text_top.append(meta_row)

        actions_row = Adw.WrapBox(
            child_spacing=8,
            line_spacing=6,
            margin_bottom=2,
            halign=Gtk.Align.START,
            valign=Gtk.Align.END,
        )
        shuffle_btn = Gtk.Button(
            icon_name="media-playlist-shuffle-symbolic",
            tooltip_text=_("Shuffle"),
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        shuffle_btn.add_css_class("circular")
        shuffle_btn.add_css_class("banner-circle-btn")
        shuffle_btn.connect("clicked", self._on_shuffle_selected_album)
        actions_row.append(shuffle_btn)

        play_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        play_btn.add_css_class("pill")
        play_btn.add_css_class("suggested-action")
        play_btn.set_child(
            Adw.ButtonContent(icon_name="media-playback-start-symbolic", label=_("Play"))
        )
        play_btn.connect("clicked", self._on_play_selected_album)
        actions_row.append(play_btn)

        # Action group for the '+' Add Album popover menu (Favorites + Playlists)
        self._album_add_actions = Gio.SimpleActionGroup()
        fav_alb_act = Gio.SimpleAction.new("toggle-favorites", None)
        fav_alb_act.connect("activate", self._on_add_album_toggle_favorites)
        self._album_add_actions.add_action(fav_alb_act)

        new_pl_alb_act = Gio.SimpleAction.new("new-playlist", None)
        new_pl_alb_act.connect("activate", self._on_add_album_new_playlist)
        self._album_add_actions.add_action(new_pl_alb_act)

        to_pl_alb_act = Gio.SimpleAction.new("to-playlist", GLib.VariantType.new("s"))
        to_pl_alb_act.connect("activate", self._on_add_album_to_playlist)
        self._album_add_actions.add_action(to_pl_alb_act)
        self.insert_action_group("album-add", self._album_add_actions)

        self._detail_add_btn = Gtk.MenuButton(
            icon_name="list-add-symbolic",
            tooltip_text=_("Add album"),
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        self._detail_add_btn.add_css_class("circular")
        self._detail_add_btn.add_css_class("banner-circle-btn")
        self._detail_add_btn.set_create_popup_func(self._on_build_add_album_menu)
        actions_row.append(self._detail_add_btn)

        edit_alb_btn = Gtk.Button(
            icon_name="document-edit-symbolic",
            tooltip_text=_("Batch edit album"),
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        edit_alb_btn.add_css_class("circular")
        edit_alb_btn.add_css_class("banner-circle-btn")
        edit_alb_btn.connect("clicked", self._on_edit_selected_album)
        actions_row.append(edit_alb_btn)

        remove_alb_btn = Gtk.Button(
            icon_name="user-trash-symbolic",
            tooltip_text=_("Remove album from library"),
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        remove_alb_btn.add_css_class("circular")
        remove_alb_btn.add_css_class("banner-circle-btn")
        remove_alb_btn.connect("clicked", self._on_remove_selected_album)
        actions_row.append(remove_alb_btn)

        meta_col.set_start_widget(text_top)
        meta_col.set_end_widget(actions_row)
        banner.append(meta_col)
        root.append(banner)

        self._detail_table = SongsTable(
            player=self._player,
            library=self._library,
            show_album_column=False,
            show_track_number=True,
            show_covers=self._show_track_covers,
            zoom_level=self._detail_zoom_level,
        )

        self._discs_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
        )
        self._discs_container = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=14,
            margin_top=12,
            margin_bottom=112,
            margin_start=12,
            margin_end=12,
            hexpand=True,
        )
        self._discs_scroll.set_child(self._discs_container)
        discs_vp = self._discs_scroll.get_child()
        if isinstance(discs_vp, Gtk.Viewport):
            discs_vp.set_scroll_to_focus(False)

        self._detail_tracks_stack = Gtk.Stack(
            hhomogeneous=False, vhomogeneous=False, vexpand=True, hexpand=True
        )
        self._detail_tracks_stack.add_named(self._detail_table, "single-disc")
        self._detail_tracks_stack.add_named(self._discs_scroll, "multi-disc")
        self._detail_tracks_stack.set_visible_child_name("single-disc")
        root.append(self._detail_tracks_stack)
        return root

    def set_grid_zoom_level(self, level: str) -> None:
        if level == self._zoom_level or level not in GRID_COVER_SIZES:
            return
        self._zoom_level = level
        cover_size = GRID_COVER_SIZES[level]
        self._grid.set_metrics(cover_size, GRID_ROW_SPACING[level])
        if not self._grid_dirty:
            for card in self._cards:
                card.set_cover_size(cover_size)

    def set_detail_zoom_level(self, level: str) -> None:
        if level not in GRID_COVER_SIZES:
            return
        self._detail_zoom_level = level
        self._detail_table.set_zoom_level(level)
        if self._selected_album is not None and self._selected_album.has_multiple_discs:
            self._render_multi_disc_tracks(self._selected_album)

    def set_zoom_level(self, level: str) -> None:
        self.set_grid_zoom_level(level)
        self.set_detail_zoom_level(level)

    @property
    def detail_table(self) -> SongsTable:
        return self._detail_table

    def show_grid(self) -> None:
        self._stack.set_visible_child_name("grid")
        self.emit("detail-state-changed", False, "")

    def open_album_by_id(self, album_id: str) -> bool:
        album = self._albums_by_id.get(album_id)
        if album is None:
            return False
        self._open_album_detail(album)
        return True

    # ------------------------------------------------------------------
    # Multi-Selection (Ctrl, Shift, Rubberband drag, Ctrl+A, Delete, Esc)
    # ------------------------------------------------------------------

    def get_selected_albums(self) -> list[Album]:
        if not self._selected_album_ids:
            return []
        ordered_cards = [c.album for c in self._cards if c.album.album_id in self._selected_album_ids]
        seen = {a.album_id for a in ordered_cards}
        for alb in self._albums:
            if alb.album_id in self._selected_album_ids and alb.album_id not in seen:
                ordered_cards.append(alb)
        return ordered_cards

    def has_selection(self) -> bool:
        return bool(self._selected_album_ids)

    def clear_selection(self) -> None:
        if not self._selected_album_ids:
            return
        self._selected_album_ids.clear()
        self._selection_anchor_id = None
        self._sync_card_selection_styles()
        self._update_header_meta()

    def select_all_visible(self) -> None:
        visible_ids = {a.album_id for a in self._albums if self._matches_album(a)}
        self._selected_album_ids = visible_ids
        self._sync_card_selection_styles()
        self._update_header_meta()

    def _sync_card_selection_styles(self) -> None:
        sel = self._selected_album_ids
        for card in self._cards:
            card.set_selected(card.album.album_id in sel)

    def _on_card_clicked(self, album: Album, state: Gdk.ModifierType) -> None:
        if self._just_dragged:
            return
        self._grid.grab_focus()
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)

        if ctrl:
            if album.album_id in self._selected_album_ids:
                self._selected_album_ids.discard(album.album_id)
            else:
                self._selected_album_ids.add(album.album_id)
            self._selection_anchor_id = album.album_id
            self._sync_card_selection_styles()
            self._update_header_meta()
            return

        if shift:
            visible_cards = [c for c in self._cards if c.get_visible()]
            ids = [c.album.album_id for c in visible_cards]
            if album.album_id in ids:
                target_idx = ids.index(album.album_id)
                anchor_idx = (
                    ids.index(self._selection_anchor_id)
                    if self._selection_anchor_id in ids
                    else 0
                )
                lo, hi = min(anchor_idx, target_idx), max(anchor_idx, target_idx)
                self._selected_album_ids = set(ids[lo : hi + 1])
                if self._selection_anchor_id is None:
                    self._selection_anchor_id = ids[anchor_idx]
                self._sync_card_selection_styles()
                self._update_header_meta()
            return

        # Plain click: clear any multi-selection and open the album immediately
        if self._selected_album_ids:
            self.clear_selection()
        self._open_album_detail(album)

    def _on_grid_bg_pressed(
        self, gesture: Gtk.GestureClick, _n_press: int, x: float, y: float
    ) -> None:
        self._grid.grab_focus()
        state = gesture.get_current_event_state()
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK):
            return
        # Only clear when clicking empty background outside any card
        picked = self._grid.pick(x, y, Gtk.PickFlags.DEFAULT)
        if picked is self._grid:
            self.clear_selection()

    def _on_grid_drag_begin(self, gesture: Gtk.GestureDrag, start_x: float, start_y: float) -> None:
        self._drag_start_x = start_x
        self._drag_start_y = start_y
        self._drag_active = False
        self._rubberband_rect = None
        state = gesture.get_current_event_state()
        additive = bool(state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK))
        self._drag_initial_sel = set(self._selected_album_ids) if additive else set()

    def _on_grid_drag_update(
        self, _gesture: Gtk.GestureDrag, offset_x: float, offset_y: float
    ) -> None:
        if not self._drag_active:
            if abs(offset_x) < 8.0 and abs(offset_y) < 8.0:
                return
            self._drag_active = True
            self._grid.grab_focus()

        x0 = min(self._drag_start_x, self._drag_start_x + offset_x)
        y0 = min(self._drag_start_y, self._drag_start_y + offset_y)
        x1 = max(self._drag_start_x, self._drag_start_x + offset_x)
        y1 = max(self._drag_start_y, self._drag_start_y + offset_y)
        self._rubberband_rect = (x0, y0, x1 - x0, y1 - y0)

        new_sel = set(self._drag_initial_sel)
        for card in self._cards:
            if not card.get_visible():
                continue
            ok, bounds = card.compute_bounds(self._grid)
            if not ok:
                continue
            cx0 = bounds.origin.x
            cy0 = bounds.origin.y
            cx1 = cx0 + bounds.size.width
            cy1 = cy0 + bounds.size.height
            if cx0 < x1 and cx1 > x0 and cy0 < y1 and cy1 > y0:
                new_sel.add(card.album.album_id)

        if new_sel != self._selected_album_ids:
            self._selected_album_ids = new_sel
            self._sync_card_selection_styles()
            self._update_header_meta()

        self._rubberband_area.queue_draw()

    def _on_grid_drag_end(
        self, _gesture: Gtk.GestureDrag, _offset_x: float, _offset_y: float
    ) -> None:
        if self._drag_active:
            self._drag_active = False
            self._just_dragged = True
            self._rubberband_rect = None
            self._rubberband_area.queue_draw()

            def _clear_flag() -> bool:
                self._just_dragged = False
                return False

            GLib.idle_add(_clear_flag)

    def _draw_rubberband(
        self, _area: Gtk.DrawingArea, cr, _width: int, _height: int
    ) -> None:
        rect = self._rubberband_rect
        if rect is None:
            return
        x, y, w, h = rect
        if w < 2 or h < 2:
            return
        try:
            rgba = Adw.StyleManager.get_default().get_accent_color_rgba()
            r, g, b = float(rgba.red), float(rgba.green), float(rgba.blue)
        except Exception:
            r, g, b = 0.21, 0.52, 0.89

        radius = min(6.0, w / 2.0, h / 2.0)
        pi = 3.141592653589793
        cr.new_sub_path()
        cr.arc(x + w - radius, y + radius, radius, -pi / 2, 0)
        cr.arc(x + w - radius, y + h - radius, radius, 0, pi / 2)
        cr.arc(x + radius, y + h - radius, radius, pi / 2, pi)
        cr.arc(x + radius, y + radius, radius, pi, 3 * pi / 2)
        cr.close_path()

        cr.set_source_rgba(r, g, b, 0.18)
        cr.fill_preserve()
        cr.set_source_rgba(r, g, b, 0.72)
        cr.set_line_width(1.25)
        cr.stroke()

    def _on_grid_key_pressed(
        self,
        _ctrl: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        if self._stack.get_visible_child_name() != "grid":
            return False
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if ctrl and keyval in (Gdk.KEY_a, Gdk.KEY_A):
            self.select_all_visible()
            return True
        if keyval == Gdk.KEY_Escape and self._selected_album_ids:
            self.clear_selection()
            return True
        if keyval in (Gdk.KEY_Delete, Gdk.KEY_KP_Delete) and self._selected_album_ids:
            self._confirm_remove_albums(self.get_selected_albums())
            return True
        return False

    def _confirm_remove_albums(self, albums: list[Album]) -> None:
        if not albums:
            return
        parent = self.get_root()
        if not isinstance(parent, Gtk.Window):
            return
        tracks: list[Track] = []
        for alb in albums:
            tracks.extend(alb.tracks)
        if not tracks:
            return

        tracks_txt = n_("{count} track", "{count} tracks", len(tracks)).format(count=len(tracks))
        if len(albums) == 1:
            subject = _('album "{title}" ({tracks})').format(
                title=albums[0].title, tracks=tracks_txt
            )
        else:
            albums_txt = n_("{count} album", "{count} albums", len(albums)).format(
                count=len(albums)
            )
            subject = f"{albums_txt} ({tracks_txt})"

        confirm_remove_tracks_dialog(
            parent=parent,
            library=self._library,
            player=self._player,
            tracks=tracks,
            subject_label=subject,
            on_toast=lambda msg: self.emit("toast-requested", msg),
            on_removed=lambda _n: self.clear_selection(),
        )

    def _on_remove_selected_album(self, _btn: Gtk.Button) -> None:
        if self._selected_album is not None:
            self._confirm_remove_albums([self._selected_album])

    def _on_album_right_click(self, card: Gtk.Widget, album: Album, x: float, y: float) -> None:
        if album.album_id in self._selected_album_ids and len(self._selected_album_ids) > 1:
            targets = self.get_selected_albums()
        else:
            targets = [album]
        self._context_albums = targets
        self._context_album = targets[0]
        multi = len(targets) > 1
        n = len(targets)
        all_tracks = [t for alb in targets for t in alb.tracks]

        menu = Gio.Menu()
        play_sec = Gio.Menu()
        play_sec.append(
            n_("Play {count} Album", "Play {count} Albums", n).format(count=n)
            if multi
            else _("Play Album"),
            "album.play",
        )
        play_sec.append(_("Play Next"), "album.play-next")
        play_sec.append(_("Play Last"), "album.play-later")
        menu.append_section(None, play_sec)

        if all_tracks:
            lib_sec = Gio.Menu()
            all_fav = all(t.is_favorite for t in all_tracks)
            lib_sec.append(
                _("Remove from Favorites") if all_fav else _("Add to Favorites"),
                "album.toggle-favorites",
            )
            pl_sub = Gio.Menu()
            new_sec = Gio.Menu()
            new_sec.append(_("New Playlist…"), "album.new-playlist")
            pl_sub.append_section(None, new_sec)
            user_pls = self._library.get_user_playlists()
            if user_pls:
                ex_sec = Gio.Menu()
                for pl in user_pls:
                    item = Gio.MenuItem.new(pl.name, None)
                    item.set_action_and_target_value(
                        "album.to-playlist", GLib.Variant.new_string(pl.playlist_id)
                    )
                    ex_sec.append_item(item)
                pl_sub.append_section(None, ex_sec)
            lib_sec.append_submenu(_("Add to Playlist"), pl_sub)
            menu.append_section(None, lib_sec)

        nav_sec = Gio.Menu()
        if not multi:
            nav_sec.append(_("Open Album"), "album.open")
            nav_sec.append(_("Go to Artist"), "album.go-artist")
        nav_sec.append(
            n_("Batch Edit {count} Album…", "Batch Edit {count} Albums…", n).format(count=n)
            if multi
            else _("Batch Edit Album…"),
            "album.edit-batch",
        )
        menu.append_section(None, nav_sec)

        if any(t.uri for t in all_tracks):
            danger_sec = Gio.Menu()
            danger_sec.append(
                n_(
                    "Remove {count} Album from Library…",
                    "Remove {count} Albums from Library…",
                    n,
                ).format(count=n)
                if multi
                else _("Remove Album from Library…"),
                "album.remove-library",
            )
            menu.append_section(None, danger_sec)

        popup_context_menu(
            anchor_widget=card,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={"album": self._album_actions},
        )

    def _ctx_tracks(self) -> list[Track]:
        return [t for alb in self._context_albums for t in alb.tracks]

    def _ctx_play(self, *_a: object) -> None:
        tracks = self._ctx_tracks()
        if tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(tracks, start_index=0, autoplay=True)

    def _ctx_play_next(self, *_a: object) -> None:
        tracks = self._ctx_tracks()
        if not tracks:
            return
        self._player.play_next(tracks)
        if len(self._context_albums) == 1:
            self.emit(
                "toast-requested",
                _('"{title}" will play next').format(title=self._context_albums[0].title),
            )
        else:
            count = len(self._context_albums)
            self.emit(
                "toast-requested",
                n_("{count} album will play next", "{count} albums will play next", count).format(
                    count=count
                ),
            )

    def _ctx_play_later(self, *_a: object) -> None:
        tracks = self._ctx_tracks()
        if not tracks:
            return
        self._player.play_later(tracks)
        if len(self._context_albums) == 1:
            self.emit(
                "toast-requested",
                _('Added "{title}" to the end of the queue').format(
                    title=self._context_albums[0].title
                ),
            )
        else:
            count = len(self._context_albums)
            self.emit(
                "toast-requested",
                n_(
                    "Added {count} album to the end of the queue",
                    "Added {count} albums to the end of the queue",
                    count,
                ).format(count=count),
            )

    def _ctx_toggle_favorites(self, *_a: object) -> None:
        tracks = self._ctx_tracks()
        if not tracks:
            return
        target = not all(t.is_favorite for t in tracks)
        changed = self._library.set_tracks_favorite(tracks, target)
        if changed > 0:
            self.emit(
                "toast-requested",
                n_(
                    "Added {count} track to Favorites",
                    "Added {count} tracks to Favorites",
                    changed,
                ).format(count=changed)
                if target
                else n_(
                    "Removed {count} track from Favorites",
                    "Removed {count} tracks from Favorites",
                    changed,
                ).format(count=changed),
            )

    def _ctx_new_playlist(self, *_a: object) -> None:
        tracks = self._ctx_tracks()
        if tracks:
            self.emit("create-playlist-with-tracks", tracks)

    def _ctx_to_playlist(self, _act: Gio.SimpleAction, param: GLib.Variant) -> None:
        tracks = self._ctx_tracks()
        if not tracks:
            return
        pl = self._library.get_playlist(param.get_string())
        if pl is None:
            return
        added = self._library.add_tracks_to_playlist(tracks, pl)
        if added > 0:
            self.emit(
                "toast-requested",
                n_(
                    'Added {count} track to "{name}"',
                    'Added {count} tracks to "{name}"',
                    added,
                ).format(count=added, name=pl.name),
            )
        else:
            self.emit(
                "toast-requested",
                _('All selected tracks are already in "{name}"').format(name=pl.name),
            )

    def _ctx_open(self, *_a: object) -> None:
        if self._context_album is not None:
            self._open_album_detail(self._context_album)

    def _ctx_go_artist(self, *_a: object) -> None:
        if self._context_album is not None:
            self.emit("navigate-artist", self._context_album.artist)

    def _ctx_edit_batch(self, *_a: object) -> None:
        tracks = self._ctx_tracks()
        if not tracks:
            return
        from rondino.widgets.batch_edit_dialog import BatchTrackEditDialog

        parent = self.get_root()
        if not isinstance(parent, Gtk.Window):
            return
        count = len(self._context_albums)
        hint = (
            self._context_albums[0].title
            if count == 1
            else n_("{count} selected album", "{count} selected albums", count).format(count=count)
        )
        dlg = BatchTrackEditDialog(
            parent=parent,
            library=self._library,
            tracks=tracks,
            title_hint=hint,
            on_toast=lambda msg: self.emit("toast-requested", msg),
        )
        dlg.present(parent)

    def _ctx_remove_from_library(self, *_a: object) -> None:
        if self._context_albums:
            self._confirm_remove_albums(list(self._context_albums))

    @property
    def visible_page_name(self) -> str | None:
        return self._stack.get_visible_child_name()

    def set_search_query(self, query: str) -> None:
        normalized = query.strip().casefold()
        if normalized == self._query:
            return
        self._query = normalized
        if not self._grid_dirty:
            if self._pending_albums or normalized:
                self._populate_cards()
            else:
                for card in self._cards:
                    card.set_visible(self._matches_album(card.album))
                self._grid.queue_resize()
        self._detail_table.set_search_query(query)
        if self._selected_album is not None and self._selected_album.has_multiple_discs:
            self._render_multi_disc_tracks(self._selected_album)
        self._sync_empty_state()

    def _matches_album(self, album: Album) -> bool:
        if not self._query:
            return True
        q = self._query
        if (
            q in album.title.casefold()
            or q in album.artist.casefold()
            or q in album.genre.casefold()
            or q in str(album.year)
        ):
            return True
        return any(q in t.title.casefold() for t in album.tracks)

    def _on_play_album(self, album: Album) -> None:
        if album.tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(album.tracks, start_index=0, autoplay=True)

    def _on_play_selected_album(self, _btn: Gtk.Button) -> None:
        if self._selected_album is not None:
            self._player.set_shuffle(False)
            self._on_play_album(self._selected_album)

    def _on_shuffle_selected_album(self, _btn: Gtk.Button) -> None:
        if self._selected_album is not None and self._selected_album.tracks:
            self._player.play_shuffled(self._selected_album.tracks)

    def _on_edit_selected_album(self, _btn: Gtk.Button) -> None:
        if self._selected_album is None or not self._selected_album.tracks:
            return
        from rondino.widgets.batch_edit_dialog import BatchTrackEditDialog

        parent = self.get_root()
        if not isinstance(parent, Gtk.Window):
            return
        dlg = BatchTrackEditDialog(
            parent=parent,
            library=self._library,
            tracks=self._selected_album.tracks,
            title_hint=self._selected_album.title,
            on_toast=lambda msg: self.emit("toast-requested", msg),
        )
        dlg.present(parent)

    def _on_build_add_album_menu(self, menu_btn: Gtk.MenuButton) -> None:
        album = self._selected_album
        if album is None or not album.tracks:
            menu_btn.set_menu_model(None)
            return

        menu = Gio.Menu()

        # Favorites & Playlists (matching the track context menu with sliding submenu)
        all_fav = all(t.is_favorite for t in album.tracks)
        menu.append(
            _("Remove from Favorites") if all_fav else _("Add to Favorites"),
            "album-add.toggle-favorites",
        )

        pl_submenu = Gio.Menu()
        new_pl_sec = Gio.Menu()
        new_pl_sec.append(_("New Playlist…"), "album-add.new-playlist")
        pl_submenu.append_section(None, new_pl_sec)

        user_playlists = self._library.get_user_playlists()
        if user_playlists:
            existing_sec = Gio.Menu()
            for pl in user_playlists:
                item = Gio.MenuItem.new(pl.name, None)
                item.set_action_and_target_value(
                    "album-add.to-playlist", GLib.Variant.new_string(pl.playlist_id)
                )
                existing_sec.append_item(item)
            pl_submenu.append_section(None, existing_sec)

        menu.append_submenu(_("Add to Playlist"), pl_submenu)
        menu_btn.set_menu_model(menu)

    def _on_add_album_toggle_favorites(self, *_a: object) -> None:
        album = self._selected_album
        if album is None or not album.tracks:
            return
        all_fav = all(t.is_favorite for t in album.tracks)
        target = not all_fav
        self._library.set_tracks_favorite(album.tracks, target)
        msg = (
            _('Added "{title}" to Favorites').format(title=album.title)
            if target
            else _('Removed "{title}" from Favorites').format(title=album.title)
        )
        self.emit("toast-requested", msg)

    def _on_add_album_new_playlist(self, *_a: object) -> None:
        album = self._selected_album
        if album is not None and album.tracks:
            self.emit("create-playlist-with-tracks", list(album.tracks))

    def _on_add_album_to_playlist(self, _act: Gio.SimpleAction, param: GLib.Variant) -> None:
        album = self._selected_album
        if album is None or not album.tracks:
            return
        pl = self._library.get_playlist(param.get_string())
        if pl is None:
            return
        added = self._library.add_tracks_to_playlist(album.tracks, pl)
        if added > 0:
            self.emit(
                "toast-requested",
                _('Added "{title}" to "{name}"').format(title=album.title, name=pl.name),
            )
        else:
            self.emit(
                "toast-requested",
                _('"{title}" is already in "{name}"').format(title=album.title, name=pl.name),
            )

    def _open_album_detail(self, album: Album) -> None:
        same_album = (
            self._selected_album is not None
            and self._selected_album.album_id == album.album_id
        )
        self._selected_album = album
        self._set_detail_cover_async(album)
        self._detail_title.set_label(album.title)
        self._detail_rating_badge.set_rating(album.content_rating)
        self._detail_quality_badge.set_item(album)
        self._detail_artist.set_label(album.artist)
        parts: list[str] = []
        if album.is_compilation:
            parts.append(_("Compilation"))
        if album.genre:
            parts.append(album.genre)
        if album.year > 0:
            parts.append(str(album.year))
        if album.has_multiple_discs:
            parts.append(
                n_("{count} disc", "{count} discs", len(album.disc_numbers)).format(
                    count=len(album.disc_numbers)
                )
            )
        parts.append(
            n_("{count} track", "{count} tracks", len(album.tracks)).format(
                count=len(album.tracks)
            )
        )
        parts.append(format_duration(album.total_duration))
        self._detail_meta.set_label(" • ".join(parts))

        if album.has_multiple_discs:
            saved_disc_v = (
                self._discs_scroll.get_vadjustment().get_value() if same_album else 0.0
            )
            self._render_multi_disc_tracks(album)
            self._detail_tracks_stack.set_visible_child_name("multi-disc")
            if saved_disc_v > 0.5:
                def _restore_disc_v(target: float = saved_disc_v) -> bool:
                    adj = self._discs_scroll.get_vadjustment()
                    adj.set_value(min(target, max(0.0, adj.get_upper() - adj.get_page_size())))
                    return False
                GLib.idle_add(_restore_disc_v, priority=GLib.PRIORITY_LOW)
            else:
                self._discs_scroll.get_vadjustment().set_value(0.0)
        else:
            self._detail_table.set_tracks(album.tracks)
            self._detail_table.set_search_query(self._query)
            if not same_album:
                self._detail_table.scroll_to_top()
            self._detail_tracks_stack.set_visible_child_name("single-disc")

        self._stack.set_visible_child_name("detail")
        self.emit("detail-state-changed", True, album.title)

    def _render_multi_disc_tracks(self, album: Album) -> None:
        self._disc_track_rows.clear()
        child = self._discs_container.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._discs_container.remove(child)
            child = nxt

        current = self._player.current_track
        cur_id = current.track_id if current is not None else ""
        q = self._query

        for disc_num, disc_tracks in album.tracks_by_disc():
            visible_tracks = (
                [
                    t
                    for t in disc_tracks
                    if not q
                    or q in t.title.casefold()
                    or q in t.artist.casefold()
                    or q in t.album.casefold()
                ]
                if q
                else disc_tracks
            )
            if not visible_tracks:
                continue

            disc_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
            disc_lbl = Gtk.Label(label=_("Disc {num}").format(num=disc_num), xalign=0.0)
            disc_lbl.add_css_class("caption-heading")
            disc_lbl.add_css_class("dim-label")
            disc_lbl.add_css_class("disc-section-heading")
            disc_box.append(disc_lbl)

            lb = Gtk.ListBox(
                selection_mode=Gtk.SelectionMode.NONE,
                activate_on_single_click=False,
            )
            lb.add_css_class("artist-album-tracks")
            lb.add_css_class(f"zoom-{self._detail_zoom_level}")
            lb.connect("row-activated", self._on_disc_track_activated, album.tracks)

            for track in visible_tracks:
                trow = Gtk.ListBoxRow()
                trow.track = track  # type: ignore[attr-defined]
                trow.add_css_class("artist-track-row")

                row_box = Gtk.Box(
                    orientation=Gtk.Orientation.HORIZONTAL,
                    spacing=10,
                    valign=Gtk.Align.CENTER,
                )
                num_lbl = Gtk.Label(label=f"{track.track_number:02d}", xalign=1.0, width_chars=2)
                num_lbl.add_css_class("caption")
                num_lbl.add_css_class("dim-label")
                num_lbl.add_css_class("numeric")
                row_box.append(num_lbl)

                ind = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
                ind.set_pixel_size(14)
                ind.add_css_class("song-playing-indicator")
                is_cur = track.track_id == cur_id
                ind.set_visible(is_cur)
                row_box.append(ind)

                title_row = Gtk.Box(
                    orientation=Gtk.Orientation.HORIZONTAL,
                    spacing=6,
                    hexpand=True,
                    halign=Gtk.Align.FILL,
                    valign=Gtk.Align.CENTER,
                )
                t_lbl = Gtk.Label(
                    label=track.title,
                    xalign=0.0,
                    hexpand=False,
                    width_chars=1,
                    ellipsize=Pango.EllipsizeMode.END,
                    single_line_mode=True,
                )
                t_lbl.add_css_class("track-row-title")
                if is_cur:
                    t_lbl.add_css_class("is-playing")
                title_row.append(t_lbl)
                title_row.append(ContentRatingBadge(track.content_rating))
                row_box.append(title_row)

                if album.is_compilation or track.artist != album.artist:
                    art_lbl = Gtk.Label(
                        label=track.artist,
                        xalign=0.0,
                        width_chars=1,
                        ellipsize=Pango.EllipsizeMode.END,
                        single_line_mode=True,
                        max_width_chars=16,
                    )
                    art_lbl.add_css_class("caption")
                    art_lbl.add_css_class("dim-label")
                    row_box.append(art_lbl)

                dur_lbl = Gtk.Label(label=track.duration_str, xalign=1.0, width_chars=5)
                dur_lbl.add_css_class("caption")
                dur_lbl.add_css_class("dim-label")
                dur_lbl.add_css_class("numeric")
                row_box.append(dur_lbl)

                trow.set_child(row_box)

                rclick = Gtk.GestureClick.new()
                rclick.set_button(Gdk.BUTTON_SECONDARY)
                rclick.connect("pressed", self._on_disc_track_right_click, trow, track)
                trow.add_controller(rclick)

                self._disc_track_rows.append((track, ind, t_lbl))
                lb.append(trow)

            disc_box.append(lb)
            self._discs_container.append(disc_box)

    def _on_disc_track_activated(
        self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow, album_tracks: list[Track]
    ) -> None:
        track: Track | None = getattr(row, "track", None)
        if track is not None:
            self._player.play_track(track, context_tracks=album_tracks)

    def _on_disc_track_right_click(
        self,
        _gesture: Gtk.GestureClick,
        _n_press: int,
        x: float,
        y: float,
        row: Gtk.Widget,
        track: Track,
    ) -> None:
        self._disc_track_menu.popup(row, x, y, track)
