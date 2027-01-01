"""Composers view: two-pane composer directory with per-album grouped track sections."""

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
from rondino.i18n import _, n_
from rondino.library import LibraryManager
from rondino.models import Album, Track, format_duration, natural_sort_key
from rondino.player import PlayerController
from rondino.widgets.content_badge import ContentRatingBadge
from rondino.widgets.track_menu import TrackContextMenuController

_COMPOSER_ALBUM_COVERS: dict[str, int] = {
    "small": 60,
    "medium": 76,
    "large": 96,
}

UNKNOWN_COMPOSER_LABEL = _("No Composer")


def _unknown_composer_label() -> str:
    return _("No Composer")


def _normalize_composer(raw: str) -> str:
    clean = (raw or "").strip()
    return clean if clean else _unknown_composer_label()


class ComposersView(Adw.BreakpointBin):
    """Two-pane Composers view matching Artists & Genres visual structure."""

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
        self._selected_composer: str = ""
        self._track_rows: list[tuple[Track, Gtk.Image, Gtk.Label]] = []
        self._composer_map: dict[str, tuple[list[tuple[Album, list[Track]]], list[Track]]] = {}
        self._sorted_composer_names: list[str] = []
        self._composer_rows_by_name: dict[str, Gtk.ListBoxRow] = {}
        self._pending_composer_names: list[str] = []
        self._pending_composer_cursor: int = 0
        self._list_render_token: int = 0
        self._list_dirty: bool = True
        self._albums_render_token: int = 0
        self._pending_detail_albums: list[tuple[Album, list[Track]]] = []
        self._detail_all_tracks: list[Track] = []

        self._track_menu = TrackContextMenuController(
            owner=self,
            library=self._library,
            player=self._player,
            action_prefix="composer-track",
            on_toast=lambda msg: self.emit("toast-requested", msg),
            on_create_playlist_with_track=lambda t: self.emit("create-playlist-with-track", t),
            on_navigate_album=lambda aid: self.emit("navigate-album", aid),
            on_navigate_artist=lambda a: self.emit("navigate-artist", a),
        )

        # --- Left pane: Composers list ---
        left_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)

        left_header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        left_header.add_css_class("content-view-header")
        lbl = Gtk.Label(label=_("Composers"), xalign=0.0)
        lbl.add_css_class("title-2")
        self._composers_meta = Gtk.Label(xalign=0.0)
        self._composers_meta.add_css_class("caption")
        self._composers_meta.add_css_class("dim-label")
        left_header.append(lbl)
        left_header.append(self._composers_meta)
        left_col.append(left_header)

        self._listbox = Gtk.ListBox(
            selection_mode=Gtk.SelectionMode.SINGLE,
            activate_on_single_click=True,
        )
        self._listbox.add_css_class("navigation-sidebar")
        self._listbox.set_filter_func(self._filter_composer_row)
        self._listbox.connect("row-selected", self._on_composer_selected)
        self._listbox.connect("row-activated", self._on_composer_row_activated)

        list_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            propagate_natural_width=False,
            vexpand=True,
        )
        list_scroll.set_child(self._listbox)
        list_scroll.get_vadjustment().connect("value-changed", self._on_composer_list_scrolled)
        list_vp = list_scroll.get_child()
        if isinstance(list_vp, Gtk.Viewport):
            list_vp.set_scroll_to_focus(False)
        left_col.append(list_scroll)

        # --- Right pane: Compact back bar + Composer banner + grouped albums ---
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
            Adw.ButtonContent(icon_name="go-previous-symbolic", label=_("Composers"))
        )
        compact_back_btn.connect("clicked", lambda _b: self._nav_split.set_show_content(False))
        self._compact_back_row.append(compact_back_btn)
        right_col.append(self._compact_back_row)

        banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        banner.add_css_class("detail-banner")

        self._detail_avatar = Adw.Avatar(size=108, show_initials=True)
        self._detail_avatar.set_valign(Gtk.Align.CENTER)
        banner.append(self._detail_avatar)

        info_col = Gtk.CenterBox(
            orientation=Gtk.Orientation.VERTICAL,
            valign=Gtk.Align.FILL,
            hexpand=True,
        )
        text_top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self._detail_name = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        self._detail_name.add_css_class("title-1")

        self._detail_meta = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        self._detail_meta.add_css_class("detail-meta")
        text_top.append(self._detail_name)
        text_top.append(self._detail_meta)

        actions_box = Adw.WrapBox(
            child_spacing=8,
            line_spacing=8,
            margin_top=14,
        )
        self._shuffle_btn = Gtk.Button(
            icon_name="media-playlist-shuffle-symbolic",
            tooltip_text=_("Shuffle"),
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        self._shuffle_btn.add_css_class("circular")
        self._shuffle_btn.add_css_class("banner-circle-btn")
        self._shuffle_btn.connect("clicked", self._on_shuffle_composer)
        actions_box.append(self._shuffle_btn)

        self._play_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        self._play_btn.add_css_class("pill")
        self._play_btn.add_css_class("suggested-action")
        self._play_btn.set_child(
            Adw.ButtonContent(icon_name="media-playback-start-symbolic", label=_("Play"))
        )
        self._play_btn.connect("clicked", self._on_play_composer)
        actions_box.append(self._play_btn)

        info_col.set_start_widget(text_top)
        info_col.set_end_widget(actions_box)
        banner.append(info_col)
        right_col.append(banner)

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
            sidebar=Adw.NavigationPage.new(left_col, _("Composers")),
            content=Adw.NavigationPage.new(right_col, _("Details")),
            vexpand=True,
            hexpand=True,
        )
        self._nav_split.add_css_class("rondino-inner-split")
        self.set_child(self._nav_split)

        bp_collapse = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 690sp"))
        bp_collapse.add_setter(self, "collapsed", True)
        self.add_breakpoint(bp_collapse)

        self.connect("map", self._on_mapped)
        self._player.connect("track-changed", self._on_player_track_changed)
        self._library.connect("track-updated", lambda _l, _t: self._mark_or_rebuild())
        self._library.connect("library-reloaded", lambda _l: self._mark_or_rebuild())

    def _on_mapped(self, _widget: Gtk.Widget) -> None:
        if self._list_dirty:
            self._rebuild_composers_list(self._selected_composer)

    def _mark_or_rebuild(self) -> None:
        if self.get_mapped():
            self._rebuild_composers_list(self._selected_composer)
        else:
            self._list_dirty = True

    @GObject.Property(type=bool, default=False)
    def collapsed(self) -> bool:
        return self._collapsed

    @collapsed.setter
    def collapsed(self, value: bool) -> None:
        flag = bool(value)
        if flag == self._collapsed:
            return
        self._collapsed = flag
        self._nav_split.set_collapsed(flag)
        self._compact_back_row.set_visible(flag)

    def set_zoom_level(self, level: str) -> None:
        if level == self._zoom_level or level not in _COMPOSER_ALBUM_COVERS:
            return
        self._zoom_level = level
        if self.get_mapped():
            self._rebuild_composers_list(self._selected_composer)
        else:
            self._list_dirty = True

    def set_sort_mode(self, mode: str) -> None:
        if mode == self._sort_mode:
            return
        self._sort_mode = mode
        if self.get_mapped():
            self._rebuild_composers_list(self._selected_composer)
        else:
            self._list_dirty = True

    def set_search_query(self, query: str) -> None:
        normalized = query.strip().casefold()
        if normalized == self._query:
            return
        self._query = normalized
        if self._list_dirty:
            return
        visible_names = (
            [c for c in self._sorted_composer_names if self._matches_composer_query(c)]
            if self._query
            else self._sorted_composer_names
        )
        self._populate_composer_rows(visible_names, keep_composer=self._selected_composer)

    def _matches_composer_query(self, name: str) -> bool:
        if not self._query:
            return True
        if self._query in name.casefold():
            return True
        _, trks = self._composer_map.get(name, ([], []))
        return any(
            self._query in t.title.casefold()
            or self._query in t.artist.casefold()
            or self._query in t.album.casefold()
            for t in trks
        )

    def _filter_composer_row(self, row: Gtk.ListBoxRow) -> bool:
        if not self._query:
            return True
        name: str = getattr(row, "composer_name", "")
        return self._matches_composer_query(name)

    def _build_composer_row(self, cname: str, avatar_size: int) -> Gtk.ListBoxRow:
        albs, trks = self._composer_map[cname]
        row = Gtk.ListBoxRow()
        row.composer_name = cname  # type: ignore[attr-defined]

        box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            margin_top=5,
            margin_bottom=5,
            margin_start=6,
            margin_end=6,
        )
        avatar = Adw.Avatar(size=avatar_size, text=cname, show_initials=True)
        if cname == _unknown_composer_label():
            avatar.set_icon_name("document-edit-symbolic")
            avatar.set_show_initials(False)
        box.append(avatar)

        text_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=1,
            valign=Gtk.Align.CENTER,
            hexpand=True,
        )
        name_lbl = Gtk.Label(
            label=cname,
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        name_lbl.add_css_class("track-row-title")

        ac = len(albs)
        tc = len(trks)
        alb_txt = n_("{count} album", "{count} albums", ac).format(count=ac)
        trk_txt = n_("{count} track", "{count} tracks", tc).format(count=tc)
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

    def _populate_composer_rows(self, names: list[str], keep_composer: str = "") -> None:
        self._list_render_token += 1
        token = self._list_render_token
        self._composer_rows_by_name.clear()
        self._pending_composer_names = names
        self._pending_composer_cursor = 0

        child = self._listbox.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._listbox.remove(child)
            child = nxt

        if not names:
            self._selected_composer = ""
            self._detail_name.set_label(_("No composers"))
            self._detail_meta.set_label("")
            self._clear_albums_container()
            return

        avatar_size = {"small": 28, "medium": 36, "large": 44}.get(self._zoom_level, 36)
        self._list_avatar_size = avatar_size
        initial_count = 36
        if keep_composer:
            try:
                keep_idx = names.index(keep_composer)
                if keep_idx < 160:
                    initial_count = max(initial_count, keep_idx + 1)
            except ValueError:
                keep_idx = -1
        else:
            keep_idx = -1

        self._append_composer_rows_slice(min(len(names), initial_count), avatar_size)

        target = self._composer_rows_by_name.get(keep_composer) if keep_composer else None
        if target is None and keep_idx >= initial_count:
            self._append_composer_rows_slice(keep_idx + 1, avatar_size)
            target = self._composer_rows_by_name.get(keep_composer)
        if target is None:
            target = self._listbox.get_row_at_index(0)
        if target is not None:
            self._listbox.select_row(target)

    def _on_composer_list_scrolled(self, adj: Gtk.Adjustment) -> None:
        if self._pending_composer_cursor >= len(self._pending_composer_names):
            return
        if (adj.get_value() + adj.get_page_size()) >= (adj.get_upper() - 360.0):
            self._append_composer_rows_slice(
                self._pending_composer_cursor + 36,
                getattr(self, "_list_avatar_size", 36),
            )

    def _append_composer_rows_slice(self, end_idx: int, avatar_size: int) -> None:
        end_idx = min(end_idx, len(self._pending_composer_names))
        while self._pending_composer_cursor < end_idx:
            cname = self._pending_composer_names[self._pending_composer_cursor]
            self._pending_composer_cursor += 1
            row = self._build_composer_row(cname, avatar_size)
            self._composer_rows_by_name[cname] = row
            self._listbox.append(row)

    def _stream_composer_rows_batch(self, token: int, avatar_size: int) -> bool:
        if token != self._list_render_token:
            return False
        self._append_composer_rows_slice(self._pending_composer_cursor + 48, avatar_size)
        return self._pending_composer_cursor < len(self._pending_composer_names)

    def _rebuild_composers_list(self, keep_composer: str = "") -> None:
        self._list_dirty = False

        tracks_by_comp: dict[str, list[Track]] = defaultdict(list)
        for trk in self._library.tracks:
            tracks_by_comp[_normalize_composer(trk.composer)].append(trk)

        self._composer_map.clear()
        for cname, trks in tracks_by_comp.items():
            by_alb: dict[str, list[Track]] = defaultdict(list)
            for t in trks:
                by_alb[t.album_id].append(t)
            grouped: list[tuple[Album, list[Track]]] = []
            for aid, alb_trks in by_alb.items():
                alb = self._library.get_album(aid)
                if alb is None:
                    continue
                ordered = sorted(
                    alb_trks,
                    key=lambda t: (max(1, t.disc_number), t.track_number, natural_sort_key(t.title)),
                )
                grouped.append((alb, ordered))
            grouped.sort(key=lambda pair: natural_sort_key(pair[0].title))
            flat = [t for _, ts in grouped for t in ts]
            self._composer_map[cname] = (grouped, flat)

        unknown_label = _unknown_composer_label()
        names = list(self._composer_map.keys())
        if self._sort_mode == "name-desc":
            named = [c for c in names if c != unknown_label]
            named.sort(key=natural_sort_key, reverse=True)
            names = named + ([unknown_label] if unknown_label in self._composer_map else [])
        elif self._sort_mode == "albums-desc":
            names.sort(
                key=lambda c: (
                    c == unknown_label,
                    -len(self._composer_map[c][0]),
                    natural_sort_key(c),
                )
            )
        elif self._sort_mode == "tracks-desc":
            names.sort(
                key=lambda c: (
                    c == unknown_label,
                    -len(self._composer_map[c][1]),
                    natural_sort_key(c),
                )
            )
        else:
            names.sort(key=lambda c: (c == unknown_label, natural_sort_key(c)))

        self._sorted_composer_names = names
        real_count = sum(1 for c in names if c != unknown_label)
        self._composers_meta.set_label(
            n_("{count} composer", "{count} composers", real_count).format(count=real_count)
        )

        visible_names = (
            [c for c in names if self._matches_composer_query(c)] if self._query else names
        )
        self._populate_composer_rows(visible_names, keep_composer=keep_composer)

    def _on_composer_selected(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is None:
            return
        cname: str = getattr(row, "composer_name", "")
        if not cname or cname not in self._composer_map:
            return
        self._selected_composer = cname
        albs, trks = self._composer_map[cname]

        self._detail_avatar.set_text(cname)
        if cname == _unknown_composer_label():
            self._detail_avatar.set_icon_name("document-edit-symbolic")
            self._detail_avatar.set_show_initials(False)
        else:
            self._detail_avatar.set_icon_name(None)
            self._detail_avatar.set_show_initials(True)

        self._detail_name.set_label(cname)
        ac = len(albs)
        tc = len(trks)
        total_dur = format_duration(sum(t.duration for t in trks))
        alb_txt = n_("{count} album", "{count} albums", ac).format(count=ac)
        trk_txt = n_("{count} track", "{count} tracks", tc).format(count=tc)
        self._detail_meta.set_label(f"{alb_txt} • {trk_txt} • {total_dur}")
        self._render_composer_albums(albs, trks)

    def _on_composer_row_activated(self, _lb: Gtk.ListBox, _row: Gtk.ListBoxRow) -> None:
        if self._collapsed:
            self._nav_split.set_show_content(True)

    def _clear_albums_container(self) -> None:
        self._pending_detail_albums.clear()
        self._detail_all_tracks = []
        self._track_rows.clear()
        child = self._albums_container.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._albums_container.remove(child)
            child = nxt

    def release_offscreen_widgets(self) -> None:
        """Drop offscreen composer rows and album detail widgets when hidden."""
        if self.get_mapped():
            return
        self._list_render_token += 1
        self._albums_render_token += 1
        self._pending_composer_names.clear()
        self._composer_rows_by_name.clear()
        self._clear_albums_container()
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
            self._append_composer_albums_page(10)

    def _render_composer_albums(
        self, grouped: list[tuple[Album, list[Track]]], all_tracks: list[Track]
    ) -> None:
        self._clear_albums_container()
        self._albums_render_token += 1
        self._pending_detail_albums = list(grouped)
        self._detail_all_tracks = all_tracks
        self._albums_scroll.get_vadjustment().set_value(0.0)
        self._append_composer_albums_page(10)

    def _append_composer_albums_page(self, page_size: int = 10) -> None:
        if not self._pending_detail_albums:
            return
        chunk = self._pending_detail_albums[:page_size]
        del self._pending_detail_albums[:page_size]
        render_token = self._albums_render_token
        all_tracks = self._detail_all_tracks
        cover_sz = _COMPOSER_ALBUM_COVERS.get(self._zoom_level, 76)
        cur = self._player.current_track
        cur_id = cur.track_id if cur is not None else ""

        for alb, tracks in chunk:
            section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, hexpand=True)

            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, hexpand=True)
            cov_btn = Gtk.Button(tooltip_text=_("Open album {title}").format(title=alb.title))
            cov_btn.add_css_class("flat")
            cov_btn.add_css_class("detail-cover-btn")
            cov_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN)
            cov_frame.add_css_class("album-cover-frame")
            cov_frame.set_size_request(cover_sz, cover_sz)
            cov_img = Gtk.Image(pixel_size=cover_sz)
            cov_frame.append(cov_img)
            cov_btn.set_child(cov_frame)
            cov_btn.connect("clicked", lambda _b, aid=alb.album_id: self.emit("navigate-album", aid))

            def _apply_cov(tex, img=cov_img, tok=render_token) -> None:
                if self._albums_render_token == tok:
                    img.set_from_paintable(tex)

            cov_img.set_from_paintable(
                load_item_cover_async(alb, size=cover_sz * 2, on_ready=_apply_cov)
            )
            hdr.append(cov_btn)

            meta = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL,
                spacing=2,
                valign=Gtk.Align.CENTER,
                hexpand=True,
            )
            title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            alb_lbl = Gtk.Label(
                label=alb.title,
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                single_line_mode=True,
                width_chars=1,
            )
            alb_lbl.add_css_class("title-3")
            title_row.append(alb_lbl)
            title_row.append(ContentRatingBadge(alb.content_rating))
            meta.append(title_row)

            parts = [alb.artist]
            if alb.year > 0:
                parts.append(str(alb.year))
            parts.append(
                n_("{count} track", "{count} tracks", len(tracks)).format(count=len(tracks))
            )
            sub_lbl = Gtk.Label(
                label=" • ".join(parts),
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                single_line_mode=True,
                width_chars=1,
            )
            sub_lbl.add_css_class("caption")
            sub_lbl.add_css_class("dim-label")
            meta.append(sub_lbl)
            hdr.append(meta)

            play_alb_btn = Gtk.Button(
                icon_name="media-playback-start-symbolic",
                tooltip_text=_("Play album"),
                valign=Gtk.Align.CENTER,
            )
            play_alb_btn.add_css_class("flat")
            play_alb_btn.add_css_class("circular")
            play_alb_btn.connect(
                "clicked",
                lambda _b, trks=tracks: (
                    self._player.set_shuffle(False),
                    self._player.set_queue(trks, start_index=0, autoplay=True),
                ),
            )
            hdr.append(play_alb_btn)
            section.append(hdr)

            lb = Gtk.ListBox(
                selection_mode=Gtk.SelectionMode.NONE,
                activate_on_single_click=False,
            )
            lb.add_css_class("artist-album-tracks")
            lb.add_css_class(f"zoom-{self._zoom_level}")
            lb.connect("row-activated", self._on_track_activated, all_tracks)

            for track in tracks:
                trow = Gtk.ListBoxRow()
                trow.add_css_class("artist-track-row")
                trow.track = track  # type: ignore[attr-defined]

                rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, hexpand=True)
                num_lbl = Gtk.Label(label=f"{track.track_number:02d}", width_chars=3, xalign=1.0)
                num_lbl.add_css_class("caption")
                num_lbl.add_css_class("dim-label")
                num_lbl.add_css_class("numeric")
                rbox.append(num_lbl)

                ind = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
                ind.set_pixel_size(14)
                ind.add_css_class("song-playing-indicator")
                is_cur = track.track_id == cur_id
                ind.set_visible(is_cur)
                rbox.append(ind)

                t_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, hexpand=True)
                t_lbl = Gtk.Label(
                    label=track.title,
                    xalign=0.0,
                    ellipsize=Pango.EllipsizeMode.END,
                    single_line_mode=True,
                    width_chars=1,
                )
                t_lbl.add_css_class("track-row-title")
                if is_cur:
                    t_lbl.add_css_class("is-playing")
                t_row.append(t_lbl)
                t_row.append(ContentRatingBadge(track.content_rating))
                rbox.append(t_row)

                dur_lbl = Gtk.Label(label=track.duration_str, xalign=1.0, width_chars=5)
                dur_lbl.add_css_class("caption")
                dur_lbl.add_css_class("dim-label")
                dur_lbl.add_css_class("numeric")
                rbox.append(dur_lbl)
                trow.set_child(rbox)

                rclick = Gtk.GestureClick.new()
                rclick.set_button(Gdk.BUTTON_SECONDARY)
                rclick.connect(
                    "pressed",
                    lambda _g, _n, x, y, w=trow, t=track: self._track_menu.popup(w, x, y, t),
                )
                trow.add_controller(rclick)

                self._track_rows.append((track, ind, t_lbl))
                lb.append(trow)

            section.append(lb)
            self._albums_container.append(section)

    def _on_track_activated(
        self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow, context: list[Track]
    ) -> None:
        track: Track | None = getattr(row, "track", None)
        if track is not None:
            self._player.play_track(track, context_tracks=context)

    def _on_play_composer(self, _btn: Gtk.Button) -> None:
        _, trks = self._composer_map.get(self._selected_composer, ([], []))
        if trks:
            self._player.set_shuffle(False)
            self._player.set_queue(trks, start_index=0, autoplay=True)

    def _on_shuffle_composer(self, _btn: Gtk.Button) -> None:
        _, trks = self._composer_map.get(self._selected_composer, ([], []))
        if trks:
            self._player.play_shuffled(trks)

    def _on_player_track_changed(self, _player: PlayerController, current: Track | None) -> None:
        cur_id = current.track_id if current is not None else ""
        for track, ind, lbl in self._track_rows:
            is_cur = track.track_id == cur_id
            ind.set_visible(is_cur)
            if is_cur:
                lbl.add_css_class("is-playing")
            else:
                lbl.remove_css_class("is-playing")
