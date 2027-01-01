"""Artists view with comfortable artist column and per-album grouped track sections."""

from __future__ import annotations

from collections import defaultdict

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("GObject", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from rondino.artwork import (
    get_placeholder_texture,
    load_item_cover_async,
    load_square_image_async,
)
from rondino.i18n import _, n_
from rondino.library import LibraryManager
from rondino.models import Album, Track, format_duration, natural_sort_key
from rondino.player import PlayerController
from rondino.widgets.artist_dialog import ArtistEditorDialog
from rondino.widgets.content_badge import ContentRatingBadge
from rondino.widgets.context_menu import popup_context_menu
from rondino.widgets.track_menu import (
    TrackContextMenuController,
    confirm_remove_tracks_dialog,
)

_ALBUM_HEADER_COVERS: dict[str, int] = {
    "small": 60,
    "medium": 76,
    "large": 96,
}


class ArtistsView(Adw.BreakpointBin):
    """Adaptive two-pane Artists view: collapses cleanly via Adw.BreakpointBin with zero overflow."""

    __gsignals__ = {
        "navigate-album": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "toast-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "create-playlist-with-track": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    def __init__(
        self,
        library: LibraryManager,
        player: PlayerController,
        zoom_level: str = "medium",
        sort_mode: str = "name-asc",
    ) -> None:
        super().__init__(
            width_request=350,
            height_request=200,
            vexpand=True,
            hexpand=True,
        )
        self._library = library
        self._player = player
        self._zoom_level = zoom_level
        self._sort_mode = sort_mode
        self._collapsed = False
        self._query = ""
        self._selected_artist: str = ""
        self._context_artist: str = ""
        self._track_rows: list[tuple[Track, Gtk.Image, Gtk.Label]] = []
        self._artist_map: dict[str, tuple[list[Album], list[Track]]] = {}
        self._sorted_artist_names: list[str] = []
        self._artist_rows_by_name: dict[str, Gtk.ListBoxRow] = {}
        self._pending_artist_names: list[str] = []
        self._pending_artist_cursor: int = 0
        self._list_render_token: int = 0
        self._list_dirty: bool = True
        self._pending_keep_artist: str = ""
        self._detail_avatar_token: int = 0
        self._albums_render_token: int = 0

        # Context menu actions for artist rows (left sidebar list)
        self._context_album: Album | None = None
        self._artist_row_actions = Gio.SimpleActionGroup()
        for name, cb in (
            ("play", self._on_artist_ctx_play),
            ("shuffle", self._on_artist_ctx_shuffle),
            ("edit", self._on_artist_ctx_edit),
            ("remove-library", self._on_artist_ctx_remove_library),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self._artist_row_actions.add_action(act)

        # Context menu actions for album headers inside artist detail
        self._artist_album_actions = Gio.SimpleActionGroup()
        for name, cb in (
            ("open", self._on_artist_alb_ctx_open),
            ("play", self._on_artist_alb_ctx_play),
            ("remove-library", self._on_artist_alb_ctx_remove_library),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self._artist_album_actions.add_action(act)

        # Shared track context menu controller for track rows inside artist album sections
        self._track_menu = TrackContextMenuController(
            owner=self,
            library=self._library,
            player=self._player,
            action_prefix="artist-track",
            show_artist_nav=False,
            on_toast=lambda msg: self.emit("toast-requested", msg),
            on_create_playlist_with_track=lambda t: self.emit("create-playlist-with-track", t),
            on_navigate_album=lambda aid: self.emit("navigate-album", aid),
        )

        # --- Left pane: Artists list (exact 295px when expanded, full-width when collapsed) ---
        left_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)

        left_header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        left_header.add_css_class("content-view-header")
        lbl = Gtk.Label(label=_("Artists"), xalign=0.0)
        lbl.add_css_class("title-2")
        self._artists_meta = Gtk.Label(xalign=0.0)
        self._artists_meta.add_css_class("caption")
        self._artists_meta.add_css_class("dim-label")
        left_header.append(lbl)
        left_header.append(self._artists_meta)
        left_col.append(left_header)

        self._listbox = Gtk.ListBox(
            selection_mode=Gtk.SelectionMode.SINGLE,
            activate_on_single_click=True,
        )
        self._listbox.add_css_class("navigation-sidebar")
        self._listbox.set_filter_func(self._filter_artist_row)
        self._listbox.connect("row-selected", self._on_artist_selected)
        self._listbox.connect("row-activated", self._on_artist_row_activated)

        artist_rclick = Gtk.GestureClick.new()
        artist_rclick.set_button(Gdk.BUTTON_SECONDARY)
        artist_rclick.connect("pressed", self._on_artist_list_right_click)
        self._listbox.add_controller(artist_rclick)

        list_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            propagate_natural_width=False,
            vexpand=True,
        )
        list_scroll.set_child(self._listbox)
        list_scroll.get_vadjustment().connect("value-changed", self._on_artist_list_scrolled)
        list_vp = list_scroll.get_child()
        if isinstance(list_vp, Gtk.Viewport):
            list_vp.set_scroll_to_focus(False)
        left_col.append(list_scroll)

        # --- Right pane: Compact back bar (only when collapsed) + Artist banner + albums ---
        right_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)

        self._compact_back_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            margin_top=6,
            margin_start=12,
            margin_end=12,
            visible=False,
        )
        compact_back_btn = Gtk.Button(halign=Gtk.Align.START)
        compact_back_btn.add_css_class("flat")
        compact_back_btn.set_child(
            Adw.ButtonContent(icon_name="go-previous-symbolic", label=_("Artists"))
        )
        compact_back_btn.connect("clicked", lambda _b: self._nav_split.set_show_content(False))
        self._compact_back_row.append(compact_back_btn)
        right_col.append(self._compact_back_row)

        banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        banner.add_css_class("detail-banner")

        self._detail_avatar_btn = Gtk.Button(
            tooltip_text=_("Click to edit artist"),
            valign=Gtk.Align.CENTER,
        )
        self._detail_avatar_btn.add_css_class("flat")
        self._detail_avatar_btn.add_css_class("detail-cover-btn")
        self._detail_avatar_btn.connect(
            "clicked",
            lambda _b: self._selected_artist and self._open_edit_artist_dialog(self._selected_artist),
        )

        avatar_lg = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        avatar_lg.add_css_class("artist-avatar")
        avatar_lg.set_size_request(136, 136)
        self._detail_avatar = Gtk.Image(pixel_size=136)
        avatar_lg.append(self._detail_avatar)
        self._detail_avatar_btn.set_child(avatar_lg)
        banner.append(self._detail_avatar_btn)

        info_col = Gtk.CenterBox(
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
        self._detail_name = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            width_chars=1,
        )
        self._detail_name.add_css_class("detail-title")
        self._detail_meta = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            width_chars=1,
        )
        self._detail_meta.add_css_class("detail-meta")

        self._detail_desc = Gtk.Label(
            xalign=0.0,
            wrap=True,
            lines=2,
            ellipsize=Pango.EllipsizeMode.END,
            visible=False,
        )
        self._detail_desc.add_css_class("caption")
        self._detail_desc.add_css_class("dim-label")

        text_top.append(self._detail_name)
        text_top.append(self._detail_meta)
        text_top.append(self._detail_desc)

        actions_box = Adw.WrapBox(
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
        shuffle_btn.connect("clicked", self._on_shuffle_artist)
        actions_box.append(shuffle_btn)

        play_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        play_btn.add_css_class("pill")
        play_btn.add_css_class("suggested-action")
        play_btn.set_child(
            Adw.ButtonContent(icon_name="media-playback-start-symbolic", label=_("Play"))
        )
        play_btn.connect("clicked", self._on_play_artist)
        actions_box.append(play_btn)

        self._edit_artist_btn = Gtk.Button(
            icon_name="document-edit-symbolic",
            tooltip_text=_("Edit Artist"),
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        self._edit_artist_btn.add_css_class("circular")
        self._edit_artist_btn.add_css_class("banner-circle-btn")
        self._edit_artist_btn.connect(
            "clicked",
            lambda _b: self._selected_artist and self._open_edit_artist_dialog(self._selected_artist),
        )
        actions_box.append(self._edit_artist_btn)

        info_col.set_start_widget(text_top)
        info_col.set_end_widget(actions_box)
        banner.append(info_col)
        right_col.append(banner)

        self._albums_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            propagate_natural_width=False,
            vexpand=True,
            hexpand=True,
        )
        self._pending_detail_albums: list[Album] = []
        self._albums_scroll.get_vadjustment().connect("value-changed", self._on_albums_scrolled)
        self._albums_container = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=22,
            margin_top=18,
            margin_bottom=112,
            margin_start=12,
            margin_end=12,
            hexpand=True,
        )
        self._albums_scroll.set_child(self._albums_container)
        albums_vp = self._albums_scroll.get_child()
        if isinstance(albums_vp, Gtk.Viewport):
            albums_vp.set_scroll_to_focus(False)
        right_col.append(self._albums_scroll)

        self._nav_split = Adw.NavigationSplitView(
            collapsed=False,
            show_content=False,
            min_sidebar_width=295,
            max_sidebar_width=295,
            sidebar=Adw.NavigationPage.new(left_col, _("Artists")),
            content=Adw.NavigationPage.new(right_col, _("Details")),
            vexpand=True,
            hexpand=True,
        )
        self._nav_split.add_css_class("rondino-inner-split")
        self.set_child(self._nav_split)

        # Collapse the internal two-pane split whenever this view itself has <= 690sp,
        # preventing AdwOverlaySplitView width overflow regardless of main sidebar state.
        bp_collapse = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 690sp"))
        bp_collapse.add_setter(self, "collapsed", True)
        self.add_breakpoint(bp_collapse)

        self.connect("map", self._on_mapped)
        self._player.connect("track-changed", self._on_player_track_changed)
        self._library.connect("track-updated", self._on_track_updated)
        self._library.connect(
            "library-reloaded",
            lambda _l: self._mark_or_rebuild(keep_artist=self._selected_artist),
        )
        self._library.connect(
            "artist-updated",
            lambda _l, name: self._mark_or_rebuild(keep_artist=name),
        )

    def _on_mapped(self, _widget: Gtk.Widget) -> None:
        if self._list_dirty:
            keep = self._pending_keep_artist or self._selected_artist
            self._pending_keep_artist = ""
            self._rebuild_artists_list(keep_artist=keep)

    def _mark_or_rebuild(self, keep_artist: str = "") -> None:
        if self.get_mapped():
            self._rebuild_artists_list(keep_artist=keep_artist)
        else:
            self._list_dirty = True
            self._pending_keep_artist = keep_artist

    def _load_artist_avatar_async(
        self,
        artist_name: str,
        fallback_album: Album,
        target_img: Gtk.Image,
        size: int,
        is_valid=None,
    ) -> None:
        profile = self._library.get_artist_profile(artist_name)
        photo_path = profile["photo_path"]
        if photo_path:
            def _on_photo(tex) -> None:
                if is_valid is not None and not is_valid():
                    return
                if tex is not None:
                    target_img.set_from_paintable(tex)
                else:
                    fb = load_item_cover_async(
                        fallback_album,
                        size=size,
                        on_ready=lambda t: target_img.set_from_paintable(t)
                        if (is_valid is None or is_valid())
                        else None,
                    )
                    target_img.set_from_paintable(fb)

            hit = load_square_image_async(photo_path, size=size, on_ready=_on_photo)
            target_img.set_from_paintable(hit if hit is not None else get_placeholder_texture())
            return

        def _on_fb(tex) -> None:
            if is_valid is None or is_valid():
                target_img.set_from_paintable(tex)

        target_img.set_from_paintable(
            load_item_cover_async(fallback_album, size=size, on_ready=_on_fb)
        )

    def _build_artist_row(self, name: str, token: int) -> Gtk.ListBoxRow:
        artist_albums, artist_tracks = self._artist_map[name]
        row = Gtk.ListBoxRow()
        row.artist_name = name  # type: ignore[attr-defined]
        box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            margin_top=5,
            margin_bottom=5,
        )
        avatar_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        avatar_frame.add_css_class("artist-avatar")
        avatar_frame.set_size_request(38, 38)
        pic = Gtk.Image(pixel_size=38)
        self._load_artist_avatar_async(
            name,
            artist_albums[0],
            pic,
            size=76,
            is_valid=lambda t=token: self._list_render_token == t,
        )
        avatar_frame.append(pic)
        box.append(avatar_frame)

        text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True)
        name_lbl = Gtk.Label(
            label=name,
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        alb_txt = n_("{count} album", "{count} albums", len(artist_albums)).format(
            count=len(artist_albums)
        )
        trk_txt = n_("{count} track", "{count} tracks", len(artist_tracks)).format(
            count=len(artist_tracks)
        )
        sub_lbl = Gtk.Label(
            label=f"{alb_txt} • {trk_txt}",
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        sub_lbl.add_css_class("caption")
        sub_lbl.add_css_class("dim-label")
        text_col.append(name_lbl)
        text_col.append(sub_lbl)
        box.append(text_col)
        row.set_child(box)
        return row

    def _matches_artist_query(self, name: str) -> bool:
        q = self._query
        if not q:
            return True
        if q in name.casefold():
            return True
        albs, trks = self._artist_map.get(name, ([], []))
        return any(q in a.title.casefold() for a in albs) or any(
            q in t.title.casefold() for t in trks
        )

    def _populate_artist_rows(self, names: list[str], keep_artist: str = "") -> None:
        self._list_render_token += 1
        token = self._list_render_token
        self._artist_rows_by_name.clear()
        self._pending_artist_names = names
        self._pending_artist_cursor = 0

        child = self._listbox.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._listbox.remove(child)
            child = nxt

        if not names:
            self._selected_artist = ""
            self._detail_name.set_label(_("No artists"))
            self._detail_meta.set_label(
                _("No results found")
                if self._query
                else _("Add music to {folder}").format(folder=self._library.music_dir)
            )
            self._detail_desc.set_visible(False)
            self._edit_artist_btn.set_visible(False)
            self._detail_avatar_btn.set_can_target(False)
            self._track_rows.clear()
            c = self._albums_container.get_first_child()
            while c is not None:
                nxt = c.get_next_sibling()
                self._albums_container.remove(c)
                c = nxt
            return

        # Render the first viewport synchronously (<= 36 rows) for instant responsiveness;
        # remaining artists stream only as the user scrolls the sidebar list.
        initial_count = 36
        if keep_artist:
            try:
                keep_idx = names.index(keep_artist)
                if keep_idx < 160:
                    initial_count = max(initial_count, keep_idx + 1)
            except ValueError:
                keep_idx = -1
        else:
            keep_idx = -1

        self._append_artist_rows_slice(min(len(names), initial_count), token)

        target_row = self._artist_rows_by_name.get(keep_artist) if keep_artist else None
        if target_row is None and keep_idx >= initial_count:
            # Materialize rows up to keep_artist only when explicitly requested
            self._append_artist_rows_slice(keep_idx + 1, token)
            target_row = self._artist_rows_by_name.get(keep_artist)
        if target_row is None:
            target_row = self._listbox.get_row_at_index(0)

        if target_row is not None:
            self._listbox.select_row(target_row)
            self._edit_artist_btn.set_visible(True)
            self._detail_avatar_btn.set_can_target(True)

    def _on_artist_list_scrolled(self, adj: Gtk.Adjustment) -> None:
        if self._pending_artist_cursor >= len(self._pending_artist_names):
            return
        if (adj.get_value() + adj.get_page_size()) >= (adj.get_upper() - 360.0):
            self._append_artist_rows_slice(
                self._pending_artist_cursor + 36, self._list_render_token
            )

    def _append_artist_rows_slice(self, end_idx: int, token: int) -> None:
        end_idx = min(end_idx, len(self._pending_artist_names))
        while self._pending_artist_cursor < end_idx:
            name = self._pending_artist_names[self._pending_artist_cursor]
            self._pending_artist_cursor += 1
            row = self._build_artist_row(name, token)
            self._artist_rows_by_name[name] = row
            self._listbox.append(row)

    def _stream_artist_rows_batch(self, token: int) -> bool:
        if token != self._list_render_token:
            return False
        self._append_artist_rows_slice(self._pending_artist_cursor + 48, token)
        return self._pending_artist_cursor < len(self._pending_artist_names)

    def _rebuild_artists_list(self, keep_artist: str = "") -> None:
        self._list_dirty = False

        by_artist: dict[str, list[Album]] = defaultdict(list)
        for album in self._library.albums:
            by_artist[album.artist].append(album)

        self._artist_map.clear()
        if self._sort_mode == "name-desc":
            sorted_names = sorted(by_artist.keys(), key=natural_sort_key, reverse=True)
        elif self._sort_mode == "albums-desc":
            sorted_names = sorted(
                by_artist.keys(),
                key=lambda n: (-len(by_artist[n]), natural_sort_key(n)),
            )
        elif self._sort_mode == "tracks-desc":
            sorted_names = sorted(
                by_artist.keys(),
                key=lambda n: (
                    -sum(len(a.tracks) for a in by_artist[n]),
                    natural_sort_key(n),
                ),
            )
        else:
            sorted_names = sorted(by_artist.keys(), key=natural_sort_key)

        for name in sorted_names:
            artist_albums = sorted(by_artist[name], key=lambda a: a.year, reverse=True)
            artist_tracks = [t for alb in artist_albums for t in alb.tracks]
            self._artist_map[name] = (artist_albums, artist_tracks)

        self._sorted_artist_names = sorted_names
        self._artists_meta.set_label(
            n_("{count} artist", "{count} artists", len(sorted_names)).format(
                count=len(sorted_names)
            )
        )

        visible_names = (
            [n for n in sorted_names if self._matches_artist_query(n)]
            if self._query
            else sorted_names
        )
        self._populate_artist_rows(visible_names, keep_artist=keep_artist)

    @GObject.Property(type=bool, default=False)
    def collapsed(self) -> bool:
        return self._collapsed

    @collapsed.setter
    def collapsed(self, value: bool) -> None:
        if self._collapsed == value:
            return
        self._collapsed = value
        self._nav_split.set_collapsed(value)
        self._compact_back_row.set_visible(value)
        if not value:
            self._nav_split.set_show_content(False)

    def _on_artist_row_activated(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        if self._collapsed and row is not None:
            self._nav_split.set_show_content(True)

    def select_artist(self, artist_name: str) -> bool:
        if self._list_dirty:
            self._rebuild_artists_list(keep_artist=artist_name)
        row = self._artist_rows_by_name.get(artist_name)
        if row is None and artist_name in self._pending_artist_names:
            idx = self._pending_artist_names.index(artist_name)
            self._append_artist_rows_slice(idx + 1, self._list_render_token)
            row = self._artist_rows_by_name.get(artist_name)
        if row is not None:
            self._listbox.select_row(row)
            if self._collapsed:
                self._nav_split.set_show_content(True)
            return True
        return False

    def set_sort_mode(self, mode: str) -> None:
        if mode == self._sort_mode:
            return
        self._sort_mode = mode
        self._mark_or_rebuild(keep_artist=self._selected_artist)

    def set_zoom_level(self, level: str) -> None:
        if level == self._zoom_level or level not in _ALBUM_HEADER_COVERS:
            return
        self._zoom_level = level
        if self._selected_artist:
            self._render_artist_albums(self._selected_artist)

    def set_search_query(self, query: str) -> None:
        normalized = query.strip().casefold()
        if normalized == self._query:
            return
        self._query = normalized
        if self._list_dirty:
            return
        visible_names = (
            [n for n in self._sorted_artist_names if self._matches_artist_query(n)]
            if self._query
            else self._sorted_artist_names
        )
        self._populate_artist_rows(visible_names, keep_artist=self._selected_artist)

    def _filter_artist_row(self, row: Gtk.ListBoxRow) -> bool:
        if not self._query:
            return True
        name: str = getattr(row, "artist_name", "")
        albs, trks = self._artist_map.get(name, ([], []))
        q = self._query
        return (
            q in name.casefold()
            or any(q in a.title.casefold() for a in albs)
            or any(q in t.title.casefold() for t in trks)
        )

    def _on_artist_selected(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is None:
            return
        name: str = getattr(row, "artist_name", "")
        if not name or name not in self._artist_map:
            return
        self._selected_artist = name
        self._render_artist_albums(name)

    def release_offscreen_widgets(self) -> None:
        """Drop offscreen artist rows and album sections when this view is hidden."""
        if self.get_mapped():
            return
        self._list_render_token += 1
        self._detail_avatar_token += 1
        self._albums_render_token += 1
        self._pending_artist_names.clear()
        self._artist_rows_by_name.clear()
        self._pending_detail_albums.clear()
        self._track_rows.clear()
        self._detail_avatar.set_from_paintable(None)
        child = self._albums_container.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._albums_container.remove(child)
            child = nxt
        r = self._listbox.get_first_child()
        while r is not None:
            nxt = r.get_next_sibling()
            self._listbox.remove(r)
            r = nxt
        self._list_dirty = True

    def _on_albums_scrolled(self, adj: Gtk.Adjustment) -> None:
        if not self._pending_detail_albums:
            return
        if (adj.get_value() + adj.get_page_size()) >= (adj.get_upper() - 480.0):
            self._append_artist_albums_page(10)

    def _render_artist_albums(self, artist_name: str) -> None:
        albs, trks = self._artist_map.get(artist_name, ([], []))
        if not albs:
            return

        self._detail_avatar_token += 1
        av_tok = self._detail_avatar_token
        self._albums_render_token += 1
        self._load_artist_avatar_async(
            artist_name,
            albs[0],
            self._detail_avatar,
            size=272,
            is_valid=lambda t=av_tok: self._detail_avatar_token == t,
        )
        self._detail_name.set_label(artist_name)
        total_secs = sum(t.duration for t in trks)
        alb_txt = n_("{count} album", "{count} albums", len(albs)).format(count=len(albs))
        trk_txt = n_("{count} track", "{count} tracks", len(trks)).format(count=len(trks))
        self._detail_meta.set_label(
            f"{alb_txt} • {trk_txt} • {format_duration(total_secs)}"
        )

        profile = self._library.get_artist_profile(artist_name)
        desc = profile["description"]
        self._detail_desc.set_label(desc)
        self._detail_desc.set_visible(bool(desc))

        # Clear previous album sections
        self._pending_detail_albums.clear()
        self._track_rows.clear()
        child = self._albums_container.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._albums_container.remove(child)
            child = nxt

        self._pending_detail_albums = list(albs)
        self._albums_scroll.get_vadjustment().set_value(0.0)
        self._append_artist_albums_page(10)

    def _append_artist_albums_page(self, page_size: int = 10) -> None:
        if not self._pending_detail_albums:
            return
        ren_tok = self._albums_render_token
        cover_sz = _ALBUM_HEADER_COVERS.get(self._zoom_level, 76)
        current = self._player.current_track
        current_id = current.track_id if current is not None else ""
        appended = 0

        while self._pending_detail_albums and appended < page_size:
            album = self._pending_detail_albums.pop(0)
            filtered_tracks = self._filter_album_tracks(album)
            if self._query and not filtered_tracks:
                continue
            appended += 1

            section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, hexpand=True)
            section.add_css_class("artist-album-section")

            # --- Album header: cover + Title + Year/Genre/Duration + Play/Shuffle ---
            alb_header = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=14,
                margin_start=8,
                margin_end=8,
                valign=Gtk.Align.CENTER,
            )

            cover_btn = Gtk.Button(tooltip_text=_("Open album {title}").format(title=album.title))
            cover_btn.add_css_class("flat")
            cover_btn.add_css_class("detail-cover-btn")
            cover_btn.connect("clicked", lambda _b, aid=album.album_id: self.emit("navigate-album", aid))

            cover_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN)
            cover_frame.add_css_class("album-cover-frame")
            cover_frame.set_size_request(cover_sz, cover_sz)
            cover_img = Gtk.Image(pixel_size=cover_sz)
            cover_img.set_from_paintable(
                load_item_cover_async(
                    album,
                    size=cover_sz * 2,
                    on_ready=lambda tex, img=cover_img, t=ren_tok: img.set_from_paintable(tex)
                    if self._albums_render_token == t
                    else None,
                )
            )
            cover_frame.append(cover_img)
            cover_btn.set_child(cover_frame)
            alb_header.append(cover_btn)

            alb_meta_col = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL,
                spacing=2,
                valign=Gtk.Align.CENTER,
                hexpand=True,
            )
            alb_title_row = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=6,
                halign=Gtk.Align.FILL,
                valign=Gtk.Align.CENTER,
                hexpand=True,
            )
            alb_title = Gtk.Label(
                label=album.title,
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                single_line_mode=True,
                width_chars=1,
                hexpand=False,
            )
            alb_title.add_css_class("title-3")
            alb_title_row.append(alb_title)
            alb_title_row.append(ContentRatingBadge(album.content_rating))

            alb_parts: list[str] = []
            if album.is_compilation:
                alb_parts.append(_("Compilation"))
            if album.year > 0:
                alb_parts.append(str(album.year))
            if album.genre:
                alb_parts.append(album.genre)
            if album.has_multiple_discs:
                alb_parts.append(
                    n_("{count} disc", "{count} discs", len(album.disc_numbers)).format(
                        count=len(album.disc_numbers)
                    )
                )
            alb_parts.append(
                n_("{count} track", "{count} tracks", len(album.tracks)).format(
                    count=len(album.tracks)
                )
            )
            alb_parts.append(format_duration(album.total_duration))

            alb_sub = Gtk.Label(
                label=" • ".join(alb_parts),
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                single_line_mode=True,
                width_chars=1,
            )
            alb_sub.add_css_class("caption")
            alb_sub.add_css_class("dim-label")
            alb_meta_col.append(alb_title_row)
            alb_meta_col.append(alb_sub)
            alb_header.append(alb_meta_col)

            alb_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, valign=Gtk.Align.CENTER)
            alb_play_btn = Gtk.Button(
                icon_name="media-playback-start-symbolic",
                tooltip_text=_("Play {title}").format(title=album.title),
            )
            alb_play_btn.add_css_class("flat")
            alb_play_btn.add_css_class("circular")
            alb_play_btn.connect("clicked", lambda _b, a=album: self._play_album(a))

            alb_shuf_btn = Gtk.Button(
                icon_name="media-playlist-shuffle-symbolic",
                tooltip_text=_("Shuffle {title}").format(title=album.title),
            )
            alb_shuf_btn.add_css_class("flat")
            alb_shuf_btn.add_css_class("circular")
            alb_shuf_btn.connect("clicked", lambda _b, a=album: self._player.play_shuffled(a.tracks))

            alb_actions.append(alb_play_btn)
            alb_actions.append(alb_shuf_btn)
            alb_header.append(alb_actions)

            alb_rclick = Gtk.GestureClick.new()
            alb_rclick.set_button(Gdk.BUTTON_SECONDARY)
            alb_rclick.connect(
                "pressed",
                lambda _g, _n, x, y, hdr=alb_header, a=album: self._on_artist_album_right_click(
                    hdr, a, x, y
                ),
            )
            alb_header.add_controller(alb_rclick)

            section.append(alb_header)

            # --- Album's own track list (separated by Disc when album has multiple discs) ---
            disc_groups = (
                [
                    (d, [t for t in trks if t in filtered_tracks])
                    for d, trks in album.tracks_by_disc()
                ]
                if album.has_multiple_discs
                else [(1, filtered_tracks)]
            )

            for disc_num, disc_tracks in disc_groups:
                if not disc_tracks:
                    continue
                if album.has_multiple_discs:
                    disc_lbl = Gtk.Label(label=_("Disc {num}").format(num=disc_num), xalign=0.0)
                    disc_lbl.add_css_class("caption-heading")
                    disc_lbl.add_css_class("dim-label")
                    disc_lbl.add_css_class("disc-section-heading")
                    section.append(disc_lbl)

                track_list = Gtk.ListBox(
                    selection_mode=Gtk.SelectionMode.NONE,
                    activate_on_single_click=False,
                )
                track_list.add_css_class("artist-album-tracks")
                track_list.add_css_class(f"zoom-{self._zoom_level}")
                track_list.connect("row-activated", self._on_album_track_activated, filtered_tracks)

                for track in disc_tracks:
                    trow = Gtk.ListBoxRow()
                    trow.track = track  # type: ignore[attr-defined]
                    trow.add_css_class("artist-track-row")

                    row_box = Gtk.Box(
                        orientation=Gtk.Orientation.HORIZONTAL,
                        spacing=10,
                        valign=Gtk.Align.CENTER,
                    )
                    num_lbl = Gtk.Label(
                        label=f"{track.track_number:02d}",
                        xalign=1.0,
                        width_chars=2,
                    )
                    num_lbl.add_css_class("caption")
                    num_lbl.add_css_class("dim-label")
                    num_lbl.add_css_class("numeric")
                    row_box.append(num_lbl)

                    ind = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
                    ind.set_pixel_size(14)
                    ind.add_css_class("song-playing-indicator")
                    is_cur = track.track_id == current_id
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

                    if album.is_compilation and track.artist != album.artist:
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
                    rclick.connect("pressed", self._on_track_right_click, trow, track)
                    trow.add_controller(rclick)

                    self._track_rows.append((track, ind, t_lbl))
                    track_list.append(trow)

                section.append(track_list)
            self._albums_container.append(section)

    def _filter_album_tracks(self, album: Album) -> list[Track]:
        if not self._query:
            return list(album.tracks)
        q = self._query
        if q in album.title.casefold() or q in album.artist.casefold():
            return list(album.tracks)
        return [t for t in album.tracks if q in t.title.casefold()]

    # ------------------------------------------------------------------
    # Artist Row Right-Click Menu & Editor
    # ------------------------------------------------------------------

    def _on_artist_list_right_click(
        self, _gesture: Gtk.GestureClick, _n_press: int, x: float, y: float
    ) -> None:
        row = self._listbox.get_row_at_y(int(y))
        if row is None:
            return
        name: str = getattr(row, "artist_name", "")
        if not name or name not in self._artist_map:
            return
        self._context_artist = name

        menu = Gio.Menu()
        play_sec = Gio.Menu()
        play_sec.append(_("Play"), "artist-row.play")
        play_sec.append(_("Shuffle"), "artist-row.shuffle")
        menu.append_section(None, play_sec)

        edit_sec = Gio.Menu()
        edit_sec.append(_("Edit Artist…"), "artist-row.edit")
        menu.append_section(None, edit_sec)

        _albs, art_trks = self._artist_map.get(name, ([], []))
        if any(t.uri for t in art_trks):
            danger_sec = Gio.Menu()
            danger_sec.append(_("Remove Artist from Library…"), "artist-row.remove-library")
            menu.append_section(None, danger_sec)

        popup_context_menu(
            anchor_widget=self._listbox,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={"artist-row": self._artist_row_actions},
        )

    def _on_artist_ctx_play(self, *_a: object) -> None:
        _albs, trks = self._artist_map.get(self._context_artist, ([], []))
        if trks:
            self._player.set_shuffle(False)
            self._player.set_queue(trks, start_index=0, autoplay=True)

    def _on_artist_ctx_shuffle(self, *_a: object) -> None:
        _albs, trks = self._artist_map.get(self._context_artist, ([], []))
        if trks:
            self._player.play_shuffled(trks)

    def _on_artist_ctx_edit(self, *_a: object) -> None:
        if self._context_artist:
            self._open_edit_artist_dialog(self._context_artist)

    def _on_artist_ctx_remove_library(self, *_a: object) -> None:
        name = self._context_artist
        if not name:
            return
        _albs, trks = self._artist_map.get(name, ([], []))
        if not trks:
            return
        root = self.get_root()
        if not isinstance(root, Gtk.Window):
            return
        n = len(trks)
        tracks_txt = n_("{count} track", "{count} tracks", n).format(count=n)
        confirm_remove_tracks_dialog(
            parent=root,
            library=self._library,
            player=self._player,
            tracks=list(trks),
            subject_label=_('artist "{name}" ({tracks})').format(
                name=name, tracks=tracks_txt
            ),
            on_toast=lambda msg: self.emit("toast-requested", msg),
        )

    def _on_artist_album_right_click(
        self, widget: Gtk.Widget, album: Album, x: float, y: float
    ) -> None:
        self._context_album = album
        menu = Gio.Menu()
        main_sec = Gio.Menu()
        main_sec.append(_("Play Album"), "artist-alb.play")
        main_sec.append(_("Open Album"), "artist-alb.open")
        menu.append_section(None, main_sec)
        if any(t.uri for t in album.tracks):
            danger_sec = Gio.Menu()
            danger_sec.append(_("Remove Album from Library…"), "artist-alb.remove-library")
            menu.append_section(None, danger_sec)
        popup_context_menu(
            anchor_widget=widget,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={"artist-alb": self._artist_album_actions},
        )

    def _on_artist_alb_ctx_open(self, *_a: object) -> None:
        if self._context_album is not None:
            self.emit("navigate-album", self._context_album.album_id)

    def _on_artist_alb_ctx_play(self, *_a: object) -> None:
        if self._context_album is not None:
            self._play_album(self._context_album)

    def _on_artist_alb_ctx_remove_library(self, *_a: object) -> None:
        alb = self._context_album
        if alb is None or not alb.tracks:
            return
        root = self.get_root()
        if not isinstance(root, Gtk.Window):
            return
        n = len(alb.tracks)
        tracks_txt = n_("{count} track", "{count} tracks", n).format(count=n)
        confirm_remove_tracks_dialog(
            parent=root,
            library=self._library,
            player=self._player,
            tracks=list(alb.tracks),
            subject_label=_('album "{title}" ({tracks})').format(
                title=alb.title, tracks=tracks_txt
            ),
            on_toast=lambda msg: self.emit("toast-requested", msg),
        )

    def _open_edit_artist_dialog(self, artist_name: str) -> None:
        root = self.get_root()
        if not isinstance(root, Gtk.Window):
            return
        albs, _trks = self._artist_map.get(artist_name, ([], []))
        fallback_album = albs[0] if albs else None

        def on_saved(final_name: str) -> None:
            self._selected_artist = final_name
            self.emit("toast-requested", _('Updated artist "{name}"').format(name=final_name))

        dlg = ArtistEditorDialog(
            parent=root,
            artist_name=artist_name,
            fallback_album=fallback_album,
            library=self._library,
            on_saved=on_saved,
        )
        dlg.present(root)

    # ------------------------------------------------------------------
    # Playback & Context Menu handlers
    # ------------------------------------------------------------------

    def _play_album(self, album: Album) -> None:
        if album.tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(album.tracks, start_index=0, autoplay=True)

    def _on_album_track_activated(
        self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow, album_tracks: list[Track]
    ) -> None:
        track: Track | None = getattr(row, "track", None)
        if track is not None:
            self._player.play_track(track, context_tracks=album_tracks)

    def _on_track_right_click(
        self,
        _gesture: Gtk.GestureClick,
        _n_press: int,
        x: float,
        y: float,
        row: Gtk.Widget,
        track: Track,
    ) -> None:
        self._track_menu.popup(row, x, y, track)

    def _on_play_artist(self, _btn: Gtk.Button) -> None:
        if self._selected_artist in self._artist_map:
            _, trks = self._artist_map[self._selected_artist]
            if trks:
                self._player.set_shuffle(False)
                self._player.set_queue(trks, start_index=0, autoplay=True)

    def _on_shuffle_artist(self, _btn: Gtk.Button) -> None:
        if self._selected_artist in self._artist_map:
            _, trks = self._artist_map[self._selected_artist]
            if trks:
                self._player.play_shuffled(trks)

    def _on_player_track_changed(self, _player: PlayerController, track: Track | None) -> None:
        cur_id = track.track_id if track is not None else ""
        for t, ind, lbl in self._track_rows:
            is_cur = t.track_id == cur_id
            ind.set_visible(is_cur)
            if is_cur:
                lbl.add_css_class("is-playing")
            else:
                lbl.remove_css_class("is-playing")

    def _on_track_updated(self, _lib: LibraryManager, _track: Track) -> None:
        self._mark_or_rebuild(keep_artist=self._selected_artist)
