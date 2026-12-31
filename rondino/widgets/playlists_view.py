"""Playlists overview grid and editable playlist detail view."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, Gtk, Pango

from rondino.cover_generator import get_playlist_cover_manager
from rondino.i18n import _, n_
from rondino.library import LibraryManager
from rondino.models import Playlist, format_duration
from rondino.player import PlayerController
from rondino.smart_playlists import SmartPlaylistSpec, summarize_smart_spec
from rondino.widgets.context_menu import popup_context_menu
from rondino.widgets.harmonic_grid import GRID_COVER_SIZES, GRID_ROW_SPACING, HarmonicGrid
from rondino.widgets.songs_view import SongsTable


class PlaylistsOverview(Gtk.Box):
    """Displays all playlists as compact responsive cards with right-click editing."""

    def __init__(
        self,
        library: LibraryManager,
        player: PlayerController,
        on_open_playlist,
        on_create_playlist,
        on_edit_playlist,
        on_delete_playlist,
        on_create_smart_playlist=None,
        on_import_playlist=None,
        zoom_level: str = "medium",
        show_track_covers: bool = True,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)
        self._library = library
        self._player = player
        self._on_open_playlist = on_open_playlist
        self._on_edit_playlist = on_edit_playlist
        self._on_delete_playlist = on_delete_playlist
        self._zoom_level = zoom_level if zoom_level in GRID_COVER_SIZES else "medium"
        self._query = ""
        self._cover_manager = get_playlist_cover_manager()
        self._cover_tokens: dict[str, int] = {}
        self._dirty_cards: bool = False
        self._cards_by_id: dict[
            str,
            tuple[
                Gtk.Box,
                Gtk.Box,
                Gtk.Image,
                Gtk.Label,
                Gtk.Label,
                Playlist,
            ],
        ] = {}
        self._context_playlist: Playlist | None = None

        # Context menu actions for playlist cards
        self._action_group = Gio.SimpleActionGroup()
        play_act = Gio.SimpleAction.new("play", None)
        play_act.connect("activate", lambda *_a: self._ctx_play())
        self._action_group.add_action(play_act)

        play_next_act = Gio.SimpleAction.new("play-next", None)
        play_next_act.connect("activate", lambda *_a: self._ctx_play_next())
        self._action_group.add_action(play_next_act)

        edit_act = Gio.SimpleAction.new("edit", None)
        edit_act.connect("activate", lambda *_a: self._ctx_edit())
        self._action_group.add_action(edit_act)

        del_act = Gio.SimpleAction.new("delete", None)
        del_act.connect("activate", lambda *_a: self._ctx_delete())
        self._action_group.add_action(del_act)

        header = Adw.WrapBox(
            child_spacing=12,
            line_spacing=10,
            align=0.0,
        )
        header.add_css_class("content-view-header")

        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        title_lbl = Gtk.Label(
            label=_("All Playlists"),
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            width_chars=1,
        )
        title_lbl.add_css_class("title-2")
        self._meta_lbl = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            width_chars=1,
        )
        self._meta_lbl.add_css_class("caption")
        self._meta_lbl.add_css_class("dim-label")
        title_col.append(title_lbl)
        title_col.append(self._meta_lbl)
        header.append(title_col)

        btn_row = Adw.WrapBox(
            child_spacing=8,
            line_spacing=6,
            valign=Gtk.Align.CENTER,
        )

        if on_import_playlist is not None:
            import_btn = Gtk.Button(
                icon_name="document-open-symbolic",
                tooltip_text=_("Import Playlist"),
                valign=Gtk.Align.CENTER,
                halign=Gtk.Align.CENTER,
            )
            import_btn.add_css_class("circular")
            import_btn.add_css_class("banner-circle-btn")
            import_btn.connect("clicked", lambda _b: on_import_playlist())
            btn_row.append(import_btn)

        if on_create_smart_playlist is not None:
            smart_btn = Gtk.Button(
                tooltip_text=_("Create an automatic rule-based playlist"),
                valign=Gtk.Align.CENTER,
            )
            smart_btn.add_css_class("pill")
            smart_btn.set_child(
                Adw.ButtonContent(
                    icon_name="emblem-system-symbolic",
                    label=_("New Smart Playlist"),
                )
            )
            smart_btn.connect("clicked", lambda _b: on_create_smart_playlist())
            btn_row.append(smart_btn)

        new_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        new_btn.add_css_class("pill")
        new_btn.add_css_class("suggested-action")
        new_btn.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label=_("New Playlist")))
        new_btn.connect("clicked", lambda _b: on_create_playlist())
        btn_row.append(new_btn)

        header.append(btn_row)

        self.append(header)

        self._grid = HarmonicGrid(
            cover_size=GRID_COVER_SIZES[self._zoom_level],
            row_spacing=GRID_ROW_SPACING[self._zoom_level],
        )

        scrolled = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
        )
        scrolled.set_child(self._grid)
        vp = scrolled.get_child()
        if isinstance(vp, Gtk.Viewport):
            vp.set_scroll_to_focus(False)

        self._content_stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            transition_duration=140,
            hhomogeneous=False,
            vhomogeneous=False,
            vexpand=True,
            hexpand=True,
        )
        self._content_stack.add_named(scrolled, "grid")
        self._content_stack.add_named(
            Adw.StatusPage(
                icon_name="edit-find-symbolic",
                title=_("No playlists found"),
                description=_("Try searching for another name or track."),
            ),
            "empty-search",
        )
        self._content_stack.set_visible_child_name("grid")
        self.append(self._content_stack)

        for playlist in library.playlists:
            self._append_card(playlist)
        self._update_meta()

        self.connect("map", self._on_mapped)
        library.connect("playlist-added", self._on_playlist_added)
        library.connect("playlist-updated", self._on_playlist_updated)
        library.connect("playlist-removed", self._on_playlist_removed)
        library.connect("library-reloaded", self._on_library_reloaded)
        library.connect("track-updated", self._on_track_updated)
        self._cover_manager.connect("accent-changed", self._on_accent_changed)

    def _on_mapped(self, _widget: Gtk.Widget) -> None:
        if self._dirty_cards:
            self._dirty_cards = False
            self._refresh_all_cards()

    def prewarm(self) -> None:
        if self._dirty_cards:
            self._dirty_cards = False
            self._refresh_all_cards()

    def _on_library_reloaded(self, _lib: LibraryManager) -> None:
        for playlist in self._library.playlists:
            if playlist.playlist_id not in self._cards_by_id:
                self._append_card(playlist)
        if self.get_mapped():
            self._refresh_all_cards()
        else:
            self._dirty_cards = True
        self._update_meta()

    def _refresh_all_cards(self) -> None:
        cover_size = GRID_COVER_SIZES[self._zoom_level]
        for _card, _frame, cover_img, name_lbl, sub_lbl, playlist in self._cards_by_id.values():
            name_lbl.set_label(playlist.name)
            count = len(playlist.tracks)
            sub_lbl.set_label(n_("{count} track", "{count} tracks", count).format(count=count))
            self._load_card_cover(playlist, cover_img, cover_size)

    def _load_card_cover(self, playlist: Playlist, cover_img: Gtk.Image, cover_size: int) -> None:
        pid = playlist.playlist_id
        token = self._cover_tokens.get(pid, 0) + 1
        self._cover_tokens[pid] = token

        def _apply(tex) -> None:
            if self._cover_tokens.get(pid) == token:
                cover_img.set_from_paintable(tex)

        self._cover_manager.load_texture_async(playlist, size=cover_size * 2, on_ready=_apply)

    def _refresh_all_covers(self) -> None:
        cover_size = GRID_COVER_SIZES[self._zoom_level]
        for _card, _frame, cover_img, _name, _sub, playlist in self._cards_by_id.values():
            self._load_card_cover(playlist, cover_img, cover_size)

    def _on_accent_changed(self, _mgr) -> None:
        self._refresh_all_covers()

    def _on_track_updated(self, _lib: LibraryManager, track) -> None:
        cover_size = GRID_COVER_SIZES[self._zoom_level]
        for _card, _frame, cover_img, _name, _sub, playlist in self._cards_by_id.values():
            if not playlist.is_favorites and any(
                t.track_id == track.track_id for t in playlist.tracks[:4]
            ):
                self._load_card_cover(playlist, cover_img, cover_size)

    def set_search_query(self, query: str) -> None:
        normalized = query.strip().casefold()
        if normalized == self._query:
            return
        self._query = normalized
        self._apply_filter()

    def set_zoom_level(self, level: str) -> None:
        if level == self._zoom_level or level not in GRID_COVER_SIZES:
            return
        self._zoom_level = level
        cover_size = GRID_COVER_SIZES[level]
        for _card, cover_frame, cover_img, _name, _sub, playlist in self._cards_by_id.values():
            cover_frame.set_size_request(cover_size, cover_size)
            cover_img.set_pixel_size(cover_size)
            self._load_card_cover(playlist, cover_img, cover_size)
        self._grid.set_metrics(cover_size, GRID_ROW_SPACING[level])

    def _update_meta(self) -> None:
        count = len(self._library.playlists)
        self._meta_lbl.set_label(
            n_("{count} playlist", "{count} playlists", count).format(count=count)
        )

    def _append_card(self, playlist: Playlist) -> None:
        cover_size = GRID_COVER_SIZES[self._zoom_level]

        card = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=2,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.START,
            hexpand=False,
            vexpand=False,
        )
        card.add_css_class("album-card")

        overlay = Gtk.Overlay(
            halign=Gtk.Align.CENTER,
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

        cover_img = Gtk.Image(pixel_size=cover_size)
        self._load_card_cover(playlist, cover_img, cover_size)
        cover_frame.append(cover_img)
        overlay.set_child(cover_frame)

        play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text=_("Play {title}").format(title=playlist.name),
            halign=Gtk.Align.END,
            valign=Gtk.Align.END,
        )
        play_btn.add_css_class("album-play-overlay-btn")
        play_btn.connect("clicked", lambda _b, pl=playlist: self._play_playlist(pl))
        overlay.add_overlay(play_btn)

        left_click = Gtk.GestureClick.new()
        left_click.connect(
            "released", lambda _g, _n, _x, _y, pl=playlist: self._on_open_playlist(pl)
        )
        cover_frame.add_controller(left_click)

        right_click = Gtk.GestureClick.new()
        right_click.set_button(Gdk.BUTTON_SECONDARY)
        right_click.connect("pressed", self._on_card_right_click, card, playlist)
        card.add_controller(right_click)

        card.append(overlay)

        name_lbl = Gtk.Label(
            label=playlist.name,
            xalign=0.0,
            halign=Gtk.Align.FILL,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
            hexpand=True,
        )
        name_lbl.add_css_class("album-card-title")
        card.append(name_lbl)

        count = len(playlist.tracks)
        sub_lbl = Gtk.Label(
            label=n_("{count} track", "{count} tracks", count).format(count=count),
            xalign=0.0,
            halign=Gtk.Align.FILL,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
            hexpand=True,
        )
        sub_lbl.add_css_class("caption")
        sub_lbl.add_css_class("dim-label")
        card.append(sub_lbl)

        card.set_visible(self._matches_playlist(playlist))
        self._grid.append(card)
        self._cards_by_id[playlist.playlist_id] = (
            card,
            cover_frame,
            cover_img,
            name_lbl,
            sub_lbl,
            playlist,
        )

    def _on_card_right_click(
        self,
        _gesture: Gtk.GestureClick,
        _n_press: int,
        x: float,
        y: float,
        card: Gtk.Widget,
        playlist: Playlist,
    ) -> None:
        self._context_playlist = playlist

        menu = Gio.Menu()
        main_sec = Gio.Menu()
        if playlist.tracks:
            main_sec.append(_("Play"), "pl-card.play")
            main_sec.append(_("Play Next"), "pl-card.play-next")
        if not playlist.is_favorites:
            edit_lbl = _("Edit Rules…") if playlist.is_smart else _("Edit Playlist…")
            main_sec.append(edit_lbl, "pl-card.edit")
        if main_sec.get_n_items() > 0:
            menu.append_section(None, main_sec)

        if not playlist.is_favorites:
            del_sec = Gio.Menu()
            del_sec.append(_("Delete Playlist"), "pl-card.delete")
            menu.append_section(None, del_sec)

        if menu.get_n_items() == 0:
            return

        popup_context_menu(
            anchor_widget=card,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={"pl-card": self._action_group},
        )

    def _ctx_play(self) -> None:
        if self._context_playlist is not None:
            self._play_playlist(self._context_playlist)

    def _ctx_play_next(self) -> None:
        if self._context_playlist is not None and self._context_playlist.tracks:
            self._player.play_next(self._context_playlist.tracks)

    def _ctx_edit(self) -> None:
        if self._context_playlist is not None:
            self._on_edit_playlist(self._context_playlist)

    def _ctx_delete(self) -> None:
        if self._context_playlist is not None:
            self._on_delete_playlist(self._context_playlist)

    def _on_playlist_added(self, _lib: LibraryManager, playlist: Playlist) -> None:
        self._append_card(playlist)
        self._update_meta()

    def _on_playlist_updated(self, _lib: LibraryManager, playlist: Playlist) -> None:
        entry = self._cards_by_id.get(playlist.playlist_id)
        if entry is None:
            return
        _card, _frame, cover_img, name_lbl, sub_lbl, _pl = entry
        name_lbl.set_label(playlist.name)
        count = len(playlist.tracks)
        sub_lbl.set_label(n_("{count} track", "{count} tracks", count).format(count=count))
        if self.get_mapped():
            cover_size = GRID_COVER_SIZES[self._zoom_level]
            self._load_card_cover(playlist, cover_img, cover_size)
        else:
            self._dirty_cards = True
        self._apply_filter()

    def _on_playlist_removed(self, _lib: LibraryManager, playlist_id: str) -> None:
        entry = self._cards_by_id.pop(playlist_id, None)
        if entry is not None:
            self._grid.remove(entry[0])
            self._update_meta()

    def _matches_playlist(self, pl: Playlist) -> bool:
        if not self._query:
            return True
        q = self._query
        return (
            q in pl.name.casefold()
            or q in pl.description.casefold()
            or any(q in t.title.casefold() or q in t.artist.casefold() for t in pl.tracks)
        )

    def _apply_filter(self) -> None:
        visible_count = 0
        for card, _frame, _img, _name, _sub, pl in self._cards_by_id.values():
            matches = self._matches_playlist(pl)
            card.set_visible(matches)
            if matches:
                visible_count += 1
        self._content_stack.set_visible_child_name(
            "empty-search" if (self._query and visible_count == 0) else "grid"
        )
        self._grid.queue_resize()

    def _play_playlist(self, playlist: Playlist) -> None:
        if playlist.tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(playlist.tracks, start_index=0, autoplay=True)
            self._library.record_recent_playback(playlist=playlist)


class PlaylistDetailView(Gtk.Box):
    """Detail view for a single playlist with inline Edit button & live sync."""

    def __init__(
        self,
        library: LibraryManager,
        player: PlayerController,
        on_edit_playlist,
        on_delete_playlist,
        zoom_level: str = "medium",
        show_track_covers: bool = True,
        sort_mode: str = "playlist-order",
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)
        self._library = library
        self._player = player
        self._on_edit_playlist = on_edit_playlist
        self._on_delete_playlist = on_delete_playlist
        self._zoom_level = zoom_level
        self._playlist: Playlist | None = None
        self._query = ""
        self._cover_manager = get_playlist_cover_manager()
        self._cover_token: int = 0

        banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        banner.add_css_class("detail-banner")

        # Clicking the cover opens the playlist editor (disabled for built-in Favorites)
        self._cover_btn = Gtk.Button(
            tooltip_text=_("Click to edit playlist cover"),
            valign=Gtk.Align.CENTER,
        )
        self._cover_btn.add_css_class("flat")
        self._cover_btn.add_css_class("detail-cover-btn")
        self._cover_btn.connect("clicked", self._on_edit_clicked)

        cover_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        cover_frame.add_css_class("detail-cover-frame")
        cover_frame.set_size_request(172, 172)
        self._cover = Gtk.Image(pixel_size=172)
        cover_frame.append(self._cover)
        self._cover_btn.set_child(cover_frame)
        banner.append(self._cover_btn)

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
        self._title = Gtk.Label(xalign=0.0, ellipsize=Pango.EllipsizeMode.END, width_chars=1)
        self._title.add_css_class("detail-title")

        self._description = Gtk.Label(xalign=0.0, ellipsize=Pango.EllipsizeMode.END, width_chars=1)
        self._description.add_css_class("detail-subtitle-muted")

        self._stats = Gtk.Label(xalign=0.0, ellipsize=Pango.EllipsizeMode.END, width_chars=1)
        self._stats.add_css_class("detail-meta")

        text_top.append(self._title)
        text_top.append(self._description)
        text_top.append(self._stats)

        actions_row = Adw.WrapBox(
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
        self._shuffle_btn.connect("clicked", self._on_shuffle)
        actions_row.append(self._shuffle_btn)

        self._play_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        self._play_btn.add_css_class("pill")
        self._play_btn.add_css_class("suggested-action")
        self._play_btn.set_child(
            Adw.ButtonContent(icon_name="media-playback-start-symbolic", label=_("Play"))
        )
        self._play_btn.connect("clicked", self._on_play)
        actions_row.append(self._play_btn)

        self._edit_btn = Gtk.Button(
            icon_name="document-edit-symbolic",
            tooltip_text=_("Edit Playlist"),
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        self._edit_btn.add_css_class("circular")
        self._edit_btn.add_css_class("banner-circle-btn")
        self._edit_btn.connect("clicked", self._on_edit_clicked)
        actions_row.append(self._edit_btn)

        self._export_btn = Gtk.Button(
            icon_name="document-save-symbolic",
            tooltip_text=_("Export playlist (.m3u8)"),
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        self._export_btn.add_css_class("circular")
        self._export_btn.add_css_class("banner-circle-btn")
        self._export_btn.connect("clicked", self._on_export_m3u)
        actions_row.append(self._export_btn)

        meta_col.set_start_widget(text_top)
        meta_col.set_end_widget(actions_row)
        banner.append(meta_col)
        self.append(banner)

        self._table = SongsTable(
            player=player,
            library=library,
            show_album_column=True,
            show_track_number=False,
            show_covers=show_track_covers,
            zoom_level=zoom_level,
            sort_mode=None if sort_mode == "playlist-order" else sort_mode,
        )
        self._empty = Adw.StatusPage(
            icon_name="folder-music-symbolic",
            title=_("Empty playlist"),
            description=_("Right-click any track to add it here."),
            vexpand=True,
        )

        self._body_stack = Gtk.Stack(
            hhomogeneous=False, vhomogeneous=False, vexpand=True, hexpand=True
        )
        self._body_stack.add_named(self._table, "tracks")
        self._body_stack.add_named(self._empty, "empty")
        self.append(self._body_stack)

        library.connect("playlist-updated", self._on_playlist_updated)
        library.connect("track-updated", self._on_track_updated)
        self._cover_manager.connect("accent-changed", self._on_accent_changed)

    def _load_detail_cover(self, playlist: Playlist) -> None:
        self._cover_token += 1
        token = self._cover_token

        def _apply(tex) -> None:
            if self._cover_token == token:
                self._cover.set_from_paintable(tex)

        self._cover_manager.load_texture_async(playlist, size=344, on_ready=_apply)

    def _on_accent_changed(self, _mgr) -> None:
        if self._playlist is not None:
            self._load_detail_cover(self._playlist)

    def _on_track_updated(self, _lib: LibraryManager, track) -> None:
        if (
            self._playlist is not None
            and not self._playlist.is_favorites
            and any(t.track_id == track.track_id for t in self._playlist.tracks[:4])
        ):
            self._load_detail_cover(self._playlist)

    def show_playlist(self, playlist: Playlist) -> None:
        same_playlist = (
            self._playlist is not None
            and self._playlist.playlist_id == playlist.playlist_id
        )
        self._playlist = playlist
        self._load_detail_cover(playlist)
        self._title.set_label(playlist.name)
        if playlist.description:
            desc_text = playlist.description
        elif playlist.is_smart and isinstance(playlist.smart_spec, SmartPlaylistSpec):
            desc_text = summarize_smart_spec(playlist.smart_spec)
        else:
            desc_text = _("No description")
        self._description.set_label(desc_text)
        self._description.set_visible(True)

        count = len(playlist.tracks)
        dur = format_duration(playlist.total_duration)
        trk_txt = n_("{count} track", "{count} tracks", count).format(count=count)
        self._stats.set_label(f"{trk_txt} • {dur}" if count > 0 else _("0 tracks"))
        self._play_btn.set_sensitive(count > 0)
        self._shuffle_btn.set_sensitive(count > 0)
        editable = not playlist.is_favorites
        self._edit_btn.set_visible(editable)
        self._edit_btn.set_tooltip_text(
            _("Edit Rules") if playlist.is_smart else _("Edit Playlist")
        )
        # Keep sensitive=True so Favorites cover art never renders dimmed/greyed out!
        self._cover_btn.set_can_target(editable)
        self._cover_btn.set_focusable(editable)
        self._cover_btn.set_tooltip_text(
            (
                _("Click to edit smart playlist rules")
                if playlist.is_smart
                else _("Click to edit playlist cover")
            )
            if editable
            else None
        )

        if playlist.is_favorites:
            self._empty.set_icon_name("starred-symbolic")
            self._empty.set_title(_("No favorite tracks"))
            self._empty.set_description(
                _("Star any track to add it to Favorites.")
            )
        elif playlist.is_smart:
            self._empty.set_icon_name("emblem-system-symbolic")
            self._empty.set_title(_("No matching tracks"))
            self._empty.set_description(
                _("Click Edit above to adjust this smart playlist's rules.")
            )
        else:
            self._empty.set_icon_name("folder-music-symbolic")
            self._empty.set_title(_("Empty playlist"))
            self._empty.set_description(
                _("Right-click any track to add it here.")
            )

        self._table.set_context_playlist(playlist)
        self._table.set_tracks(playlist.tracks)
        self._table.set_search_query(self._query)
        if not same_playlist:
            self._table.scroll_to_top()
        self._body_stack.set_visible_child_name("tracks" if count > 0 else "empty")

    @property
    def table(self) -> SongsTable:
        return self._table

    def set_search_query(self, query: str) -> None:
        self._query = query
        self._table.set_search_query(query)

    def set_zoom_level(self, level: str) -> None:
        self._zoom_level = level
        self._table.set_zoom_level(level)

    def set_sort_mode(self, mode: str) -> None:
        self._table.set_sort_mode(None if mode == "playlist-order" else mode)

    def _on_playlist_updated(self, _lib: LibraryManager, playlist: Playlist) -> None:
        if self._playlist is not None and playlist.playlist_id == self._playlist.playlist_id:
            self.show_playlist(playlist)

    def _on_play(self, _btn: Gtk.Button) -> None:
        tracks = self._table.get_visible_tracks()
        if tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(tracks, start_index=0, autoplay=True)
            if self._playlist is not None:
                self._library.record_recent_playback(playlist=self._playlist)

    def _on_shuffle(self, _btn: Gtk.Button) -> None:
        tracks = self._table.get_visible_tracks()
        if tracks:
            self._player.play_shuffled(tracks)
            if self._playlist is not None:
                self._library.record_recent_playback(playlist=self._playlist)

    def _on_edit_clicked(self, _btn: Gtk.Button) -> None:
        if self._playlist is not None and not self._playlist.is_favorites:
            self._on_edit_playlist(self._playlist)

    def _on_export_m3u(self, _btn: Gtk.Button) -> None:
        if self._playlist is None or not self._playlist.tracks:
            return
        from pathlib import Path
        from rondino.m3u import export_m3u8

        parent = self.get_root()
        if not isinstance(parent, Gtk.Window):
            return
        safe_name = "".join(
            c for c in self._playlist.name if c.isalnum() or c in (" ", "-", "_")
        ).strip() or "playlist"
        dlg = Gtk.FileDialog(
            title=_("Export Playlist (.m3u8)"),
            initial_name=f"{safe_name}.m3u8",
        )
        pl = self._playlist

        def _done(source: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                gfile = source.save_finish(res)
            except Exception:
                return
            if gfile is None:
                return
            path_str = gfile.get_path()
            if not path_str:
                return
            try:
                count = export_m3u8(pl, Path(path_str))
                if hasattr(parent, "show_toast"):
                    parent.show_toast(
                        n_(
                            "Exported playlist ({count} track)",
                            "Exported playlist ({count} tracks)",
                            count,
                        ).format(count=count)
                    )
            except Exception:
                if hasattr(parent, "show_toast"):
                    parent.show_toast(_("Could not export playlist"))

        dlg.save(parent, None, _done)

    def _on_delete_clicked(self, _btn: Gtk.Button) -> None:
        if self._playlist is not None and not self._playlist.is_favorites:
            self._on_delete_playlist(self._playlist)
