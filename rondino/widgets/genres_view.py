"""Genres view: two-pane genre directory with per-album grouped track sections."""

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

from rondino.artwork import load_item_cover_async
from rondino.cover_generator import get_playlist_cover_manager
from rondino.i18n import _, n_
from rondino.library import LibraryManager
from rondino.models import Album, Track, format_duration, natural_sort_key
from rondino.player import PlayerController
from rondino.widgets.content_badge import ContentRatingBadge
from rondino.widgets.track_menu import TrackContextMenuController

_GENRE_ALBUM_COVERS: dict[str, int] = {
    "small": 60,
    "medium": 76,
    "large": 96,
}

UNKNOWN_GENRE_LABEL = _("No Genre")


class GenresView(Adw.BreakpointBin):
    """Adaptive two-pane Genres view: collapses cleanly via Adw.BreakpointBin with zero overflow."""

    __gsignals__ = {
        "navigate-album": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "navigate-artist": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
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
        self._selected_genre: str = ""
        self._track_rows: list[tuple[Track, Gtk.Image, Gtk.Label]] = []
        self._genre_map: dict[str, tuple[list[tuple[Album, list[Track]]], list[Track]]] = {}
        self._cover_manager = get_playlist_cover_manager()
        self._detail_cover_token: int = 0
        self._row_cover_tokens: dict[str, int] = {}
        self._list_dirty: bool = True
        self._albums_render_token: int = 0

        self._track_menu = TrackContextMenuController(
            owner=self,
            library=self._library,
            player=self._player,
            action_prefix="genre-track",
            on_toast=lambda msg: self.emit("toast-requested", msg),
            on_create_playlist_with_track=lambda t: self.emit("create-playlist-with-track", t),
            on_navigate_album=lambda aid: self.emit("navigate-album", aid),
            on_navigate_artist=lambda a: self.emit("navigate-artist", a),
        )

        # --- Left pane: Genres list (exact same 295px width as ArtistsView) ---
        left_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)

        left_header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        left_header.add_css_class("content-view-header")
        lbl = Gtk.Label(label=_("Genres"), xalign=0.0)
        lbl.add_css_class("title-2")
        self._genres_meta = Gtk.Label(xalign=0.0)
        self._genres_meta.add_css_class("caption")
        self._genres_meta.add_css_class("dim-label")
        left_header.append(lbl)
        left_header.append(self._genres_meta)
        left_col.append(left_header)

        self._listbox = Gtk.ListBox(
            selection_mode=Gtk.SelectionMode.SINGLE,
            activate_on_single_click=True,
        )
        self._listbox.add_css_class("navigation-sidebar")
        self._listbox.set_filter_func(self._filter_genre_row)
        self._listbox.connect("row-selected", self._on_genre_selected)
        self._listbox.connect("row-activated", self._on_genre_row_activated)

        list_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            propagate_natural_width=False,
            vexpand=True,
        )
        list_scroll.set_child(self._listbox)
        list_vp = list_scroll.get_child()
        if isinstance(list_vp, Gtk.Viewport):
            list_vp.set_scroll_to_focus(False)
        left_col.append(list_scroll)

        # --- Right pane: Compact back bar (when collapsed) + Genre banner + albums ---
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
            Adw.ButtonContent(icon_name="go-previous-symbolic", label=_("Genres"))
        )
        compact_back_btn.connect("clicked", lambda _b: self._nav_split.set_show_content(False))
        self._compact_back_row.append(compact_back_btn)
        right_col.append(self._compact_back_row)

        banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        banner.add_css_class("detail-banner")

        cover_wrap = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        cover_wrap.add_css_class("detail-cover-frame")
        cover_wrap.set_size_request(136, 136)
        self._detail_cover = Gtk.Image(pixel_size=136)
        cover_wrap.append(self._detail_cover)
        banner.append(cover_wrap)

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

        text_top.append(self._detail_name)
        text_top.append(self._detail_meta)

        actions_box = Adw.WrapBox(
            child_spacing=8,
            line_spacing=6,
            margin_bottom=2,
            halign=Gtk.Align.START,
            valign=Gtk.Align.END,
        )
        self._shuffle_btn = Gtk.Button(
            icon_name="media-playlist-shuffle-symbolic",
            tooltip_text=_("Shuffle"),
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        self._shuffle_btn.add_css_class("circular")
        self._shuffle_btn.add_css_class("banner-circle-btn")
        self._shuffle_btn.connect("clicked", self._on_shuffle_genre)
        actions_box.append(self._shuffle_btn)

        self._play_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        self._play_btn.add_css_class("pill")
        self._play_btn.add_css_class("suggested-action")
        self._play_btn.set_child(
            Adw.ButtonContent(icon_name="media-playback-start-symbolic", label=_("Play"))
        )
        self._play_btn.connect("clicked", self._on_play_genre)
        actions_box.append(self._play_btn)

        info_col.set_start_widget(text_top)
        info_col.set_end_widget(actions_box)
        banner.append(info_col)
        right_col.append(banner)

        self._pending_detail_albums: list[tuple[Album, list[Track]]] = []
        self._pending_detail_genre: str = ""
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            propagate_natural_width=False,
            vexpand=True,
            hexpand=True,
        )
        self._albums_scroll = scroll
        scroll.get_vadjustment().connect("value-changed", self._on_albums_scrolled)
        self._albums_container = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=22,
            margin_top=18,
            margin_bottom=112,
            margin_start=12,
            margin_end=12,
            hexpand=True,
        )
        scroll.set_child(self._albums_container)
        albums_vp = scroll.get_child()
        if isinstance(albums_vp, Gtk.Viewport):
            albums_vp.set_scroll_to_focus(False)
        right_col.append(scroll)

        self._nav_split = Adw.NavigationSplitView(
            collapsed=False,
            show_content=False,
            min_sidebar_width=295,
            max_sidebar_width=295,
            sidebar=Adw.NavigationPage.new(left_col, _("Genres")),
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
        self._library.connect("track-updated", lambda _l, _t: self._mark_or_rebuild())
        self._library.connect("library-reloaded", lambda _l: self._mark_or_rebuild())
        self._cover_manager.connect("accent-changed", lambda _m: self._mark_or_rebuild())

    def _on_mapped(self, _widget: Gtk.Widget) -> None:
        if self._list_dirty:
            self._rebuild_genres_list(self._selected_genre)

    def _mark_or_rebuild(self) -> None:
        if self.get_mapped():
            self._rebuild_genres_list(self._selected_genre)
        else:
            self._list_dirty = True

    def _load_genre_cover(self, genre_name: str, target_img: Gtk.Image, size: int, is_detail: bool = False) -> None:
        if is_detail:
            self._detail_cover_token += 1
            token = self._detail_cover_token

            def _apply_detail(tex) -> None:
                if self._detail_cover_token == token:
                    target_img.set_from_paintable(tex)

            self._cover_manager.load_genre_texture_async(genre_name, size=size, on_ready=_apply_detail)
            return

        token = self._row_cover_tokens.get(genre_name, 0) + 1
        self._row_cover_tokens[genre_name] = token

        def _apply_row(tex) -> None:
            if self._row_cover_tokens.get(genre_name) == token:
                target_img.set_from_paintable(tex)

        self._cover_manager.load_genre_texture_async(genre_name, size=size, on_ready=_apply_row)

    def _rebuild_genres_list(self, keep_genre: str = "") -> None:
        self._list_dirty = False
        child = self._listbox.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._listbox.remove(child)
            child = nxt

        albums_by_id = {a.album_id: a for a in self._library.albums}
        by_genre_album: dict[str, dict[str, list[Track]]] = defaultdict(lambda: defaultdict(list))
        unknown_label = _("No Genre")

        for track in self._library.tracks:
            gname = track.genre.strip() or unknown_label
            by_genre_album[gname][track.album_id].append(track)

        self._genre_map.clear()
        for gname, alb_dict in by_genre_album.items():
            alb_pairs: list[tuple[Album, list[Track]]] = []
            for aid, trks in alb_dict.items():
                alb = albums_by_id.get(aid)
                if alb is None:
                    continue
                trks_sorted = sorted(
                    trks,
                    key=lambda t: (max(1, t.disc_number), t.track_number, natural_sort_key(t.title)),
                )
                alb_pairs.append((alb, trks_sorted))
            alb_pairs.sort(key=lambda pair: natural_sort_key(pair[0].title))
            all_trks = [t for _alb, ts in alb_pairs for t in ts]
            if all_trks:
                self._genre_map[gname] = (alb_pairs, all_trks)

        def _name_key(n: str) -> tuple[int, tuple]:
            # Always place "No Genre" neatly at the end in A-Z order
            return (1 if n == unknown_label else 0, natural_sort_key(n))

        names = list(self._genre_map.keys())
        if self._sort_mode == "name-desc":
            sorted_names = sorted(names, key=natural_sort_key, reverse=True)
        elif self._sort_mode == "albums-desc":
            sorted_names = sorted(names, key=lambda n: (-len(self._genre_map[n][0]), _name_key(n)))
        elif self._sort_mode == "tracks-desc":
            sorted_names = sorted(names, key=lambda n: (-len(self._genre_map[n][1]), _name_key(n)))
        else:
            sorted_names = sorted(names, key=_name_key)

        self._genres_meta.set_label(
            n_("{count} genre", "{count} genres", len(sorted_names)).format(
                count=len(sorted_names)
            )
        )

        target_row: Gtk.ListBoxRow | None = None
        for gname in sorted_names:
            alb_pairs, gtracks = self._genre_map[gname]
            row = Gtk.ListBoxRow()
            row.genre_name = gname  # type: ignore[attr-defined]

            box = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=10,
                margin_top=5,
                margin_bottom=5,
            )
            thumb_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
            thumb_frame.add_css_class("track-row-cover")
            thumb_frame.set_size_request(38, 38)
            pic = Gtk.Image(pixel_size=38)
            self._load_genre_cover(gname, pic, size=76, is_detail=False)
            thumb_frame.append(pic)
            box.append(thumb_frame)

            text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True)
            name_lbl = Gtk.Label(
                label=gname,
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                single_line_mode=True,
                width_chars=1,
            )
            alb_txt = n_("{count} album", "{count} albums", len(alb_pairs)).format(
                count=len(alb_pairs)
            )
            trk_txt = n_("{count} track", "{count} tracks", len(gtracks)).format(
                count=len(gtracks)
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
            self._listbox.append(row)

            if keep_genre and gname == keep_genre:
                target_row = row

        if target_row is None:
            target_row = self._listbox.get_row_at_index(0)
        if target_row is not None:
            self._listbox.select_row(target_row)
            self._play_btn.set_sensitive(True)
            self._shuffle_btn.set_sensitive(True)
        else:
            self._selected_genre = ""
            self._detail_name.set_label(_("No genres"))
            self._detail_meta.set_label(_("Add music to your library to browse genres."))
            self._play_btn.set_sensitive(False)
            self._shuffle_btn.set_sensitive(False)
            self._clear_albums_container()

    def _clear_albums_container(self) -> None:
        self._pending_detail_albums.clear()
        self._pending_detail_genre = ""
        self._track_rows.clear()
        child = self._albums_container.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._albums_container.remove(child)
            child = nxt

    def release_offscreen_widgets(self) -> None:
        """Drop offscreen genre list rows and album detail widgets when hidden."""
        if self.get_mapped():
            return
        self._albums_render_token += 1
        self._clear_albums_container()
        self._detail_cover.set_from_paintable(None)
        child = self._listbox.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._listbox.remove(child)
            child = nxt
        self._list_dirty = True

    def _on_albums_scrolled(self, adj: Gtk.Adjustment) -> None:
        if not self._pending_detail_albums:
            return
        if (adj.get_value() + adj.get_page_size()) >= (adj.get_upper() - 480.0):
            self._append_genre_albums_page(10)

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

    def _on_genre_row_activated(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        if self._collapsed and row is not None:
            self._nav_split.set_show_content(True)

    def set_sort_mode(self, mode: str) -> None:
        if mode == self._sort_mode:
            return
        self._sort_mode = mode
        self._mark_or_rebuild()

    def set_zoom_level(self, level: str) -> None:
        if level == self._zoom_level or level not in _GENRE_ALBUM_COVERS:
            return
        self._zoom_level = level
        if self._selected_genre:
            self._render_genre_albums(self._selected_genre)

    def set_search_query(self, query: str) -> None:
        normalized = query.strip().casefold()
        if normalized == self._query:
            return
        self._query = normalized
        if self._list_dirty:
            return
        self._listbox.invalidate_filter()
        if self._selected_genre:
            self._render_genre_albums(self._selected_genre)

    def _filter_genre_row(self, row: Gtk.ListBoxRow) -> bool:
        if not self._query:
            return True
        gname: str = getattr(row, "genre_name", "")
        alb_pairs, trks = self._genre_map.get(gname, ([], []))
        q = self._query
        return (
            q in gname.casefold()
            or any(q in a.title.casefold() or q in a.artist.casefold() for a, _ in alb_pairs)
            or any(q in t.title.casefold() or q in t.artist.casefold() for t in trks)
        )

    def select_genre(self, genre_name: str) -> bool:
        """Select a genre row by exact name (or compound genre token fallback) and show its albums."""
        if self._list_dirty:
            self._rebuild_genres_list(genre_name)
        target_cf = genre_name.strip().casefold()
        if not target_cf:
            return False

        # Pass 1: exact case-insensitive match
        fallback_row: Gtk.ListBoxRow | None = None
        row = self._listbox.get_first_child()
        while row is not None:
            gname: str = getattr(row, "genre_name", "")
            g_cf = gname.casefold()
            if g_cf == target_cf:
                self._listbox.select_row(row)
                if self._collapsed:
                    self._nav_split.set_show_content(True)
                return True
            if fallback_row is None:
                tokens = [
                    chunk.strip()
                    for chunk in g_cf.replace("/", ";").replace(",", ";").split(";")
                    if chunk.strip()
                ]
                if target_cf in tokens:
                    fallback_row = row
            row = row.get_next_sibling()

        # Pass 2: compound genre token fallback
        if fallback_row is not None:
            self._listbox.select_row(fallback_row)
            if self._collapsed:
                self._nav_split.set_show_content(True)
            return True
        return False

    def _on_genre_selected(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is None:
            return
        gname: str = getattr(row, "genre_name", "")
        if not gname or gname not in self._genre_map:
            return
        self._selected_genre = gname
        self._render_genre_albums(gname)

    def _render_genre_albums(self, genre_name: str) -> None:
        alb_pairs, trks = self._genre_map.get(genre_name, ([], []))
        if not alb_pairs:
            return

        self._load_genre_cover(genre_name, self._detail_cover, size=272, is_detail=True)
        self._detail_name.set_label(genre_name)
        total_secs = sum(t.duration for t in trks)
        alb_txt = n_("{count} album", "{count} albums", len(alb_pairs)).format(count=len(alb_pairs))
        trk_txt = n_("{count} track", "{count} tracks", len(trks)).format(count=len(trks))
        self._detail_meta.set_label(
            f"{alb_txt} • {trk_txt} • {format_duration(total_secs)}"
        )

        self._clear_albums_container()
        self._albums_render_token += 1
        self._pending_detail_genre = genre_name
        self._pending_detail_albums = list(alb_pairs)
        self._albums_scroll.get_vadjustment().set_value(0.0)
        self._append_genre_albums_page(10)

    def _append_genre_albums_page(self, page_size: int = 10) -> None:
        if not self._pending_detail_albums:
            return
        genre_name = self._pending_detail_genre
        ren_tok = self._albums_render_token
        cover_sz = _GENRE_ALBUM_COVERS.get(self._zoom_level, 76)
        current = self._player.current_track
        current_id = current.track_id if current is not None else ""
        q = self._query
        appended = 0

        while self._pending_detail_albums and appended < page_size:
            album, alb_tracks = self._pending_detail_albums.pop(0)
            visible_tracks = (
                alb_tracks
                if (not q or q in genre_name.casefold() or q in album.title.casefold() or q in album.artist.casefold())
                else [t for t in alb_tracks if q in t.title.casefold() or q in t.artist.casefold()]
            )
            if not visible_tracks:
                continue
            appended += 1

            section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, hexpand=True)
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

            alb_meta_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER, hexpand=True)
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

            parts = [album.artist]
            if album.year > 0:
                parts.append(str(album.year))
            parts.append(
                n_("{count} track", "{count} tracks", len(visible_tracks)).format(
                    count=len(visible_tracks)
                )
            )
            alb_sub = Gtk.Label(
                label=" • ".join(parts),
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
            play_btn = Gtk.Button(
                icon_name="media-playback-start-symbolic",
                tooltip_text=_("Play {title}").format(title=album.title),
            )
            play_btn.add_css_class("flat")
            play_btn.add_css_class("circular")
            play_btn.connect("clicked", lambda _b, ts=visible_tracks: self._play_tracks(ts))
            shuf_btn = Gtk.Button(
                icon_name="media-playlist-shuffle-symbolic",
                tooltip_text=_("Shuffle {title}").format(title=album.title),
            )
            shuf_btn.add_css_class("flat")
            shuf_btn.add_css_class("circular")
            shuf_btn.connect("clicked", lambda _b, ts=visible_tracks: self._player.play_shuffled(ts))
            alb_actions.append(play_btn)
            alb_actions.append(shuf_btn)
            alb_header.append(alb_actions)

            section.append(alb_header)

            track_list = Gtk.ListBox(
                selection_mode=Gtk.SelectionMode.NONE,
                activate_on_single_click=False,
            )
            track_list.add_css_class("artist-album-tracks")
            track_list.add_css_class(f"zoom-{self._zoom_level}")
            track_list.connect("row-activated", self._on_track_activated, visible_tracks)

            for track in visible_tracks:
                trow = Gtk.ListBoxRow()
                trow.track = track  # type: ignore[attr-defined]
                trow.add_css_class("artist-track-row")

                row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, valign=Gtk.Align.CENTER)
                num_lbl = Gtk.Label(label=f"{track.track_number:02d}", xalign=1.0, width_chars=2)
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

    # ------------------------------------------------------------------
    # Playback & Context Menu handlers
    # ------------------------------------------------------------------

    def _play_tracks(self, tracks: list[Track]) -> None:
        if tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(tracks, start_index=0, autoplay=True)

    def _on_play_genre(self, _btn: Gtk.Button) -> None:
        _, trks = self._genre_map.get(self._selected_genre, ([], []))
        self._play_tracks(trks)

    def _on_shuffle_genre(self, _btn: Gtk.Button) -> None:
        _, trks = self._genre_map.get(self._selected_genre, ([], []))
        if trks:
            self._player.play_shuffled(trks)

    def _on_track_activated(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow, context: list[Track]) -> None:
        track: Track | None = getattr(row, "track", None)
        if track is not None:
            self._player.play_track(track, context_tracks=context)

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

    def _on_player_track_changed(self, _player: PlayerController, current: Track | None) -> None:
        cur_id = current.track_id if current is not None else ""
        for track, ind, lbl in self._track_rows:
            is_cur = track.track_id == cur_id
            ind.set_visible(is_cur)
            if is_cur:
                lbl.add_css_class("is-playing")
            else:
                lbl.remove_css_class("is-playing")
