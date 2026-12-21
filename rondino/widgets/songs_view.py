"""Nautilus-style Gtk.ColumnView track list with 3 icon sizes, stars, and Apple Music context menu."""

from __future__ import annotations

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
from rondino.library import LibraryManager
from rondino.models import Playlist, Track, format_duration, natural_sort_key
from rondino.player import PlayerController
from rondino.widgets.content_badge import ContentRatingBadge
from rondino.widgets.context_menu import popup_context_menu
from rondino.widgets.track_info_dialog import TrackInfoDialog

# Nautilus-style 3 discrete icon sizes (pixels) for list rows
LIST_ICON_SIZES: dict[str, int] = {
    "small": 24,
    "medium": 34,
    "large": 48,
}


def _cmp_str(a: str, b: str) -> int:
    ka, kb = natural_sort_key(a), natural_sort_key(b)
    return -1 if ka < kb else (1 if ka > kb else 0)


def _cmp_int(a: int, b: int) -> int:
    return -1 if a < b else (1 if a > b else 0)


class SongsTable(Adw.BreakpointBin):
    """Nautilus-style borderless floating-row Gtk.ColumnView with responsive track-title priority."""

    __gsignals__ = {
        "navigate-album": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "navigate-artist": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "toast-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "create-playlist-with-track": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    def __init__(
        self,
        player: PlayerController,
        library: LibraryManager,
        show_album_column: bool = True,
        show_track_number: bool = False,
        show_covers: bool = True,
        zoom_level: str = "medium",
        sort_mode: str | None = None,
    ) -> None:
        super().__init__(
            width_request=260,
            height_request=180,
            vexpand=True,
            hexpand=True,
        )
        self._player = player
        self._library = library
        self._show_album = show_album_column
        self._show_track_number = show_track_number
        self._show_covers = show_covers
        self._zoom_level = zoom_level
        self._sort_mode: str | None = sort_mode
        self._compact_tier: int = 0
        self._context_playlist: Playlist | None = None
        self._context_track: Track | None = None
        self._query = ""
        self._bound_title_cells: dict[
            Gtk.ListItem,
            tuple[
                Gtk.ListItem,
                Track,
                Gtk.Box,
                Gtk.Image,
                Gtk.Label,
                Gtk.Image,
                Gtk.Label,
                ContentRatingBadge,
            ],
        ] = {}
        self._bound_text_cells: dict[Gtk.ListItem, tuple[Track, str, Gtk.Label]] = {}
        self._bound_duration_cells: dict[Gtk.ListItem, tuple[Track, Gtk.Label]] = {}

        # Context menu action group (attached directly to the window-rooted popover)
        self._action_group = Gio.SimpleActionGroup()

        for name, cb in (
            ("play", self._on_ctx_play),
            ("play-next", self._on_ctx_play_next),
            ("play-later", self._on_ctx_play_later),
            ("toggle-favorite", self._on_ctx_toggle_favorite),
            ("new-playlist-with-track", self._on_ctx_new_playlist_with_track),
            ("remove-from-playlist", self._on_ctx_remove_from_playlist),
            ("go-album", self._on_ctx_go_album),
            ("go-artist", self._on_ctx_go_artist),
            ("show-info", self._on_ctx_show_info),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self._action_group.add_action(act)

        add_pl_act = Gio.SimpleAction.new("add-to-playlist", GLib.VariantType.new("s"))
        add_pl_act.connect("activate", self._on_ctx_add_to_playlist)
        self._action_group.add_action(add_pl_act)

        self._store = Gio.ListStore(item_type=Track)
        self._filter = Gtk.CustomFilter.new(self._filter_func, None)
        self._filter_model = Gtk.FilterListModel(model=self._store, filter=self._filter)

        # Clean Nautilus-style ColumnView: NO hard row/column separator lines & NO header bar
        self._column_view = Gtk.ColumnView(
            show_row_separators=False,
            show_column_separators=False,
            single_click_activate=False,
            vexpand=True,
            hexpand=True,
        )
        self._column_view.add_css_class("nautilus-track-view")
        self._apply_zoom_class()
        self._apply_covers_class()

        # Hide the internal column header bar (sorting is controlled via the hamburger menu)
        header_row = self._column_view.get_first_child()
        if header_row is not None and header_row.get_css_name() == "header":
            header_row.set_visible(False)

        self._sorter = (
            Gtk.CustomSorter.new(self._compare_tracks, None)
            if self._sort_mode is not None
            else None
        )
        self._sort_model = Gtk.SortListModel(
            model=self._filter_model,
            sorter=self._sorter,
        )
        self._selection = Gtk.SingleSelection(
            model=self._sort_model,
            autoselect=False,
            can_unselect=True,
        )
        self._column_view.set_model(self._selection)
        self._column_view.connect("activate", self._on_row_activated)

        # Columns: [Cover/Number + Title], Artist, [Album], Duration
        # Secondary columns gracefully shrink/hide on narrow widths to maximize Title space.
        self._title_col = self._add_title_column()
        self._artist_col = self._add_text_column("Artista", "artist", width=150)
        self._album_col: Gtk.ColumnViewColumn | None = (
            self._add_text_column("Álbum", "album", width=165)
            if show_album_column
            else None
        )
        self._duration_col = self._add_duration_column()

        self._scrolled = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            propagate_natural_width=False,
            vexpand=True,
            hexpand=True,
        )
        self._scrolled.set_child(self._column_view)

        self._empty_status = Adw.StatusPage(
            icon_name="edit-find-symbolic",
            title="Nenhuma música encontrada",
            description="Tente buscar por outro título, artista ou álbum.",
            vexpand=True,
        )

        self._stack = Gtk.Stack(vexpand=True, hexpand=True)
        self._stack.add_named(self._scrolled, "table")
        self._stack.add_named(self._empty_status, "empty")
        self._stack.set_visible_child_name("table")
        self.set_child(self._stack)

        # Progressive column shedding so track titles always get maximum room when narrowing:
        #   <= 740sp: hide Album, tighten Artist & Duration
        #   <= 560sp: also hide Artist (Title + Duration only)
        #   <= 390sp: also hide Duration (100% Title)
        for max_w, tier in ((740, 1), (560, 2), (390, 3)):
            bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(f"max-width: {max_w}sp"))
            bp.add_setter(self, "compact-tier", tier)
            self.add_breakpoint(bp)

        self._filter_model.connect("items-changed", lambda *_args: self._sync_empty_state())
        self._player.connect("track-changed", self._on_player_track_changed)
        self._library.connect("track-updated", self._on_library_track_updated)

    @GObject.Property(type=int, default=0)
    def compact_tier(self) -> int:
        return self._compact_tier

    @compact_tier.setter
    def compact_tier(self, tier: int) -> None:
        if tier == self._compact_tier:
            return
        self._compact_tier = tier
        self._apply_column_layout()

    def _apply_column_layout(self) -> None:
        tier = self._compact_tier
        if self._album_col is not None:
            self._album_col.set_visible(tier == 0)

        if tier == 0:
            self._artist_col.set_visible(True)
            self._artist_col.set_fixed_width(150)
            self._duration_col.set_visible(True)
            self._duration_col.set_fixed_width(76)
        elif tier == 1:
            self._artist_col.set_visible(True)
            self._artist_col.set_fixed_width(120)
            self._duration_col.set_visible(True)
            self._duration_col.set_fixed_width(70)
        elif tier == 2:
            self._artist_col.set_visible(False)
            self._duration_col.set_visible(True)
            self._duration_col.set_fixed_width(66)
        else:
            self._artist_col.set_visible(False)
            self._duration_col.set_visible(False)

    def set_context_playlist(self, playlist: Playlist | None) -> None:
        self._context_playlist = playlist

    def set_sort_mode(self, mode: str | None) -> None:
        normalized = None if mode in (None, "", "playlist-order") else mode
        if normalized == self._sort_mode:
            return
        self._sort_mode = normalized
        if normalized is None:
            self._sorter = None
            self._sort_model.set_sorter(None)
        else:
            if self._sorter is None:
                self._sorter = Gtk.CustomSorter.new(self._compare_tracks, None)
                self._sort_model.set_sorter(self._sorter)
            else:
                self._sorter.changed(Gtk.SorterChange.DIFFERENT)

    def _track_sort_key(self, track: Track) -> tuple:
        mode = self._sort_mode or "title-asc"
        if mode == "recent":
            return (-track.added_order, natural_sort_key(track.title))
        if mode == "artist":
            return (
                natural_sort_key(track.artist),
                natural_sort_key(track.album),
                track.track_number,
                natural_sort_key(track.title),
            )
        if mode == "album":
            return (
                natural_sort_key(track.album),
                track.track_number,
                natural_sort_key(track.title),
            )
        if mode == "duration":
            return (track.duration, natural_sort_key(track.title))
        return (natural_sort_key(track.title), natural_sort_key(track.artist))

    def _compare_tracks(self, a: Track, b: Track, _user_data: object) -> int:
        ka, kb = self._track_sort_key(a), self._track_sort_key(b)
        res = -1 if ka < kb else (1 if ka > kb else 0)
        return -res if self._sort_mode == "title-desc" else res

    def set_show_covers(self, show: bool) -> None:
        flag = bool(show)
        if flag == self._show_covers:
            return
        self._show_covers = flag
        self._apply_covers_class()
        size = LIST_ICON_SIZES.get(self._zoom_level, LIST_ICON_SIZES["medium"])
        for (
            item,
            track,
            cover_frame,
            cover_img,
            num_lbl,
            _ind,
            label,
            _badge,
        ) in self._bound_title_cells.values():
            self._sync_title_cell_visual(item, track, cover_frame, cover_img, num_lbl, label, size)

    def _apply_covers_class(self) -> None:
        if self._show_covers:
            self._column_view.remove_css_class("no-covers")
        else:
            self._column_view.add_css_class("no-covers")

    def set_zoom_level(self, level: str) -> None:
        if level == self._zoom_level or level not in LIST_ICON_SIZES:
            return
        self._zoom_level = level
        self._apply_zoom_class()
        size = LIST_ICON_SIZES[level]
        for (
            item,
            track,
            cover_frame,
            cover_img,
            _num_lbl,
            _ind,
            _lbl,
            _badge,
        ) in self._bound_title_cells.values():
            cover_frame.set_size_request(size, size)
            cover_img.set_pixel_size(size)
            if self._show_covers:
                self._apply_cell_cover_async(item, track, cover_img, size)

    def _apply_zoom_class(self) -> None:
        for cls in ("zoom-small", "zoom-medium", "zoom-large"):
            self._column_view.remove_css_class(cls)
        self._column_view.add_css_class(f"zoom-{self._zoom_level}")

    def scroll_to_top(self) -> None:
        self._scrolled.get_vadjustment().set_value(0.0)

    def set_tracks(self, tracks: list[Track]) -> None:
        new_tracks = list(tracks)
        cur_n = self._store.get_n_items()
        if cur_n == len(new_tracks) and all(
            self._store.get_item(i) is new_tracks[i] for i in range(cur_n)
        ):
            self._sync_empty_state()
            return
        self._store.splice(0, cur_n, new_tracks)
        self._sync_empty_state()

    def set_search_query(self, query: str) -> None:
        normalized = query.strip().casefold()
        if normalized == self._query:
            return
        self._query = normalized
        self._filter.changed(Gtk.FilterChange.DIFFERENT)
        self._sync_empty_state()

    def get_visible_tracks(self) -> list[Track]:
        n = self._sort_model.get_n_items()
        return [self._sort_model.get_item(i) for i in range(n)]

    # ------------------------------------------------------------------
    # Right-click context menu (full Apple Music options, unclipped)
    # ------------------------------------------------------------------

    def _attach_row_context_gesture(self, widget: Gtk.Widget, item: Gtk.ListItem) -> None:
        gesture = Gtk.GestureClick.new()
        gesture.set_button(Gdk.BUTTON_SECONDARY)
        gesture.connect("pressed", self._on_cell_right_click, widget, item)
        widget.add_controller(gesture)

    def _on_cell_right_click(
        self,
        _gesture: Gtk.GestureClick,
        _n_press: int,
        x: float,
        y: float,
        widget: Gtk.Widget,
        item: Gtk.ListItem,
    ) -> None:
        track: Track | None = item.get_item()
        if track is None:
            return
        self._context_track = track

        menu = Gio.Menu()

        # Section 1: Queue actions (double-click plays directly, so no redundant 'Reproduzir')
        play_sec = Gio.Menu()
        play_sec.append("Reproduzir a Seguir", "track.play-next")
        play_sec.append("Reproduzir por Último", "track.play-later")
        menu.append_section(None, play_sec)

        # Section 2: Favorites & Playlists
        lib_sec = Gio.Menu()
        fav_label = (
            "Remover dos Favoritos" if track.is_favorite else "Adicionar aos Favoritos"
        )
        lib_sec.append(fav_label, "track.toggle-favorite")

        pl_submenu = Gio.Menu()
        new_pl_sec = Gio.Menu()
        new_pl_sec.append("Nova Playlist…", "track.new-playlist-with-track")
        pl_submenu.append_section(None, new_pl_sec)

        user_playlists = [
            pl
            for pl in self._library.get_user_playlists()
            if self._context_playlist is None
            or pl.playlist_id != self._context_playlist.playlist_id
        ]
        if user_playlists:
            existing_sec = Gio.Menu()
            for pl in user_playlists:
                item_menu = Gio.MenuItem.new(pl.name, "track.add-to-playlist")
                item_menu.set_action_and_target_value(
                    "track.add-to-playlist", GLib.Variant.new_string(pl.playlist_id)
                )
                existing_sec.append_item(item_menu)
            pl_submenu.append_section(None, existing_sec)

        lib_sec.append_submenu("Adicionar à Playlist", pl_submenu)

        if (
            self._context_playlist is not None
            and not self._context_playlist.is_favorites
            and not self._context_playlist.is_smart
        ):
            lib_sec.append("Remover desta Playlist", "track.remove-from-playlist")
        menu.append_section(None, lib_sec)

        # Section 3: Navigation & Track Info
        nav_sec = Gio.Menu()
        nav_sec.append("Ir para o Álbum", "track.go-album")
        nav_sec.append("Ir para o Artista", "track.go-artist")
        nav_sec.append("Informações da Faixa…", "track.show-info")
        menu.append_section(None, nav_sec)

        popup_context_menu(
            anchor_widget=widget,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={"track": self._action_group},
        )

    # ------------------------------------------------------------------
    # Column builders
    # ------------------------------------------------------------------

    def _add_title_column(self) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_title_cell)
        factory.connect("bind", self._bind_title_cell)
        factory.connect("unbind", self._unbind_title_cell)

        col = Gtk.ColumnViewColumn(title="Título", factory=factory)
        col.set_expand(True)
        col.set_resizable(True)
        col.set_sorter(Gtk.CustomSorter.new(lambda a, b, _: _cmp_str(a.title, b.title), None))
        self._column_view.append_column(col)
        return col

    def _setup_title_cell(self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            valign=Gtk.Align.FILL,
            halign=Gtk.Align.FILL,
            vexpand=True,
            hexpand=True,
        )
        box.add_css_class("track-cell-hit")

        cover_frame = Gtk.Box(
            overflow=Gtk.Overflow.HIDDEN,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
            margin_start=6,
        )
        cover_frame.add_css_class("track-row-cover")
        cover_img = Gtk.Image()
        cover_frame.append(cover_img)
        box.append(cover_frame)

        num_lbl = Gtk.Label(
            xalign=1.0,
            width_chars=3,
            valign=Gtk.Align.CENTER,
            margin_start=4,
            visible=False,
        )
        num_lbl.add_css_class("caption")
        num_lbl.add_css_class("dim-label")
        num_lbl.add_css_class("numeric")
        box.append(num_lbl)

        indicator = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
        indicator.set_pixel_size(14)
        indicator.add_css_class("song-playing-indicator")
        indicator.set_visible(False)
        indicator.set_valign(Gtk.Align.CENTER)
        box.append(indicator)

        title_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=6,
            hexpand=True,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.CENTER,
            margin_end=6,
        )

        label = Gtk.Label(
            xalign=0.0,
            hexpand=False,
            width_chars=1,
            valign=Gtk.Align.CENTER,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
        )
        label.add_css_class("track-row-title")
        title_row.append(label)

        badge = ContentRatingBadge()
        title_row.append(badge)
        box.append(title_row)

        box._RondinoParts = (cover_frame, cover_img, num_lbl, indicator, label, badge)  # type: ignore[attr-defined]
        box._RondinoPosHandler = 0  # type: ignore[attr-defined]
        box._RondinoCoverToken = 0  # type: ignore[attr-defined]
        self._attach_row_context_gesture(box, item)
        item.set_child(box)

    def _apply_cell_cover_async(
        self,
        item: Gtk.ListItem,
        track: Track,
        cover_img: Gtk.Image,
        size: int,
    ) -> None:
        box = item.get_child()
        if box is None:
            return
        token = getattr(box, "_RondinoCoverToken", 0) + 1
        box._RondinoCoverToken = token  # type: ignore[attr-defined]

        def _on_ready(tex, b=box, img=cover_img, tok=token) -> None:
            if getattr(b, "_RondinoCoverToken", 0) == tok:
                img.set_from_paintable(tex)

        initial = load_item_cover_async(track, size=size * 2, on_ready=_on_ready)
        cover_img.set_from_paintable(initial)

    def _format_row_number(self, item: Gtk.ListItem, track: Track) -> str:
        if self._show_track_number:
            return f"{track.track_number:02d}"
        pos = item.get_position()
        if pos == Gtk.INVALID_LIST_POSITION:
            return ""
        return f"{pos + 1:02d}"

    def _sync_title_cell_visual(
        self,
        item: Gtk.ListItem,
        track: Track,
        cover_frame: Gtk.Box,
        cover_img: Gtk.Image,
        num_lbl: Gtk.Label,
        label: Gtk.Label,
        size: int,
    ) -> None:
        if self._show_covers:
            num_lbl.set_visible(False)
            cover_frame.set_visible(True)
            cover_frame.set_size_request(size, size)
            cover_img.set_pixel_size(size)
            self._apply_cell_cover_async(item, track, cover_img, size)
            title_text = (
                f"{track.track_number:02d}. {track.title}"
                if self._show_track_number
                else track.title
            )
        else:
            cover_frame.set_visible(False)
            num_lbl.set_label(self._format_row_number(item, track))
            num_lbl.set_visible(True)
            title_text = track.title
        label.set_label(title_text)

    def _bind_title_cell(self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        track: Track = item.get_item()
        box: Gtk.Box = item.get_child()
        cover_frame, cover_img, num_lbl, indicator, label, badge = box._RondinoParts  # type: ignore[attr-defined]

        size = LIST_ICON_SIZES.get(self._zoom_level, LIST_ICON_SIZES["medium"])
        self._sync_title_cell_visual(item, track, cover_frame, cover_img, num_lbl, label, size)
        badge.set_rating(track.content_rating)

        if not self._show_track_number:
            def _on_pos_changed(li: Gtk.ListItem, _pspec: object) -> None:
                if not self._show_covers:
                    num_lbl.set_label(self._format_row_number(li, track))

            box._RondinoPosHandler = item.connect("notify::position", _on_pos_changed)  # type: ignore[attr-defined]

        self._apply_playing_style(track, indicator, label)
        self._bound_title_cells[item] = (
            item,
            track,
            cover_frame,
            cover_img,
            num_lbl,
            indicator,
            label,
            badge,
        )

    def _unbind_title_cell(self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        box: Gtk.Box | None = item.get_child()
        if box is not None:
            box._RondinoCoverToken = getattr(box, "_RondinoCoverToken", 0) + 1  # type: ignore[attr-defined]
            handler_id = getattr(box, "_RondinoPosHandler", 0)
            if handler_id:
                item.disconnect(handler_id)
                box._RondinoPosHandler = 0  # type: ignore[attr-defined]
        self._bound_title_cells.pop(item, None)

    def _add_text_column(self, title: str, attr: str, width: int = 150) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_text_cell)
        factory.connect("bind", lambda _f, item: self._bind_text_cell(item, attr))
        factory.connect("unbind", self._unbind_text_cell)

        col = Gtk.ColumnViewColumn(title=title, factory=factory)
        col.set_fixed_width(width)
        col.set_resizable(True)
        col.set_sorter(
            Gtk.CustomSorter.new(
                lambda a, b, _: _cmp_str(getattr(a, attr), getattr(b, attr)), None
            )
        )
        self._column_view.append_column(col)
        return col

    def _setup_text_cell(self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            valign=Gtk.Align.FILL,
            halign=Gtk.Align.FILL,
            vexpand=True,
            hexpand=True,
        )
        box.add_css_class("track-cell-hit")
        label = Gtk.Label(
            xalign=0.0,
            hexpand=True,
            width_chars=1,
            valign=Gtk.Align.CENTER,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            margin_start=6,
            margin_end=6,
        )
        label.add_css_class("caption")
        label.add_css_class("dim-label")
        box.append(label)
        box._RondinoLabel = label  # type: ignore[attr-defined]
        self._attach_row_context_gesture(box, item)
        item.set_child(box)

    def _bind_text_cell(self, item: Gtk.ListItem, attr: str) -> None:
        track: Track = item.get_item()
        box: Gtk.Box = item.get_child()
        label: Gtk.Label = box._RondinoLabel  # type: ignore[attr-defined]
        label.set_label(getattr(track, attr))
        self._bound_text_cells[item] = (track, attr, label)

    def _unbind_text_cell(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        self._bound_text_cells.pop(item, None)

    def _add_duration_column(self) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_duration_cell)
        factory.connect("bind", self._bind_duration_cell)
        factory.connect("unbind", self._unbind_duration_cell)

        col = Gtk.ColumnViewColumn(title="Duração", factory=factory)
        col.set_fixed_width(76)
        col.set_resizable(False)
        col.set_sorter(
            Gtk.CustomSorter.new(lambda a, b, _: _cmp_int(a.duration, b.duration), None)
        )
        self._column_view.append_column(col)
        return col

    def _setup_duration_cell(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            valign=Gtk.Align.FILL,
            halign=Gtk.Align.FILL,
            vexpand=True,
            hexpand=True,
        )
        box.add_css_class("track-cell-hit")
        label = Gtk.Label(
            xalign=1.0,
            hexpand=True,
            valign=Gtk.Align.CENTER,
            margin_start=4,
            margin_end=14,
        )
        label.add_css_class("caption")
        label.add_css_class("numeric")
        label.add_css_class("dim-label")
        box.append(label)
        box._RondinoLabel = label  # type: ignore[attr-defined]
        self._attach_row_context_gesture(box, item)
        item.set_child(box)

    def _bind_duration_cell(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        track: Track = item.get_item()
        box: Gtk.Box = item.get_child()
        label: Gtk.Label = box._RondinoLabel  # type: ignore[attr-defined]
        label.set_label(track.duration_str)
        self._bound_duration_cells[item] = (track, label)

    def _unbind_duration_cell(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        self._bound_duration_cells.pop(item, None)

    # ------------------------------------------------------------------
    # Context menu action handlers
    # ------------------------------------------------------------------

    def _on_ctx_play(self, *_args: object) -> None:
        if self._context_track is not None:
            self._player.play_track(self._context_track, context_tracks=self.get_visible_tracks())

    def _on_ctx_play_next(self, *_args: object) -> None:
        if self._context_track is not None:
            self._player.play_next([self._context_track])
            self.emit("toast-requested", f'"{self._context_track.title}" tocará a seguir')

    def _on_ctx_play_later(self, *_args: object) -> None:
        if self._context_track is not None:
            self._player.play_later([self._context_track])
            self.emit("toast-requested", f'"{self._context_track.title}" adicionada ao final da fila')

    def _on_ctx_toggle_favorite(self, *_args: object) -> None:
        if self._context_track is not None:
            now_fav = self._library.toggle_favorite(self._context_track)
            self.emit(
                "toast-requested",
                "Adicionada aos Favoritos" if now_fav else "Removida dos Favoritos",
            )

    def _on_ctx_new_playlist_with_track(self, *_args: object) -> None:
        if self._context_track is not None:
            self.emit("create-playlist-with-track", self._context_track)

    def _on_ctx_add_to_playlist(self, _action: Gio.SimpleAction, param: GLib.Variant) -> None:
        if self._context_track is None:
            return
        pl = self._library.get_playlist(param.get_string())
        if pl is not None:
            added = self._library.add_track_to_playlist(self._context_track, pl)
            msg = (
                f'Adicionada a "{pl.name}"'
                if added
                else f'Já está em "{pl.name}"'
            )
            self.emit("toast-requested", msg)

    def _on_ctx_remove_from_playlist(self, *_args: object) -> None:
        if self._context_track is not None and self._context_playlist is not None:
            self._library.remove_track_from_playlist(self._context_track, self._context_playlist)
            self.emit("toast-requested", f'Removida de "{self._context_playlist.name}"')

    def _on_ctx_go_album(self, *_args: object) -> None:
        if self._context_track is not None and self._context_track.album_id:
            self.emit("navigate-album", self._context_track.album_id)

    def _on_ctx_go_artist(self, *_args: object) -> None:
        if self._context_track is not None and self._context_track.artist:
            self.emit("navigate-artist", self._context_track.artist)

    def _on_ctx_show_info(self, *_args: object) -> None:
        if self._context_track is None:
            return
        root = self.get_root()
        if isinstance(root, Gtk.Window):
            dlg = TrackInfoDialog(
                parent=root,
                track=self._context_track,
                library=self._library,
                on_saved=lambda t: self.emit(
                    "toast-requested", f'"{t.title}" atualizada'
                ),
            )
            dlg.present(root)

    def _on_library_track_updated(self, _lib: LibraryManager, updated: Track) -> None:
        size = LIST_ICON_SIZES.get(self._zoom_level, LIST_ICON_SIZES["medium"])
        for (
            item,
            track,
            cover_frame,
            cover_img,
            num_lbl,
            indicator,
            label,
            badge,
        ) in self._bound_title_cells.values():
            if track.track_id == updated.track_id:
                self._sync_title_cell_visual(
                    item, updated, cover_frame, cover_img, num_lbl, label, size
                )
                badge.set_rating(updated.content_rating)
                self._apply_playing_style(updated, indicator, label)

        for track, attr, label in self._bound_text_cells.values():
            if track.track_id == updated.track_id:
                label.set_label(getattr(updated, attr))

        for track, label in self._bound_duration_cells.values():
            if track.track_id == updated.track_id:
                label.set_label(updated.duration_str)

        if self._sorter is not None:
            self._sorter.changed(Gtk.SorterChange.DIFFERENT)
        if self._query:
            self._filter.changed(Gtk.FilterChange.DIFFERENT)

    # ------------------------------------------------------------------
    # Filtering, activation, and state sync
    # ------------------------------------------------------------------

    def _filter_func(self, track: Track, _user_data: object) -> bool:
        if not self._query:
            return True
        q = self._query
        return (
            q in track.title.casefold()
            or q in track.artist.casefold()
            or q in track.album.casefold()
            or q in track.genre.casefold()
        )

    def _sync_empty_state(self) -> None:
        total = self._store.get_n_items()
        visible = self._filter_model.get_n_items()
        if total == 0:
            self._empty_status.set_icon_name("folder-music-symbolic")
            self._empty_status.set_title("Nenhuma música na biblioteca")
            if not self._library.music_dirs:
                desc = "Nenhuma pasta de música selecionada. Adicione pastas em Configurações."
            else:
                desc = (
                    f"Adicione arquivos de áudio em {self._library.music_dir} "
                    "ou gerencie suas pastas em Configurações."
                )
            self._empty_status.set_description(desc)
            self._stack.set_visible_child_name("empty")
        elif visible == 0:
            self._empty_status.set_icon_name("edit-find-symbolic")
            self._empty_status.set_title("Nenhuma música encontrada")
            self._empty_status.set_description("Tente buscar por outro título, artista ou álbum.")
            self._stack.set_visible_child_name("empty")
        else:
            self._stack.set_visible_child_name("table")

    def _on_row_activated(self, _view: Gtk.ColumnView, position: int) -> None:
        track = self._sort_model.get_item(position)
        if track is None:
            return
        self._player.play_track(track, context_tracks=self.get_visible_tracks())

    def _apply_playing_style(
        self, track: Track, indicator: Gtk.Image, label: Gtk.Label
    ) -> None:
        current = self._player.current_track
        is_current = current is not None and current.track_id == track.track_id
        indicator.set_visible(is_current)
        if is_current:
            label.add_css_class("is-playing")
        else:
            label.remove_css_class("is-playing")

    def _on_player_track_changed(self, _player: PlayerController, _track: Track | None) -> None:
        for (
            _item,
            track,
            _cf,
            _ci,
            _num,
            indicator,
            label,
            _badge,
        ) in self._bound_title_cells.values():
            self._apply_playing_style(track, indicator, label)


class SongsView(Gtk.Box):
    """Full 'Músicas' page with summary header and Nautilus-style SongsTable."""

    def __init__(
        self,
        library: LibraryManager,
        player: PlayerController,
        zoom_level: str = "medium",
        sort_mode: str = "title-asc",
        show_covers: bool = True,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)
        self._library = library
        self._player = player

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        header.add_css_class("content-view-header")

        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        title_label = Gtk.Label(
            label="Músicas",
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            width_chars=1,
        )
        title_label.add_css_class("title-2")

        self._meta_label = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            width_chars=1,
        )
        self._meta_label.add_css_class("caption")
        self._meta_label.add_css_class("dim-label")
        title_col.append(title_label)
        title_col.append(self._meta_label)
        header.append(title_col)

        actions_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            valign=Gtk.Align.CENTER,
        )

        self._shuffle_btn = Gtk.Button()
        self._shuffle_btn.add_css_class("pill")
        self._shuffle_btn.set_child(
            Adw.ButtonContent(icon_name="media-playlist-shuffle-symbolic", label="Aleatório")
        )
        self._shuffle_btn.connect("clicked", self._on_shuffle_all)
        actions_box.append(self._shuffle_btn)

        self._play_all_btn = Gtk.Button()
        self._play_all_btn.add_css_class("pill")
        self._play_all_btn.add_css_class("suggested-action")
        self._play_all_btn.set_child(
            Adw.ButtonContent(icon_name="media-playback-start-symbolic", label="Reproduzir")
        )
        self._play_all_btn.connect("clicked", self._on_play_all)
        actions_box.append(self._play_all_btn)

        header.append(actions_box)

        self.append(header)

        self._table = SongsTable(
            player=player,
            library=library,
            show_album_column=True,
            show_track_number=False,
            show_covers=show_covers,
            zoom_level=zoom_level,
            sort_mode=sort_mode,
        )
        self.append(self._table)
        self._tracks_dirty: bool = True
        self._update_meta()

        self.connect("map", self._on_mapped)
        library.connect("library-reloaded", self._on_library_reloaded)

    def _on_mapped(self, _widget: Gtk.Widget) -> None:
        if self._tracks_dirty:
            self.reload_tracks()

    def _on_library_reloaded(self, _lib: LibraryManager) -> None:
        if self.get_mapped():
            self.reload_tracks()
        else:
            self._tracks_dirty = True
            self._update_meta()

    def _update_meta(self) -> None:
        tracks = self._library.tracks
        count = len(tracks)
        total_secs = sum(t.duration for t in tracks)
        word = "faixa" if count == 1 else "faixas"
        self._meta_label.set_label(
            f"{count} {word} • {format_duration(total_secs)} no total"
            if count > 0
            else "0 faixas"
        )
        self._play_all_btn.set_sensitive(count > 0)
        self._shuffle_btn.set_sensitive(count > 0)

    def reload_tracks(self) -> None:
        self._tracks_dirty = False
        self._table.set_tracks(self._library.tracks)
        self._update_meta()

    @property
    def table(self) -> SongsTable:
        return self._table

    def set_search_query(self, query: str) -> None:
        self._table.set_search_query(query)

    def set_zoom_level(self, level: str) -> None:
        self._table.set_zoom_level(level)

    def set_sort_mode(self, mode: str) -> None:
        self._table.set_sort_mode(mode)

    def _on_play_all(self, _btn: Gtk.Button) -> None:
        visible = self._table.get_visible_tracks()
        if visible:
            self._player.set_shuffle(False)
            self._player.set_queue(visible, start_index=0, autoplay=True)

    def _on_shuffle_all(self, _btn: Gtk.Button) -> None:
        visible = self._table.get_visible_tracks()
        if visible:
            self._player.play_shuffled(visible)
