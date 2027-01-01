"""Main application window: GNOME HIG top bar, Nautilus-style lists, floating bottom player."""

from __future__ import annotations

import colorsys
import gc
from pathlib import Path

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("GObject", "2.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gsk, Gtk

from rondino import APP_ID, APP_NAME
from rondino.artwork import shutdown_artwork_pool, trim_texture_cache
from rondino.cover_generator import (
    RGB,
    get_playlist_cover_manager,
    normalize_surface_palette,
    rgb_to_u8,
    tune_surface_color,
)
from rondino.i18n import _, n_
from rondino.library import LibraryManager
from rondino.models import Playlist
from rondino.mpris import MprisService
from rondino.player import PlayerController
from rondino.preferences import PreferencesStore, ZOOM_LEVELS
from rondino.widgets.albums_view import AlbumsView
from rondino.widgets.artists_view import ArtistsView
from rondino.widgets.audio_quality_badge import AudioQualityBadge
from rondino.widgets.composers_view import ComposersView
from rondino.widgets.content_badge import ContentRatingBadge
from rondino.widgets.context_menu import dismiss_active_context_menu
from rondino.widgets.floating_player import FloatingPlayerBar
from rondino.widgets.genres_view import GenresView
from rondino.widgets.home_view import HomeView
from rondino.widgets.library_maintenance_dialog import LibraryMaintenanceDialog
from rondino.widgets.lyrics_view import LyricsPanel
from rondino.widgets.now_playing_fullscreen import NowPlayingFullscreenView
from rondino.widgets.playlist_dialog import PlaylistEditorDialog
from rondino.widgets.playlists_view import PlaylistDetailView, PlaylistsOverview
from rondino.widgets.preferences_dialog import PreferencesDialog
from rondino.widgets.queue_view import QueuePanel
from rondino.widgets.sidebar import RondinoSidebar
from rondino.widgets.smart_playlist_dialog import SmartPlaylistDialog
from rondino.widgets.songs_view import SongsTable, SongsView

VIEW_TITLES: dict[str, str] = {
    "home": _("Home"),
    "recent": _("Recently Added"),
    "artists": _("Artists"),
    "albums": _("Albums"),
    "songs": _("Songs"),
    "genres": _("Genres"),
    "composers": _("Composers"),
    "all-playlists": _("All Playlists"),
}

_SURFACE_TINT_TRANSITION_SECONDS = 0.44


class _SurfaceTintBackdrop(Gtk.Widget):
    """Zero-CSS-recalc GPU backdrop with smooth color crossfade for Album Detail & Lyrics Drawer."""

    def __init__(self, mode: str = "album") -> None:
        super().__init__(hexpand=True, vexpand=True, can_target=False)
        self._mode = mode  # "album" | "drawer"
        self._style_manager = Adw.StyleManager.get_default()
        self._style_manager.connect("notify::dark", self._on_theme_changed)

        neutral: list[RGB] = [(0.16, 0.16, 0.18)] * 4
        self._from_pal: list[RGB] = list(neutral)
        self._to_pal: list[RGB] = list(neutral)
        self._cur_pal: list[RGB] = list(neutral)
        self._from_alpha: float = 0.0
        self._to_alpha: float = 0.0
        self._cur_alpha: float = 0.0
        self._progress: float = 1.0
        self._tick_id: int = 0
        self._last_time_us: int = 0
        self._cached_tuned: tuple[bool, RGB, RGB, RGB, RGB] | None = None

        self.connect("map", lambda *_a: self._sync_tick())
        self.connect("unmap", lambda *_a: self._stop_tick())

    def _on_theme_changed(self, *_a: object) -> None:
        self._cached_tuned = None
        self.queue_draw()

    def set_palette(self, palette: list[RGB] | None, *, animate: bool = True) -> None:
        has_pal = bool(palette and len(palette) >= 2)
        if has_pal:
            target_pal = normalize_surface_palette(palette)
            target_alpha = 1.0
        else:
            target_pal = list(self._cur_pal)
            target_alpha = 0.0

        if not animate or not self.get_mapped():
            self._from_pal = list(target_pal)
            self._to_pal = list(target_pal)
            self._cur_pal = list(target_pal)
            self._from_alpha = self._to_alpha = self._cur_alpha = target_alpha
            self._progress = 1.0
            self._cached_tuned = None
            self.queue_draw()
            return

        if self._cur_alpha <= 0.01 and target_alpha > 0.0:
            self._from_pal = list(target_pal)
        else:
            self._from_pal = list(self._cur_pal)
        self._to_pal = list(target_pal)
        self._from_alpha = self._cur_alpha
        self._to_alpha = target_alpha
        self._progress = 0.0
        self._cached_tuned = None
        self._sync_tick()
        self.queue_draw()

    def pause_animation(self) -> None:
        self._stop_tick()

    def _stop_tick(self) -> None:
        if self._tick_id != 0:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0
        self._last_time_us = 0

    def _sync_tick(self) -> None:
        if self.get_mapped() and self._progress < 1.0 and self._tick_id == 0:
            self._last_time_us = GLib.get_monotonic_time()
            self._tick_id = self.add_tick_callback(self._on_tick)
        elif not self.get_mapped() or self._progress >= 1.0:
            self._stop_tick()

    def _on_tick(self, _widget: Gtk.Widget, clock: Gdk.FrameClock) -> bool:
        if not self.get_mapped() or self._progress >= 1.0:
            self._tick_id = 0
            return GLib.SOURCE_REMOVE

        now_us = clock.get_frame_time()
        dt = 0.0
        if self._last_time_us > 0:
            dt = max(0.0, min(0.1, (now_us - self._last_time_us) / 1_000_000.0))
        self._last_time_us = now_us

        self._progress = min(1.0, self._progress + dt / _SURFACE_TINT_TRANSITION_SECONDS)
        inv = 1.0 - self._progress
        t = 1.0 - inv * inv * inv

        self._cur_pal = [
            (
                self._from_pal[i][0] + (self._to_pal[i][0] - self._from_pal[i][0]) * t,
                self._from_pal[i][1] + (self._to_pal[i][1] - self._from_pal[i][1]) * t,
                self._from_pal[i][2] + (self._to_pal[i][2] - self._from_pal[i][2]) * t,
            )
            for i in range(4)
        ]
        self._cur_alpha = self._from_alpha + (self._to_alpha - self._from_alpha) * t
        self._cached_tuned = None
        self.queue_draw()

        if self._progress >= 1.0:
            self._tick_id = 0
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        a = self._cur_alpha
        if a <= 0.005:
            return
        w = float(self.get_width())
        h = float(self.get_height())
        if w <= 0 or h <= 0:
            return

        is_dark = self._style_manager.get_dark()
        cached = self._cached_tuned
        if cached is None or cached[0] != is_dark:
            c_base = tune_surface_color(
                self._cur_pal[0], is_dark=is_dark, sat_mult=0.88, val_cap=0.22, val_floor=0.10
            )
            c_pri = tune_surface_color(
                self._cur_pal[1], is_dark=is_dark, sat_mult=1.15, val_cap=0.68, val_floor=0.30
            )
            c_sec = tune_surface_color(
                self._cur_pal[2], is_dark=is_dark, sat_mult=1.18, val_cap=0.64, val_floor=0.28
            )
            c_acc = tune_surface_color(
                self._cur_pal[3], is_dark=is_dark, sat_mult=1.12, val_cap=0.60, val_floor=0.26
            )
            cached = (is_dark, c_base, c_pri, c_sec, c_acc)
            self._cached_tuned = cached

        _dark, (dr, dg, db), (pr, pg, pb), (sr, sg, sb), (ar, ag, ab) = cached
        rect = Graphene.Rect().init(0.0, 0.0, w, h)

        # Base wash tinted with dominant color
        base_alpha = (0.72 if is_dark else 0.14) * a
        snapshot.append_color(Gdk.RGBA(red=dr, green=dg, blue=db, alpha=base_alpha), rect)

        # Two soft radial color clouds (exact visual match with unified palette)
        if self._mode == "drawer":
            clouds = (
                (0.22, 0.14, 0.62, pr, pg, pb, (0.42 if is_dark else 0.24) * a),
                (0.82, 0.84, 0.64, sr, sg, sb, (0.36 if is_dark else 0.20) * a),
            )
        else:
            clouds = (
                (0.18, 0.18, 0.56, pr, pg, pb, (0.44 if is_dark else 0.24) * a),
                (0.82, 0.24, 0.58, sr, sg, sb, (0.34 if is_dark else 0.18) * a),
            )

        diag = max(w, h)
        for cx, cy, rf, cr, cg, cb, alpha in clouds:
            center = Graphene.Point().init(w * cx, h * cy)
            rad = diag * rf
            s0 = Gsk.ColorStop()
            s0.offset = 0.0
            s0.color = Gdk.RGBA(red=cr, green=cg, blue=cb, alpha=alpha)
            s1 = Gsk.ColorStop()
            s1.offset = 1.0
            s1.color = Gdk.RGBA(red=cr, green=cg, blue=cb, alpha=0.0)
            snapshot.append_radial_gradient(rect, center, rad, rad, 0.0, 1.0, [s0, s1])

        # Gentle vertical atmospheric gradient
        p0 = Graphene.Point().init(0.0, 0.0)
        p1 = Graphene.Point().init(w * 0.08, h)
        gs0 = Gsk.ColorStop()
        gs0.offset = 0.0
        gs0.color = Gdk.RGBA(red=ar, green=ag, blue=ab, alpha=(0.22 if is_dark else 0.14) * a)
        gs1 = Gsk.ColorStop()
        gs1.offset = 0.48
        gs1.color = Gdk.RGBA(red=dr, green=dg, blue=db, alpha=(0.34 if is_dark else 0.08) * a)
        gs2 = Gsk.ColorStop()
        gs2.offset = 1.0
        gs2.color = Gdk.RGBA(red=dr, green=dg, blue=db, alpha=(0.16 if is_dark else 0.02) * a)
        snapshot.append_linear_gradient(rect, p0, p1, [gs0, gs1, gs2])


class RondinoWindow(Adw.ApplicationWindow):
    """Main window following GNOME HIG with floating Apple Music bottom player bar."""

    def __init__(self, application: Adw.Application) -> None:
        super().__init__(
            application=application,
            title=APP_NAME,
            default_width=1140,
            default_height=740,
        )
        self.set_icon_name(APP_ID)
        self.set_size_request(540, 460)

        self._prefs = PreferencesStore()
        self._view_zooms: dict[str, str] = {
            key: self._prefs.get_view_zoom(key)
            for key in (
                "recent",
                "artists",
                "albums",
                "album-detail",
                "songs",
                "genres",
                "composers",
                "all-playlists",
                "playlist",
            )
        }
        self._library = LibraryManager(
            music_dirs=[Path(p) for p in self._prefs.music_folders],
            auto_sync_on_startup=self._prefs.auto_scan_on_startup,
        )
        AudioQualityBadge.set_global_enabled(self._prefs.show_audio_quality_badges)
        ContentRatingBadge.set_global_enabled(self._prefs.show_content_rating_badges)
        self._session_restored: bool = False
        self._syncing_drawer = False
        self._navigating_programmatically = False
        self._search_debounce_id: int = 0
        self._prewarm_timers: list[int] = []
        self._offscreen_trim_timer: int = 0
        self._active_search_query: str = ""
        self._back_stack: list[tuple[str, str, str]] = []
        self._in_background: bool = False
        self._force_quit: bool = False
        self._is_shutdown: bool = False
        self._in_now_playing: bool = False
        self._tint_token: int = 0
        self._active_tint_palette: list[RGB] | None = None
        self._album_tint_token: int = 0
        self._album_tint_palette: list[RGB] | None = None
        self._album_tint_cover_path: str = ""
        self._style_manager = Adw.StyleManager.get_default()
        self._style_manager.connect("notify::dark", lambda *_a: self._apply_dynamic_tint_css())

        self._player = PlayerController()
        self._player.apply_audio_preferences(self._prefs)
        self._player.connect("track-played", lambda _p, trk: self._library.record_play(trk))
        self._player.connect("track-skipped", lambda _p, trk: self._library.record_skip(trk))
        self._player.connect(
            "track-position-saved",
            lambda _p, trk, pos: self._library.save_track_position(trk, pos),
        )
        self._player.connect("track-changed", self._on_player_track_changed_for_tint)
        self._player.connect("state-changed", self._on_player_state_changed)
        self._player.connect(
            "sleep-timer-triggered",
            lambda _p: self.show_toast(_("Playback paused by sleep timer")),
        )
        self._library.connect("track-updated", self._on_library_track_updated_for_tint)
        self._mpris = MprisService(window=self, player=self._player, library=self._library)

        # Stateful actions for contextual sorting in the hamburger menu
        self._albums_sort = self._prefs.albums_sort
        self._artists_sort = self._prefs.artists_sort
        self._songs_sort = self._prefs.songs_sort
        self._playlist_sort = self._prefs.playlist_sort
        self._genres_sort = self._prefs.genres_sort
        self._composers_sort = self._prefs.composers_sort

        alb_sort_act = Gio.SimpleAction.new_stateful(
            "albums-sort",
            GLib.VariantType.new("s"),
            GLib.Variant.new_string(self._albums_sort),
        )
        alb_sort_act.connect("activate", self._on_albums_sort_activated)
        self.add_action(alb_sort_act)

        art_sort_act = Gio.SimpleAction.new_stateful(
            "artists-sort",
            GLib.VariantType.new("s"),
            GLib.Variant.new_string(self._artists_sort),
        )
        art_sort_act.connect("activate", self._on_artists_sort_activated)
        self.add_action(art_sort_act)

        songs_sort_act = Gio.SimpleAction.new_stateful(
            "songs-sort",
            GLib.VariantType.new("s"),
            GLib.Variant.new_string(self._songs_sort),
        )
        songs_sort_act.connect("activate", self._on_songs_sort_activated)
        self.add_action(songs_sort_act)

        playlist_sort_act = Gio.SimpleAction.new_stateful(
            "playlist-sort",
            GLib.VariantType.new("s"),
            GLib.Variant.new_string(self._playlist_sort),
        )
        playlist_sort_act.connect("activate", self._on_playlist_sort_activated)
        self.add_action(playlist_sort_act)

        genres_sort_act = Gio.SimpleAction.new_stateful(
            "genres-sort",
            GLib.VariantType.new("s"),
            GLib.Variant.new_string(self._genres_sort),
        )
        genres_sort_act.connect("activate", self._on_genres_sort_activated)
        self.add_action(genres_sort_act)

        composers_sort_act = Gio.SimpleAction.new_stateful(
            "composers-sort",
            GLib.VariantType.new("s"),
            GLib.Variant.new_string(self._composers_sort),
        )
        composers_sort_act.connect("activate", self._on_composers_sort_activated)
        self.add_action(composers_sort_act)

        # Smooth desktop-friendly sidebar: Adw.OverlaySplitView with pin_sidebar=False
        # automatically hides when collapsed (<820sp) and ALWAYS restores when widened!
        self._split_view = Adw.OverlaySplitView(
            sidebar_position=Gtk.PackType.START,
            collapsed=False,
            show_sidebar=True,
            pin_sidebar=False,
            min_sidebar_width=215,
            max_sidebar_width=275,
            sidebar_width_fraction=0.22,
            sidebar=self._build_sidebar_pane(),
            content=self._build_content_pane(),
        )
        self._split_view.bind_property(
            "collapsed",
            self._sidebar_toggle_btn,
            "visible",
            GObject.BindingFlags.SYNC_CREATE,
        )
        self._split_view.bind_property(
            "show-sidebar",
            self._sidebar_toggle_btn,
            "active",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )

        # Full-window right overlay drawer (Lyrics / Up Next) on top of EVERYTHING,
        # always collapsed=True so maximizing/resizing NEVER auto-opens it!
        self._right_drawer = Adw.OverlaySplitView(
            sidebar_position=Gtk.PackType.END,
            collapsed=True,
            show_sidebar=False,
            enable_show_gesture=False,
            enable_hide_gesture=True,
            pin_sidebar=False,
            min_sidebar_width=310,
            max_sidebar_width=380,
            sidebar_width_fraction=0.34,
            content=self._split_view,
            sidebar=self._build_right_drawer_panel(),
        )
        self._right_drawer.connect("notify::show-sidebar", self._on_drawer_visibility_changed)
        self._floating_player.lyrics_toggle.connect("toggled", self._on_lyrics_toggle)
        self._floating_player.queue_toggle.connect("toggled", self._on_queue_toggle)
        self._player.connect("queue-changed", lambda _p: self._sync_drawer_clear_btn())
        self._player.connect("track-changed", lambda _p, _t: self._sync_drawer_clear_btn())

        # Stage stack switching smoothly between the main library UI and 'Tocando Agora'
        self._fullscreen_view = NowPlayingFullscreenView(
            player=self._player,
            library=self._library,
        )
        self._fullscreen_view.set_backdrop_animated(self._prefs.animated_stage_backdrop)
        self._fullscreen_view.connect("exit-requested", lambda _v: self.close_now_playing())
        self._fullscreen_view.connect("fullscreen-toggled", lambda _v: self.toggle_os_fullscreen())
        self._fullscreen_view.connect("navigate-album", self._on_stage_navigate_album)
        self.connect("notify::fullscreened", self._on_window_fullscreened_changed)

        self._stage_stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.SLIDE_UP_DOWN,
            transition_duration=320,
            hhomogeneous=False,
            vhomogeneous=False,
            vexpand=True,
            hexpand=True,
        )
        self._stage_stack.add_named(self._right_drawer, "main")
        self._stage_stack.add_named(self._fullscreen_view, "stage")
        self._stage_stack.set_visible_child_name("main")

        self._root_overlay = Gtk.Overlay(child=self._stage_stack)
        self._drop_overlay = self._build_drop_overlay()
        self._root_overlay.add_overlay(self._drop_overlay)
        self.set_content(self._root_overlay)

        # Smooth spring-animated sidebar collapse below 820sp (keeps content spacious!)
        # Note: FloatingPlayerBar, ArtistsView, GenresView & SongsTable each use their own
        # Adw.BreakpointBin so they adapt directly to their allocated pane width with zero overflow.
        bp_sidebar = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 820sp"))
        bp_sidebar.add_setter(self._split_view, "collapsed", True)
        self.add_breakpoint(bp_sidebar)

        # Keyboard shortcuts controller
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

        # Drag-and-drop external audio files, folders, or M3U/M3U8 playlists onto the window.
        # Uses CAPTURE phase restricted to FileList/File payloads so inner widgets never swallow
        # external drops while internal queue/playlist/sidebar drags remain untouched.
        drop_target = Gtk.DropTarget.new(Gdk.FileList.__gtype__, Gdk.DragAction.COPY)
        drop_target.set_gtypes([Gdk.FileList.__gtype__, Gio.File.__gtype__])
        drop_target.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        drop_target.connect("accept", self._on_files_drop_accept)
        drop_target.connect("enter", self._on_files_drop_enter)
        drop_target.connect("leave", self._on_files_drop_leave)
        drop_target.connect("drop", self._on_files_dropped)
        self.add_controller(drop_target)

        self.connect("close-request", self._on_close_request)

        # Initial landing view (configurable in Configurações; defaults to 'recent')
        self._sidebar.select_item(self._prefs.startup_view)
        self._sync_zoom_controls()
        self._try_restore_playback_session()
        self._start_background_prewarm()

    # ------------------------------------------------------------------
    # Sidebar Pane (GNOME HIG: Search left, Title center, Hamburger right)
    # ------------------------------------------------------------------

    def _build_sidebar_pane(self) -> Gtk.Widget:
        sidebar_toolbar = Adw.ToolbarView()
        sidebar_toolbar.add_css_class("sidebar-pane")

        sidebar_header = Adw.HeaderBar(show_end_title_buttons=False)

        # Top-left: Search toggle button
        self._search_toggle = Gtk.ToggleButton(
            icon_name="edit-find-symbolic",
            tooltip_text=_("Search library (Ctrl+F)"),
        )
        sidebar_header.pack_start(self._search_toggle)

        # Center: App title
        sidebar_header.set_title_widget(Adw.WindowTitle(title=APP_NAME))

        # Top-right: Hamburger menu button containing Nautilus-style zoom stepper
        self._menu_btn = Gtk.MenuButton(
            icon_name="open-menu-symbolic",
            tooltip_text=_("Main Menu"),
            popover=self._build_primary_menu_popover(),
        )
        sidebar_header.pack_end(self._menu_btn)

        sidebar_toolbar.add_top_bar(sidebar_header)

        # Place Gtk.SearchBar in the sidebar content container (NOT a second top_bar)
        # so sidebar_header stays pixel-aligned at y=0 with the content HeaderBar!
        self._search_entry = Gtk.SearchEntry(
            placeholder_text=_("Search songs, albums…"),
            hexpand=True,
        )
        self._search_entry.connect("search-changed", self._on_search_changed)

        self._search_bar = Gtk.SearchBar(
            child=self._search_entry,
            show_close_button=False,
        )
        self._search_bar.add_css_class("rondino-search-bar")
        self._search_bar.connect_entry(self._search_entry)
        self._search_bar.set_key_capture_widget(self)

        self._search_toggle.bind_property(
            "active",
            self._search_bar,
            "search-mode-enabled",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )

        # Navigation sidebar with reorderable & hideable Biblioteca + playlist context menus
        self._sidebar = RondinoSidebar(
            library=self._library,
            library_order=self._prefs.library_order,
            hidden_library_items=self._prefs.hidden_library_items,
        )
        self._sidebar.connect("navigation-selected", self._on_navigation_selected)
        self._sidebar.connect("play-playlist-requested", self._on_sidebar_play_playlist)
        self._sidebar.connect("edit-playlist-requested", self._on_sidebar_edit_playlist)
        self._sidebar.connect("delete-playlist-requested", self._on_sidebar_delete_playlist)
        self._sidebar.connect("library-order-changed", self._on_library_order_changed)
        self._sidebar.connect(
            "hidden-library-items-changed", self._on_hidden_library_items_changed
        )
        self._sidebar.connect("create-folder-requested", self._on_sidebar_create_folder)
        self._sidebar.connect("rename-folder-requested", self._on_sidebar_rename_folder)
        self._sidebar.connect("delete-folder-requested", self._on_sidebar_delete_folder)

        sidebar_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        sidebar_body.append(self._search_bar)
        sidebar_body.append(self._sidebar)
        sidebar_toolbar.set_content(sidebar_body)
        return sidebar_toolbar

    def _build_primary_menu_popover(self) -> Gtk.PopoverMenu:
        """Build the hamburger menu with icon-size row + contextual 'Ordenar por' section."""
        self._primary_menu = Gio.Menu()
        self._sort_menu_section = Gio.Menu()

        # Custom icon-size row at the top (no theme switcher — follows GNOME system theme)
        zoom_section = Gio.Menu()
        zoom_item = Gio.MenuItem.new(None, None)
        zoom_item.set_attribute_value("custom", GLib.Variant.new_string("zoom"))
        zoom_section.append_item(zoom_item)
        self._primary_menu.append_section(None, zoom_section)

        # Dynamic section populated based on active view (Albums / Artists)
        self._primary_menu.append_section(_("Sort by"), self._sort_menu_section)

        actions_section = Gio.Menu()
        actions_section.append(_("New Playlist"), "win.new-playlist")
        actions_section.append(_("New Smart Playlist"), "win.new-smart-playlist")
        actions_section.append(_("New Playlist Folder…"), "win.new-folder")
        self._primary_menu.append_section(None, actions_section)

        app_section = Gio.Menu()
        app_section.append(_("Preferences"), "win.preferences")
        app_section.append(_("Keyboard Shortcuts"), "app.shortcuts")
        app_section.append(_("About Rondino"), "app.about")
        app_section.append(_("Quit"), "app.quit")
        self._primary_menu.append_section(None, app_section)

        np_action = Gio.SimpleAction.new("now-playing", None)
        np_action.connect("activate", lambda *_a: self.open_now_playing(fullscreen=False))
        self.add_action(np_action)

        rescan_action = Gio.SimpleAction.new("rescan-library", None)
        rescan_action.connect("activate", lambda *_a: self._on_rescan_library())
        self.add_action(rescan_action)

        maint_action = Gio.SimpleAction.new("library-maintenance", None)
        maint_action.connect("activate", lambda *_a: self._open_maintenance_dialog())
        self.add_action(maint_action)

        new_pl_action = Gio.SimpleAction.new("new-playlist", None)
        new_pl_action.connect("activate", lambda *_a: self._on_create_playlist_requested())
        self.add_action(new_pl_action)

        new_smart_action = Gio.SimpleAction.new("new-smart-playlist", None)
        new_smart_action.connect("activate", lambda *_a: self._on_create_smart_playlist_requested())
        self.add_action(new_smart_action)

        new_folder_action = Gio.SimpleAction.new("new-folder", None)
        new_folder_action.connect("activate", lambda *_a: self._open_create_folder_dialog())
        self.add_action(new_folder_action)

        import_m3u_action = Gio.SimpleAction.new("import-m3u", None)
        import_m3u_action.connect("activate", lambda *_a: self._open_import_m3u_dialog())
        self.add_action(import_m3u_action)

        prefs_action = Gio.SimpleAction.new("preferences", None)
        prefs_action.connect("activate", lambda *_a: self._open_preferences_dialog())
        self.add_action(prefs_action)

        popover = Gtk.PopoverMenu.new_from_model(self._primary_menu)

        # Nautilus-style row: "Tamanho do ícone" on the left, [-] [+] buttons on the right
        zoom_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=12,
            valign=Gtk.Align.CENTER,
            margin_top=4,
            margin_bottom=4,
            margin_start=12,
            margin_end=8,
        )

        zoom_title = Gtk.Label(
            label=_("Icon Size"),
            xalign=0.0,
            hexpand=True,
            valign=Gtk.Align.CENTER,
        )
        zoom_box.append(zoom_title)

        btn_group = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=4,
            halign=Gtk.Align.END,
            valign=Gtk.Align.CENTER,
        )

        self._zoom_out_btn = Gtk.Button(
            icon_name="zoom-out-symbolic",
            tooltip_text=_("Zoom out (Ctrl+-)"),
        )
        self._zoom_out_btn.add_css_class("circular")
        self._zoom_out_btn.add_css_class("flat")
        self._zoom_out_btn.connect("clicked", lambda _b: self.step_zoom(-1))

        self._zoom_in_btn = Gtk.Button(
            icon_name="zoom-in-symbolic",
            tooltip_text=_("Zoom in (Ctrl++)"),
        )
        self._zoom_in_btn.add_css_class("circular")
        self._zoom_in_btn.add_css_class("flat")
        self._zoom_in_btn.connect("clicked", lambda _b: self.step_zoom(1))

        btn_group.append(self._zoom_out_btn)
        btn_group.append(self._zoom_in_btn)
        zoom_box.append(btn_group)

        popover.add_child(zoom_box, "zoom")
        return popover

    # ------------------------------------------------------------------
    # Content Pane (Standard GNOME HeaderBar + Views + Floating Bottom Player)
    # ------------------------------------------------------------------

    def _build_content_pane(self) -> Gtk.Widget:
        content_toolbar = Adw.ToolbarView()
        content_toolbar.add_css_class("rondino-content-surface")
        self._content_toolbar = content_toolbar

        # Standard GNOME HIG HeaderBar (same natural height as sidebar HeaderBar!)
        content_header = Adw.HeaderBar(show_start_title_buttons=False)

        self._sidebar_toggle_btn = Gtk.ToggleButton(
            icon_name="sidebar-show-symbolic",
            tooltip_text=_("Toggle Sidebar"),
            visible=False,
        )
        content_header.pack_start(self._sidebar_toggle_btn)

        self._back_btn = Gtk.Button(
            icon_name="go-previous-symbolic",
            tooltip_text=_("Back"),
            visible=False,
        )
        self._back_btn.connect("clicked", self._on_header_back_clicked)
        content_header.pack_start(self._back_btn)

        self._now_playing_btn = Gtk.Button(
            icon_name="audio-headphones-symbolic",
            tooltip_text=_("Open Now Playing"),
        )
        self._now_playing_btn.connect("clicked", lambda _b: self.open_now_playing(fullscreen=False))
        content_header.pack_start(self._now_playing_btn)

        self._content_title = Adw.WindowTitle(title=_("Albums"))
        content_header.set_title_widget(self._content_title)

        self._rescan_btn = Gtk.Button(
            icon_name="view-refresh-symbolic",
            tooltip_text=_("Refresh Library (F5)"),
        )
        self._rescan_btn.connect("clicked", lambda _b: self._on_rescan_library())
        content_header.pack_end(self._rescan_btn)

        content_toolbar.add_top_bar(content_header)

        # Main views + floating bottom player bar layered cleanly via Gtk.Overlay
        self._content_stack = self._build_content_stack()

        self._floating_player = FloatingPlayerBar(
            player=self._player,
            library=self._library,
        )
        self._floating_player.connect(
            "now-playing-requested", lambda _b: self.open_now_playing(fullscreen=False)
        )
        self._floating_player.connect(
            "favorite-toggled",
            lambda _b, fav: self.show_toast(
                _("Added to Favorites") if fav else _("Removed from Favorites")
            ),
        )

        self._bottom_fade_scrim = Gtk.Box(
            hexpand=True,
            vexpand=False,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.END,
            height_request=116,
            can_target=False,
            visible=False,
        )
        self._bottom_fade_scrim.add_css_class("album-bottom-scrim")

        self._main_overlay = Gtk.Overlay(child=self._content_stack)
        self._main_overlay.add_overlay(self._bottom_fade_scrim)
        self._main_overlay.add_overlay(self._floating_player)

        self._toast_overlay = Adw.ToastOverlay(child=self._main_overlay)
        content_toolbar.set_content(self._toast_overlay)

        self._album_tint_backdrop = _SurfaceTintBackdrop(mode="album")
        content_wrap = Gtk.Overlay(child=self._album_tint_backdrop)
        content_wrap.add_css_class("rondino-surface-backdrop")
        content_wrap.add_overlay(content_toolbar)
        content_wrap.set_measure_overlay(content_toolbar, True)
        return content_wrap

    def _build_right_drawer_panel(self) -> Gtk.Widget:
        """Full-height overlay drawer panel (Lyrics & Up Next) floating over the entire window."""
        drawer_toolbar = Adw.ToolbarView()
        drawer_toolbar.add_css_class("right-drawer-surface")
        self._drawer_toolbar = drawer_toolbar

        drawer_header = Adw.HeaderBar(
            show_start_title_buttons=False,
            show_end_title_buttons=False,
        )

        self._drawer_clear_btn = Gtk.Button(
            label=_("Clear"),
            visible=False,
            sensitive=False,
            tooltip_text=_("Clear upcoming tracks"),
        )
        self._drawer_clear_btn.add_css_class("flat")
        self._drawer_clear_btn.connect("clicked", lambda _b: self._player.clear_upcoming())
        drawer_header.pack_start(self._drawer_clear_btn)

        self._drawer_title = Adw.WindowTitle(title=_("Lyrics"))
        drawer_header.set_title_widget(self._drawer_title)

        close_btn = Gtk.Button(
            icon_name="window-close-symbolic",
            tooltip_text=_("Close panel (Esc)"),
        )
        close_btn.add_css_class("flat")
        close_btn.connect("clicked", lambda _b: self._right_drawer.set_show_sidebar(False))
        drawer_header.pack_end(close_btn)

        drawer_toolbar.add_top_bar(drawer_header)

        self._lyrics_panel = LyricsPanel(player=self._player, library=self._library)
        self._queue_panel = QueuePanel(player=self._player, library=self._library)

        self._drawer_stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            transition_duration=150,
            hhomogeneous=False,
            vhomogeneous=False,
            vexpand=True,
            hexpand=True,
        )
        self._drawer_stack.add_named(self._lyrics_panel, "lyrics")
        self._drawer_stack.add_named(self._queue_panel, "queue")
        self._drawer_stack.set_visible_child_name("lyrics")

        drawer_toolbar.set_content(self._drawer_stack)

        self._drawer_tint_backdrop = _SurfaceTintBackdrop(mode="drawer")
        drawer_wrap = Gtk.Overlay(child=self._drawer_tint_backdrop)
        drawer_wrap.add_css_class("rondino-surface-backdrop")
        drawer_wrap.add_overlay(drawer_toolbar)
        drawer_wrap.set_measure_overlay(drawer_toolbar, True)
        return drawer_wrap

    def _build_content_stack(self) -> Gtk.Stack:
        stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            transition_duration=100,
            hhomogeneous=False,
            vhomogeneous=False,
            vexpand=True,
            hexpand=True,
        )

        recent_albums = sorted(
            self._library.albums, key=lambda a: a.added_order, reverse=True
        )
        self._home_view = HomeView(
            library=self._library,
            player=self._player,
            zoom_level=self._view_zooms["playlist"],
            show_track_covers=self._prefs.show_track_covers,
        )
        self._recent_view = AlbumsView(
            albums=recent_albums,
            library=self._library,
            player=self._player,
            title=_("Recently Added"),
            subtitle=_("Latest albums added to your library"),
            zoom_level=self._view_zooms["recent"],
            detail_zoom_level=self._view_zooms["album-detail"],
            show_track_covers=self._prefs.show_track_covers,
            allow_sort=False,
        )
        self._artists_view = ArtistsView(
            library=self._library,
            player=self._player,
            zoom_level=self._view_zooms["artists"],
            sort_mode=self._artists_sort,
        )
        self._albums_view = AlbumsView(
            albums=sorted(self._library.albums, key=lambda a: a.title.casefold()),
            library=self._library,
            player=self._player,
            title=_("Albums"),
            zoom_level=self._view_zooms["albums"],
            detail_zoom_level=self._view_zooms["album-detail"],
            show_track_covers=self._prefs.show_track_covers,
            sort_mode=self._albums_sort,
            allow_sort=True,
        )
        self._songs_view = SongsView(
            library=self._library,
            player=self._player,
            zoom_level=self._view_zooms["songs"],
            sort_mode=self._songs_sort,
            show_covers=self._prefs.show_track_covers,
        )
        self._genres_view = GenresView(
            library=self._library,
            player=self._player,
            zoom_level=self._view_zooms["genres"],
            sort_mode=self._genres_sort,
        )
        self._composers_view = ComposersView(
            library=self._library,
            player=self._player,
            zoom_level=self._view_zooms["composers"],
            sort_mode=self._composers_sort,
        )
        self._all_playlists_view = PlaylistsOverview(
            library=self._library,
            player=self._player,
            on_open_playlist=self._open_playlist,
            on_create_playlist=self._on_create_playlist_requested,
            on_create_smart_playlist=self._on_create_smart_playlist_requested,
            on_import_playlist=self._open_import_m3u_dialog,
            on_edit_playlist=self.open_edit_playlist_dialog,
            on_delete_playlist=self.confirm_delete_playlist,
            zoom_level=self._view_zooms["all-playlists"],
        )
        self._playlist_detail_view = PlaylistDetailView(
            library=self._library,
            player=self._player,
            on_edit_playlist=self.open_edit_playlist_dialog,
            on_delete_playlist=self.confirm_delete_playlist,
            zoom_level=self._view_zooms["playlist"],
            show_track_covers=self._prefs.show_track_covers,
            sort_mode=self._playlist_sort,
        )

        # Wire navigation & toast signals from all track tables, album views, and artists view
        for table in (
            self._songs_view.table,
            self._albums_view.detail_table,
            self._recent_view.detail_table,
            self._playlist_detail_view.table,
        ):
            self._connect_table_signals(table)

        self._home_view.connect("navigate-album", lambda _v, aid: self.navigate_to_album(aid))
        self._home_view.connect("navigate-playlist", lambda _v, pl: self._open_playlist(pl))
        self._home_view.connect("navigate-artist", lambda _v, artist: self.navigate_to_artist(artist))
        self._home_view.connect("navigate-genre", lambda _v, genre: self.navigate_to_genre(genre))
        self._home_view.connect("navigate-view", lambda _v, vid: self.navigate_to_view(vid))
        self._home_view.connect("detail-changed", self._on_home_detail_changed)
        self._home_view.connect("open-preferences", lambda _v: self._open_preferences_dialog())
        self._home_view.connect("toast-requested", lambda _v, msg: self.show_toast(msg))
        self._home_view.connect(
            "create-playlist-with-track",
            lambda _v, trk: self._on_create_playlist_requested(initial_track=trk),
        )
        self._home_view.connect(
            "create-playlist-with-tracks",
            lambda _v, trks: self._on_create_playlist_requested(initial_tracks=trks),
        )
        self._home_view.connect("edit-playlist", lambda _v, pl: self.open_edit_playlist_dialog(pl))
        self._home_view.connect("delete-playlist", lambda _v, pl: self.confirm_delete_playlist(pl))

        self._artists_view.connect("navigate-album", lambda _v, aid: self.navigate_to_album(aid))
        self._artists_view.connect("toast-requested", lambda _v, msg: self.show_toast(msg))
        self._artists_view.connect(
            "create-playlist-with-track",
            lambda _v, trk: self._on_create_playlist_requested(initial_track=trk),
        )

        self._genres_view.connect("navigate-album", lambda _v, aid: self.navigate_to_album(aid))
        self._genres_view.connect("navigate-artist", lambda _v, artist: self.navigate_to_artist(artist))
        self._genres_view.connect("toast-requested", lambda _v, msg: self.show_toast(msg))
        self._genres_view.connect(
            "create-playlist-with-track",
            lambda _v, trk: self._on_create_playlist_requested(initial_track=trk),
        )

        self._composers_view.connect("navigate-album", lambda _v, aid: self.navigate_to_album(aid))
        self._composers_view.connect("navigate-artist", lambda _v, artist: self.navigate_to_artist(artist))
        self._composers_view.connect("toast-requested", lambda _v, msg: self.show_toast(msg))
        self._composers_view.connect(
            "create-playlist-with-track",
            lambda _v, trk: self._on_create_playlist_requested(initial_track=trk),
        )

        for alb_view in (self._albums_view, self._recent_view):
            alb_view.connect("navigate-artist", lambda _v, artist: self.navigate_to_artist(artist))
            alb_view.connect("toast-requested", lambda _v, msg: self.show_toast(msg))
            alb_view.connect("detail-state-changed", self._on_album_detail_changed)
            alb_view.connect(
                "create-playlist-with-track",
                lambda _v, trk: self._on_create_playlist_requested(initial_track=trk),
            )
            alb_view.connect(
                "create-playlist-with-tracks",
                lambda _v, trks: self._on_create_playlist_requested(initial_tracks=trks),
            )

        stack.add_named(self._home_view, "home")
        stack.add_named(self._recent_view, "recent")
        stack.add_named(self._artists_view, "artists")
        stack.add_named(self._albums_view, "albums")
        stack.add_named(self._songs_view, "songs")
        stack.add_named(self._genres_view, "genres")
        stack.add_named(self._composers_view, "composers")
        stack.add_named(self._all_playlists_view, "all-playlists")
        stack.add_named(self._playlist_detail_view, "playlist")

        self._library.connect("library-reloaded", self._on_library_reloaded)
        return stack

    def _open_preferences_dialog(self) -> None:
        dialog = PreferencesDialog(
            parent=self,
            prefs=self._prefs,
            on_folders_changed=self._on_music_folders_changed,
            on_show_track_covers_changed=self._on_show_track_covers_changed,
            player=self._player,
            library=self._library,
            on_open_maintenance=self._open_maintenance_dialog,
            on_sidebar_changed=self._on_sidebar_prefs_changed,
            on_visual_prefs_changed=self._on_visual_prefs_changed,
            on_toast=self.show_toast,
        )
        dialog.present(self)

    def _on_visual_prefs_changed(self) -> None:
        AudioQualityBadge.set_global_enabled(self._prefs.show_audio_quality_badges)
        ContentRatingBadge.set_global_enabled(self._prefs.show_content_rating_badges)
        if hasattr(self, "_fullscreen_view"):
            self._fullscreen_view.set_backdrop_animated(self._prefs.animated_stage_backdrop)

    def _try_restore_playback_session(self) -> None:
        if self._session_restored or not self._prefs.restore_session_on_startup:
            return
        if not self._library.tracks:
            return
        self._session_restored = True
        sess = self._prefs.load_playback_session()
        if not sess:
            return
        uris = sess.get("uris")
        if not isinstance(uris, list) or not uris:
            return
        by_uri = {t.uri: t for t in self._library.tracks if t.uri}
        restored = [by_uri[u] for u in uris if isinstance(u, str) and u in by_uri]
        if not restored:
            return
        raw_idx = sess.get("index", 0)
        idx = int(raw_idx) if isinstance(raw_idx, int) else 0
        idx = max(0, min(len(restored) - 1, idx))
        rep = sess.get("repeat", "off")
        if isinstance(rep, str):
            self._player.set_repeat_mode(rep)
        self._player.set_queue(restored, start_index=idx, autoplay=False)
        pos = sess.get("position", 0.0)
        if isinstance(pos, (int, float)) and pos > 1.0:
            self._player.seek(float(pos))

    def _open_maintenance_dialog(self) -> None:
        dialog = LibraryMaintenanceDialog(
            parent=self,
            library=self._library,
            on_toast=self.show_toast,
        )
        dialog.present(self)

    def _on_show_track_covers_changed(self, show: bool) -> None:
        for table in (
            self._songs_view.table,
            self._albums_view.detail_table,
            self._recent_view.detail_table,
            self._playlist_detail_view.table,
        ):
            table.set_show_covers(show)
        self._home_view.set_show_track_covers(show)

    def _on_music_folders_changed(self, folders: list[str], on_done=None) -> None:
        self._library.set_music_dirs_async([Path(p) for p in folders], on_done=on_done)

    def _on_rescan_library(self) -> None:
        if hasattr(self, "_rescan_btn"):
            self._rescan_btn.set_sensitive(False)

        def _done(count: int) -> None:
            if hasattr(self, "_rescan_btn"):
                self._rescan_btn.set_sensitive(True)
            word = n_("track", "tracks", count)
            self.show_toast(
                _("Library refreshed — {count} {word}").format(count=count, word=word)
            )

        self._library.rescan_async(on_done=_done)

    def _on_library_reloaded(self, _lib: LibraryManager) -> None:
        recent_albums = sorted(
            self._library.albums, key=lambda a: a.added_order, reverse=True
        )
        self._recent_view.set_albums(recent_albums)
        self._albums_view.set_albums(list(self._library.albums))
        if not self._session_restored and self._player.current_track is None:
            self._try_restore_playback_session()

    def _connect_table_signals(self, table: SongsTable) -> None:
        table.connect("navigate-album", lambda _t, aid: self.navigate_to_album(aid))
        table.connect("navigate-artist", lambda _t, artist: self.navigate_to_artist(artist))
        table.connect("toast-requested", lambda _t, msg: self.show_toast(msg))
        table.connect(
            "create-playlist-with-track",
            lambda _t, trk: self._on_create_playlist_requested(initial_track=trk),
        )
        table.connect(
            "create-playlist-with-tracks",
            lambda _t, trks: self._on_create_playlist_requested(initial_tracks=trks),
        )

    def show_toast(self, message: str) -> None:
        # Disable Pango markup parsing so playlist/track names containing '&' (e.g. "Foco & Código")
        # never produce empty toasts!
        self._toast_overlay.add_toast(Adw.Toast(title=message, use_markup=False, timeout=2))

    # ------------------------------------------------------------------
    # Right Side Drawer (Lyrics / Up Next Queue)
    # ------------------------------------------------------------------

    def _on_lyrics_toggle(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing_drawer:
            return
        self._syncing_drawer = True
        if btn.get_active():
            self._floating_player.queue_toggle.set_active(False)
            self._drawer_stack.set_visible_child_name("lyrics")
            self._drawer_title.set_title(_("Lyrics"))
            self._drawer_clear_btn.set_visible(False)
            self._sync_drawer_tint_class()
            self._right_drawer.set_show_sidebar(True)
        elif not self._floating_player.queue_toggle.get_active():
            self._right_drawer.set_show_sidebar(False)
        self._syncing_drawer = False

    def _on_queue_toggle(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing_drawer:
            return
        self._syncing_drawer = True
        if btn.get_active():
            self._floating_player.lyrics_toggle.set_active(False)
            self._drawer_stack.set_visible_child_name("queue")
            self._drawer_title.set_title(_("Up Next"))
            self._drawer_clear_btn.set_visible(True)
            self._sync_drawer_clear_btn()
            self._sync_drawer_tint_class()
            self._right_drawer.set_show_sidebar(True)
        elif not self._floating_player.lyrics_toggle.get_active():
            self._right_drawer.set_show_sidebar(False)
        self._syncing_drawer = False

    # ------------------------------------------------------------------
    # Dynamic Album-Art Dominant Color Tint (Floating Player & Lyrics Panel)
    # ------------------------------------------------------------------

    def _on_player_track_changed_for_tint(
        self, _player: PlayerController, track
    ) -> None:
        if track is not None:
            self._library.record_recent_playback(track=track)
            if (
                self._prefs.desktop_notifications
                and self._player.is_playing
                and (self._in_background or not self.is_active())
            ):
                self._send_track_notification(track)
        self._refresh_track_tint(track)
        if self._in_background:
            self._update_background_portal_status()

    def _send_track_notification(self, track) -> None:
        app = self.get_application()
        if app is None:
            return
        try:
            notif = Gio.Notification.new(track.title)
            body = f"{track.artist} — {track.album}" if track.album else track.artist
            notif.set_body(body)
            app.send_notification("rondino-now-playing", notif)
        except Exception:
            pass

    def _on_player_state_changed(self, _player: PlayerController, _is_playing: bool) -> None:
        if self._in_background:
            self._update_background_portal_status()

    def _on_library_track_updated_for_tint(self, _lib: LibraryManager, updated) -> None:
        current = self._player.current_track
        if current is not None and current.track_id == updated.track_id:
            self._refresh_track_tint(current)
        self._sync_album_detail_tint(force=True)

    def _sync_album_detail_tint(self, force: bool = False) -> None:
        """Apply dominant album-art color across the right content pane on Album Detail view."""
        if not hasattr(self, "_content_stack") or not hasattr(self, "_content_toolbar"):
            return
        current = self._content_stack.get_visible_child()
        cover_path = ""
        if (
            isinstance(current, AlbumsView)
            and current.visible_page_name == "detail"
            and current._selected_album is not None
        ):
            cover_path = current._selected_album.cover_path or ""

        if not force and cover_path == self._album_tint_cover_path:
            return
        self._album_tint_cover_path = cover_path
        self._album_tint_token += 1
        token = self._album_tint_token

        if not cover_path:
            self._album_tint_palette = None
            self._apply_dynamic_tint_css()
            return

        def _on_album_palette(palette: list[RGB] | None, expected: int = token) -> None:
            if self._album_tint_token != expected:
                return
            self._album_tint_palette = palette
            self._apply_dynamic_tint_css()

        get_playlist_cover_manager().load_track_palette_async(cover_path, _on_album_palette)

    def _refresh_track_tint(self, track) -> None:
        self._tint_token += 1
        token = self._tint_token
        if track is None or not track.cover_path:
            self._active_tint_palette = None
            self._apply_dynamic_tint_css()
            return

        def _on_palette(palette: list[RGB] | None, expected: int = token) -> None:
            if self._tint_token != expected:
                return
            self._active_tint_palette = palette
            self._apply_dynamic_tint_css()

        get_playlist_cover_manager().load_track_palette_async(track.cover_path, _on_palette)

    def _sync_drawer_tint_class(self) -> None:
        if not hasattr(self, "_drawer_toolbar") or not hasattr(self, "_drawer_stack"):
            return
        show_lyrics_tint = (
            self._active_tint_palette is not None
            and self._drawer_stack.get_visible_child_name() == "lyrics"
        )
        if show_lyrics_tint:
            self._drawer_toolbar.add_css_class("lyrics-tinted")
        else:
            self._drawer_toolbar.remove_css_class("lyrics-tinted")
        if hasattr(self, "_drawer_tint_backdrop"):
            self._drawer_tint_backdrop.set_palette(
                self._active_tint_palette if show_lyrics_tint else None,
                animate=True,
            )

    def _apply_dynamic_tint_css(self) -> None:
        """Apply unified GPU surface tinting without triggering display-wide CSS restyles."""
        palette = self._active_tint_palette
        has_track_tint = bool(palette and len(palette) >= 2)
        alb_pal = self._album_tint_palette
        has_album_tint = bool(alb_pal and len(alb_pal) >= 2)

        if hasattr(self, "_floating_player"):
            self._floating_player.set_tinted(has_track_tint)
            self._floating_player.set_tint_palette(palette if has_track_tint else None)
        self._sync_drawer_tint_class()
        if hasattr(self, "_album_tint_backdrop"):
            self._album_tint_backdrop.set_palette(
                alb_pal if has_album_tint else None,
                animate=True,
            )
        if hasattr(self, "_content_toolbar"):
            if has_album_tint:
                self._content_toolbar.add_css_class("album-detail-tinted")
            else:
                self._content_toolbar.remove_css_class("album-detail-tinted")
        if hasattr(self, "_bottom_fade_scrim"):
            self._bottom_fade_scrim.set_visible(has_album_tint)

    def _sync_drawer_clear_btn(self) -> None:
        self._drawer_clear_btn.set_sensitive(bool(self._player.upcoming_tracks))

    def _on_drawer_visibility_changed(self, split: Adw.OverlaySplitView, _pspec: object) -> None:
        if self._syncing_drawer:
            return
        if not split.get_show_sidebar():
            self._syncing_drawer = True
            self._floating_player.lyrics_toggle.set_active(False)
            self._floating_player.queue_toggle.set_active(False)
            self._syncing_drawer = False

    # ------------------------------------------------------------------
    # Per-View Independent 3-level Zoom Control (in Sidebar Hamburger Menu)
    # ------------------------------------------------------------------

    def _is_zoom_supported(self) -> bool:
        name = self._content_stack.get_visible_child_name() or "albums"
        if name == "home":
            return self._home_view.in_detail
        return True

    def _active_zoom_key(self) -> str:
        name = self._content_stack.get_visible_child_name() or "albums"
        current = self._content_stack.get_visible_child()
        if isinstance(current, AlbumsView) and current.visible_page_name == "detail":
            return "album-detail"
        if isinstance(current, HomeView) and current.in_detail:
            return "playlist"
        return name if name in self._view_zooms else "albums"

    def set_zoom_level(self, level: str, view_key: str | None = None) -> None:
        if view_key is None and not self._is_zoom_supported():
            return
        key = view_key or self._active_zoom_key()
        if level not in ZOOM_LEVELS or self._view_zooms.get(key) == level:
            return
        self._view_zooms[key] = level
        self._prefs.set_view_zoom(key, level)

        if key == "recent":
            self._recent_view.set_grid_zoom_level(level)
        elif key == "albums":
            self._albums_view.set_grid_zoom_level(level)
        elif key == "album-detail":
            self._albums_view.set_detail_zoom_level(level)
            self._recent_view.set_detail_zoom_level(level)
        elif key == "artists":
            self._artists_view.set_zoom_level(level)
        elif key == "songs":
            self._songs_view.set_zoom_level(level)
        elif key == "genres":
            self._genres_view.set_zoom_level(level)
        elif key == "composers":
            self._composers_view.set_zoom_level(level)
        elif key == "all-playlists":
            self._all_playlists_view.set_zoom_level(level)
        elif key == "playlist":
            self._playlist_detail_view.set_zoom_level(level)
            self._home_view.set_mix_zoom_level(level)

        self._sync_zoom_controls()

    def step_zoom(self, delta: int) -> None:
        if not self._is_zoom_supported():
            return
        key = self._active_zoom_key()
        current_level = self._view_zooms.get(key, "medium")
        idx = ZOOM_LEVELS.index(current_level)
        new_idx = max(0, min(len(ZOOM_LEVELS) - 1, idx + delta))
        self.set_zoom_level(ZOOM_LEVELS[new_idx], view_key=key)

    def _sync_zoom_controls(self) -> None:
        if not self._is_zoom_supported():
            self._zoom_out_btn.set_sensitive(False)
            self._zoom_in_btn.set_sensitive(False)
            return
        key = self._active_zoom_key()
        current_level = self._view_zooms.get(key, "medium")
        idx = ZOOM_LEVELS.index(current_level)
        self._zoom_out_btn.set_sensitive(idx > 0)
        self._zoom_in_btn.set_sensitive(idx < len(ZOOM_LEVELS) - 1)

    def _update_contextual_sort_menu(self, view_id: str) -> None:
        """Populate the hamburger menu's 'Sort by' section according to the active view."""
        self._sort_menu_section.remove_all()
        if view_id == "albums":
            self._sort_menu_section.append(_("Album Title"), "win.albums-sort::title")
            self._sort_menu_section.append(_("Artist Name"), "win.albums-sort::artist")
            self._sort_menu_section.append(_("Genre"), "win.albums-sort::genre")
            self._sort_menu_section.append(_("Year"), "win.albums-sort::year")
        elif view_id == "artists":
            self._sort_menu_section.append(_("Name (A–Z)"), "win.artists-sort::name-asc")
            self._sort_menu_section.append(_("Name (Z–A)"), "win.artists-sort::name-desc")
            self._sort_menu_section.append(_("Most Albums"), "win.artists-sort::albums-desc")
            self._sort_menu_section.append(_("Most Tracks"), "win.artists-sort::tracks-desc")
        elif view_id == "songs":
            self._sort_menu_section.append(_("Title (A–Z)"), "win.songs-sort::title-asc")
            self._sort_menu_section.append(_("Title (Z–A)"), "win.songs-sort::title-desc")
            self._sort_menu_section.append(_("Artist"), "win.songs-sort::artist")
            self._sort_menu_section.append(_("Album"), "win.songs-sort::album")
            self._sort_menu_section.append(_("Duration"), "win.songs-sort::duration")
            self._sort_menu_section.append(_("Recently Added"), "win.songs-sort::recent")
        elif view_id == "playlist":
            self._sort_menu_section.append(_("Playlist Order"), "win.playlist-sort::playlist-order")
            self._sort_menu_section.append(_("Title (A–Z)"), "win.playlist-sort::title-asc")
            self._sort_menu_section.append(_("Title (Z–A)"), "win.playlist-sort::title-desc")
            self._sort_menu_section.append(_("Artist"), "win.playlist-sort::artist")
            self._sort_menu_section.append(_("Album"), "win.playlist-sort::album")
            self._sort_menu_section.append(_("Duration"), "win.playlist-sort::duration")
            self._sort_menu_section.append(_("Recently Added"), "win.playlist-sort::recent")
        elif view_id == "genres":
            self._sort_menu_section.append(_("Name (A–Z)"), "win.genres-sort::name-asc")
            self._sort_menu_section.append(_("Name (Z–A)"), "win.genres-sort::name-desc")
            self._sort_menu_section.append(_("Most Albums"), "win.genres-sort::albums-desc")
            self._sort_menu_section.append(_("Most Tracks"), "win.genres-sort::tracks-desc")
        elif view_id == "composers":
            self._sort_menu_section.append(_("Name (A–Z)"), "win.composers-sort::name-asc")
            self._sort_menu_section.append(_("Name (Z–A)"), "win.composers-sort::name-desc")
            self._sort_menu_section.append(_("Most Albums"), "win.composers-sort::albums-desc")
            self._sort_menu_section.append(_("Most Tracks"), "win.composers-sort::tracks-desc")

    def _on_albums_sort_activated(
        self, action: Gio.SimpleAction, parameter: GLib.Variant
    ) -> None:
        mode = parameter.get_string()
        action.set_state(parameter)
        self._albums_sort = mode
        self._prefs.albums_sort = mode
        self._albums_view.set_sort_mode(mode)

    def _on_artists_sort_activated(
        self, action: Gio.SimpleAction, parameter: GLib.Variant
    ) -> None:
        mode = parameter.get_string()
        action.set_state(parameter)
        self._artists_sort = mode
        self._prefs.artists_sort = mode
        self._artists_view.set_sort_mode(mode)

    def _on_songs_sort_activated(
        self, action: Gio.SimpleAction, parameter: GLib.Variant
    ) -> None:
        mode = parameter.get_string()
        action.set_state(parameter)
        self._songs_sort = mode
        self._prefs.songs_sort = mode
        self._songs_view.set_sort_mode(mode)

    def _on_playlist_sort_activated(
        self, action: Gio.SimpleAction, parameter: GLib.Variant
    ) -> None:
        mode = parameter.get_string()
        action.set_state(parameter)
        self._playlist_sort = mode
        self._prefs.playlist_sort = mode
        self._playlist_detail_view.set_sort_mode(mode)

    def _on_genres_sort_activated(
        self, action: Gio.SimpleAction, parameter: GLib.Variant
    ) -> None:
        mode = parameter.get_string()
        action.set_state(parameter)
        self._genres_sort = mode
        self._prefs.genres_sort = mode
        self._genres_view.set_sort_mode(mode)

    def _on_composers_sort_activated(
        self, action: Gio.SimpleAction, parameter: GLib.Variant
    ) -> None:
        mode = parameter.get_string()
        action.set_state(parameter)
        self._composers_sort = mode
        self._prefs.composers_sort = mode
        self._composers_view.set_sort_mode(mode)

    # ------------------------------------------------------------------
    # Navigation & Search
    # ------------------------------------------------------------------

    def _on_navigation_selected(
        self, _sidebar: RondinoSidebar, view_id: str, payload: str
    ) -> None:
        if not self._navigating_programmatically:
            self._back_stack.clear()

        if view_id == "playlist":
            playlist = self._library.get_playlist(payload)
            if playlist is not None:
                self._playlist_detail_view.show_playlist(playlist)
                self._content_stack.set_visible_child_name("playlist")
                self._content_title.set_title(playlist.name)
        else:
            if not self._navigating_programmatically:
                if view_id == "albums":
                    self._albums_view.show_grid()
                elif view_id == "recent":
                    self._recent_view.show_grid()
                elif view_id == "home":
                    self._home_view.show_overview()
            self._content_stack.set_visible_child_name(view_id)
            self._content_title.set_title(VIEW_TITLES.get(view_id, APP_NAME))

        self._apply_search_to_view(view_id, self._active_search_query)
        self._update_contextual_sort_menu(view_id)
        self._sync_back_button()
        self._sync_zoom_controls()
        self._sync_album_detail_tint()
        self._schedule_offscreen_trim(view_id)

        if self._split_view.get_collapsed():
            self._split_view.set_show_sidebar(False)

    def _on_album_detail_changed(
        self, view: AlbumsView, in_detail: bool, album_title: str
    ) -> None:
        current = self._content_stack.get_visible_child()
        if current is not view:
            return
        name = self._content_stack.get_visible_child_name() or "albums"
        if in_detail and album_title:
            self._content_title.set_title(album_title)
        else:
            self._content_title.set_title(VIEW_TITLES.get(name, APP_NAME))
        self._update_contextual_sort_menu("album-detail" if in_detail else name)
        self._sync_back_button()
        self._sync_zoom_controls()
        self._sync_album_detail_tint()

    def _on_home_detail_changed(
        self, _view: HomeView, in_detail: bool, mix_title: str
    ) -> None:
        if (self._content_stack.get_visible_child_name() or "") != "home":
            return
        self._content_title.set_title(mix_title if (in_detail and mix_title) else _("Home"))
        self._sync_back_button()
        self._sync_zoom_controls()

    def _sync_back_button(self) -> None:
        current = self._content_stack.get_visible_child()
        in_album_detail = isinstance(current, AlbumsView) and current.visible_page_name == "detail"
        in_home_detail = isinstance(current, HomeView) and current.in_detail
        show_back = bool(self._back_stack) or in_album_detail or in_home_detail
        self._back_btn.set_visible(show_back)

        if self._back_stack:
            prev_view, prev_payload, _prev_alb = self._back_stack[-1]
            if prev_view == "playlist":
                pl = self._library.get_playlist(prev_payload)
                dest_label = pl.name if pl is not None else _("Playlist")
            else:
                dest_label = VIEW_TITLES.get(prev_view, _("Back"))
            self._back_btn.set_tooltip_text(_("Back to {dest}").format(dest=dest_label))
        else:
            self._back_btn.set_tooltip_text(_("Back"))

    def _capture_current_route(self) -> tuple[str, str, str]:
        view_id = self._content_stack.get_visible_child_name() or "albums"
        if view_id == "artists":
            return ("artists", self._artists_view._selected_artist, "")
        if view_id == "genres":
            return ("genres", self._genres_view._selected_genre, "")
        if view_id == "playlist":
            pl = self._playlist_detail_view._playlist
            return ("playlist", pl.playlist_id if pl is not None else "", "")
        if view_id in ("albums", "recent"):
            view = self._albums_view if view_id == "albums" else self._recent_view
            alb_id = (
                view._selected_album.album_id
                if view.visible_page_name == "detail" and view._selected_album is not None
                else ""
            )
            return (view_id, "", alb_id)
        return (view_id, "", "")

    def _on_header_back_clicked(self, _btn: Gtk.Button) -> None:
        if self._back_stack:
            prev_view, prev_payload, prev_alb_id = self._back_stack.pop()
            self._navigating_programmatically = True
            try:
                if prev_view == "playlist":
                    self._sidebar.select_item("playlist", prev_payload)
                else:
                    self._sidebar.select_item(prev_view)
                    if prev_view == "artists" and prev_payload:
                        self._artists_view.select_artist(prev_payload)
                    elif prev_view == "genres" and prev_payload:
                        self._genres_view.select_genre(prev_payload)
                    elif prev_view in ("albums", "recent"):
                        view = self._albums_view if prev_view == "albums" else self._recent_view
                        if prev_alb_id:
                            view.open_album_by_id(prev_alb_id)
                        else:
                            view.show_grid()
            finally:
                self._navigating_programmatically = False
            self._sync_back_button()
            return

        current = self._content_stack.get_visible_child()
        if isinstance(current, AlbumsView):
            current.show_grid()
        elif isinstance(current, HomeView) and current.in_detail:
            current.show_overview()

    def navigate_to_album(self, album_id: str) -> None:
        origin = self._capture_current_route()
        if not (origin[0] == "albums" and origin[2] == album_id):
            self._back_stack.append(origin)
        self._navigating_programmatically = True
        try:
            self._sidebar.select_item("albums")
            self._albums_view.open_album_by_id(album_id)
        finally:
            self._navigating_programmatically = False
        self._sync_back_button()

    def navigate_to_artist(self, artist_name: str) -> None:
        origin = self._capture_current_route()
        if not (origin[0] == "artists" and origin[1] == artist_name):
            self._back_stack.append(origin)
        self._navigating_programmatically = True
        try:
            self._sidebar.select_item("artists")
            self._artists_view.select_artist(artist_name)
        finally:
            self._navigating_programmatically = False
        self._sync_back_button()

    def navigate_to_genre(self, genre_name: str) -> None:
        origin = self._capture_current_route()
        if not (origin[0] == "genres" and origin[1] == genre_name):
            self._back_stack.append(origin)
        self._navigating_programmatically = True
        try:
            self._sidebar.select_item("genres")
            self._genres_view.select_genre(genre_name)
        finally:
            self._navigating_programmatically = False
        self._sync_back_button()

    def navigate_to_view(self, view_id: str) -> None:
        origin = self._capture_current_route()
        if origin[0] != view_id:
            self._back_stack.append(origin)
        self._navigating_programmatically = True
        try:
            self._sidebar.select_item(view_id)
        finally:
            self._navigating_programmatically = False
        self._sync_back_button()

    def _on_library_order_changed(self, _sidebar: RondinoSidebar, new_order: list[str]) -> None:
        self._prefs.library_order = new_order

    def _on_hidden_library_items_changed(
        self, _sidebar: RondinoSidebar, hidden_items: list[str]
    ) -> None:
        self._prefs.hidden_library_items = hidden_items

    def _on_sidebar_prefs_changed(
        self, new_order: list[str], hidden_items: list[str]
    ) -> None:
        self._sidebar.set_library_order(new_order, emit_signal=False)
        self._sidebar.set_hidden_library_items(hidden_items, emit_signal=False)

    def _open_playlist(self, playlist: Playlist) -> None:
        origin = self._capture_current_route()
        if not (origin[0] == "playlist" and origin[1] == playlist.playlist_id):
            self._back_stack.append(origin)
        self._navigating_programmatically = True
        try:
            self._sidebar.select_item("playlist", playlist.playlist_id)
        finally:
            self._navigating_programmatically = False
        self._sync_back_button()

    def _apply_search_to_view(self, view_id: str | None, query: str) -> None:
        if view_id == "home":
            self._home_view.set_search_query(query)
        elif view_id == "recent":
            self._recent_view.set_search_query(query)
        elif view_id == "artists":
            self._artists_view.set_search_query(query)
        elif view_id == "albums":
            self._albums_view.set_search_query(query)
        elif view_id == "songs":
            self._songs_view.set_search_query(query)
        elif view_id == "genres":
            self._genres_view.set_search_query(query)
        elif view_id == "composers":
            self._composers_view.set_search_query(query)
        elif view_id == "all-playlists":
            self._all_playlists_view.set_search_query(query)
        elif view_id == "playlist":
            self._playlist_detail_view.set_search_query(query)

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._active_search_query = entry.get_text()
        if self._search_debounce_id != 0:
            GLib.source_remove(self._search_debounce_id)

        def _commit() -> bool:
            self._search_debounce_id = 0
            active_view = self._content_stack.get_visible_child_name()
            self._apply_search_to_view(active_view, self._active_search_query)
            return False

        self._search_debounce_id = GLib.timeout_add(90, _commit)

    # ------------------------------------------------------------------
    # Playlist Create / Edit / Delete
    # ------------------------------------------------------------------

    def _on_create_playlist_requested(
        self, *_args: object, initial_track=None, initial_tracks=None
    ) -> None:
        tracks_to_add = (
            list(initial_tracks)
            if initial_tracks
            else ([initial_track] if initial_track is not None else [])
        )

        def on_save(name: str, desc: str, cover_id: str, cover_path: str) -> None:
            created = self._library.create_playlist(
                name=name,
                description=desc,
                cover_id=cover_id,
                cover_path=cover_path,
            )
            if tracks_to_add:
                self._library.add_tracks_to_playlist(tracks_to_add, created)
                if len(tracks_to_add) == 1:
                    self.show_toast(
                        _('Added "{track}" to "{playlist}"').format(
                            track=tracks_to_add[0].title,
                            playlist=created.name,
                        )
                    )
                else:
                    self.show_toast(
                        _('Added {count} tracks to "{playlist}"').format(
                            count=len(tracks_to_add),
                            playlist=created.name,
                        )
                    )
            else:
                self.show_toast(_('Playlist "{name}" created').format(name=created.name))

        dialog = PlaylistEditorDialog(
            parent=self,
            playlist=None,
            on_save=on_save,
            initial_tracks=tracks_to_add or None,
        )
        dialog.present(self)

    def _on_create_smart_playlist_requested(self, *_args: object) -> None:
        def on_save(name: str, spec, desc: str, cover_id: str, cover_path: str) -> None:
            created = self._library.create_smart_playlist(
                name=name,
                smart_spec=spec,
                description=desc,
                cover_id=cover_id,
                cover_path=cover_path,
            )
            count = len(created.tracks)
            word = n_("track", "tracks", count)
            self.show_toast(
                _('Smart playlist "{name}" created ({count} {word})').format(
                    name=created.name, count=count, word=word
                )
            )

        dialog = SmartPlaylistDialog(
            parent=self,
            library=self._library,
            playlist=None,
            on_save=on_save,
        )
        dialog.present(self)

    def open_edit_playlist_dialog(self, playlist: Playlist) -> None:
        if playlist.is_favorites:
            return
        if playlist.is_smart:
            def on_save_smart(name: str, spec, desc: str, cover_id: str, cover_path: str) -> None:
                self._library.update_smart_playlist(
                    playlist=playlist,
                    name=name,
                    smart_spec=spec,
                    description=desc,
                    cover_id=cover_id,
                    cover_path=cover_path,
                )
                if self._content_stack.get_visible_child_name() == "playlist":
                    self._content_title.set_title(playlist.name)
                self.show_toast(_('Smart playlist "{name}" updated').format(name=playlist.name))

            dialog = SmartPlaylistDialog(
                parent=self,
                library=self._library,
                playlist=playlist,
                on_save=on_save_smart,
                on_delete=self.confirm_delete_playlist,
            )
            dialog.present(self)
            return

        def on_save(name: str, desc: str, cover_id: str, cover_path: str) -> None:
            self._library.update_playlist(
                playlist=playlist,
                name=name,
                description=desc,
                cover_id=cover_id,
                cover_path=cover_path,
            )
            if self._content_stack.get_visible_child_name() == "playlist":
                self._content_title.set_title(playlist.name)
            self.show_toast(_('Playlist "{name}" updated').format(name=playlist.name))

        dialog = PlaylistEditorDialog(
            parent=self,
            playlist=playlist,
            on_save=on_save,
            on_delete=self.confirm_delete_playlist,
        )
        dialog.present(self)

    def confirm_delete_playlist(self, playlist: Playlist) -> None:
        if playlist.is_favorites:
            return
        alert = Adw.AlertDialog(
            heading=_('Delete "{name}"?').format(name=playlist.name),
            body=_("The playlist will be removed, but its songs stay in your library."),
        )
        alert.add_response("cancel", _("Cancel"))
        alert.add_response("delete", _("Delete"))
        alert.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        alert.set_default_response("cancel")
        alert.set_close_response("cancel")

        def on_response(_dlg: Adw.AlertDialog, response: str) -> None:
            if response == "delete":
                name = playlist.name
                if self._library.delete_playlist(playlist):
                    self.show_toast(_('Playlist "{name}" deleted').format(name=name))

        alert.connect("response", on_response)
        alert.present(self)

    def _on_sidebar_play_playlist(self, _sidebar: RondinoSidebar, playlist_id: str) -> None:
        pl = self._library.get_playlist(playlist_id)
        if pl is not None and pl.tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(pl.tracks, start_index=0, autoplay=True)
            self._library.record_recent_playback(playlist=pl)

    def _on_sidebar_edit_playlist(self, _sidebar: RondinoSidebar, playlist_id: str) -> None:
        pl = self._library.get_playlist(playlist_id)
        if pl is not None:
            self.open_edit_playlist_dialog(pl)

    def _on_sidebar_delete_playlist(self, _sidebar: RondinoSidebar, playlist_id: str) -> None:
        pl = self._library.get_playlist(playlist_id)
        if pl is not None:
            self.confirm_delete_playlist(pl)

    def _on_sidebar_create_folder(
        self, _sidebar: RondinoSidebar, initial_playlist_id: str
    ) -> None:
        self._open_create_folder_dialog(initial_playlist_id=initial_playlist_id)

    def _open_create_folder_dialog(self, initial_playlist_id: str = "") -> None:
        alert = Adw.AlertDialog(
            heading=_("New Playlist Folder"),
            body=_("Group related playlists together in the sidebar."),
        )
        entry = Gtk.Entry(placeholder_text=_("e.g. Workout, Focus, Chill…"))
        entry.set_activates_default(True)
        alert.set_extra_child(entry)
        alert.add_response("cancel", _("Cancel"))
        alert.add_response("create", _("Create"))
        alert.set_response_appearance("create", Adw.ResponseAppearance.SUGGESTED)
        alert.set_default_response("create")
        alert.set_close_response("cancel")

        def _on_resp(_dlg: Adw.AlertDialog, resp: str) -> None:
            if resp == "create":
                name = entry.get_text().strip()
                if name:
                    folder = self._library.create_folder(name)
                    if initial_playlist_id:
                        pl = self._library.get_playlist(initial_playlist_id)
                        if pl is not None:
                            self._library.move_playlist_to_folder(pl, folder.folder_id)
                    self.show_toast(_('Folder "{name}" created').format(name=folder.name))

        alert.connect("response", _on_resp)
        alert.present(self)
        entry.grab_focus()

    def _on_sidebar_rename_folder(self, _sidebar: RondinoSidebar, folder_id: str) -> None:
        folder = self._library.get_folder(folder_id)
        if folder is None:
            return
        alert = Adw.AlertDialog(
            heading=_("Rename Folder"),
            body=_('Enter a new name for "{name}".').format(name=folder.name),
        )
        entry = Gtk.Entry(text=folder.name)
        entry.set_activates_default(True)
        alert.set_extra_child(entry)
        alert.add_response("cancel", _("Cancel"))
        alert.add_response("save", _("Save"))
        alert.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        alert.set_default_response("save")
        alert.set_close_response("cancel")

        def _on_resp(_dlg: Adw.AlertDialog, resp: str) -> None:
            if resp == "save":
                new_name = entry.get_text().strip()
                if new_name:
                    self._library.rename_folder(folder, new_name)
                    self.show_toast(_('Folder renamed to "{name}"').format(name=new_name))

        alert.connect("response", _on_resp)
        alert.present(self)
        entry.grab_focus()

    def _on_sidebar_delete_folder(self, _sidebar: RondinoSidebar, folder_id: str) -> None:
        folder = self._library.get_folder(folder_id)
        if folder is None:
            return
        alert = Adw.AlertDialog(
            heading=_('Delete folder "{name}"?').format(name=folder.name),
            body=_("Playlists inside will move back to the sidebar. No songs will be deleted."),
        )
        alert.add_response("cancel", _("Cancel"))
        alert.add_response("delete", _("Delete Folder"))
        alert.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        alert.set_default_response("cancel")
        alert.set_close_response("cancel")

        def _on_resp(_dlg: Adw.AlertDialog, resp: str) -> None:
            if resp == "delete":
                name = folder.name
                if self._library.delete_folder(folder):
                    self.show_toast(_('Folder "{name}" deleted').format(name=name))

        alert.connect("response", _on_resp)
        alert.present(self)

    # ------------------------------------------------------------------
    # Keyboard Shortcuts & Lifecycle
    # ------------------------------------------------------------------

    def _on_key_pressed(
        self,
        _controller: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        focus = self.get_focus()
        in_text_input = isinstance(focus, (Gtk.Editable, Gtk.Text))

        if ctrl and keyval in (Gdk.KEY_f, Gdk.KEY_F):
            self._search_bar.set_search_mode(True)
            self._search_entry.grab_focus()
            return True

        if ctrl and keyval in (Gdk.KEY_l, Gdk.KEY_L):
            if self._in_now_playing:
                btn = self._fullscreen_view._lyrics_btn
                if btn.get_sensitive():
                    btn.set_active(not btn.get_active())
            else:
                t = self._floating_player.lyrics_toggle
                if t.get_sensitive():
                    t.set_active(not t.get_active())
            return True

        if ctrl and keyval in (Gdk.KEY_u, Gdk.KEY_U):
            if self._in_now_playing:
                btn = self._fullscreen_view._queue_btn
                btn.set_active(not btn.get_active())
            else:
                t = self._floating_player.queue_toggle
                t.set_active(not t.get_active())
            return True

        if ctrl and keyval in (Gdk.KEY_n, Gdk.KEY_N):
            self._on_create_playlist_requested()
            return True

        if ctrl and keyval == Gdk.KEY_comma:
            self._open_preferences_dialog()
            return True

        if ctrl and keyval in (Gdk.KEY_w, Gdk.KEY_W):
            self.close()
            return True

        if keyval == Gdk.KEY_F5 or (ctrl and keyval in (Gdk.KEY_r, Gdk.KEY_R)):
            self._on_rescan_library()
            return True

        if ctrl and keyval in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
            self.step_zoom(1)
            return True

        if ctrl and keyval in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            self.step_zoom(-1)
            return True

        if ctrl and keyval in (Gdk.KEY_0, Gdk.KEY_KP_0):
            if (self._content_stack.get_visible_child_name() or "") != "home":
                self.set_zoom_level("medium")
            return True

        if ctrl and keyval == Gdk.KEY_Right:
            self._player.next_track()
            return True

        if ctrl and keyval == Gdk.KEY_Left:
            self._player.previous_track()
            return True

        if keyval == Gdk.KEY_F11:
            if self._in_now_playing:
                self.toggle_os_fullscreen()
            else:
                self.open_now_playing(fullscreen=True)
            return True

        if keyval == Gdk.KEY_Escape:
            if self.is_fullscreen():
                self.unfullscreen()
                return True
            if self._in_now_playing:
                self.close_now_playing()
                return True
            if self._right_drawer.get_show_sidebar():
                self._right_drawer.set_show_sidebar(False)
                return True

        if keyval == Gdk.KEY_space and not in_text_input:
            if self._player.current_track is None and self._library.tracks:
                self._player.set_queue(self._library.tracks, start_index=0, autoplay=True)
            else:
                self._player.toggle_play_pause()
            return True

        return False

    # ------------------------------------------------------------------
    # External Files (Open-With, Drag & Drop), M3U Import & Replay Stats
    # ------------------------------------------------------------------

    def _build_drop_overlay(self) -> Gtk.Widget:
        backdrop = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.FILL,
            hexpand=True,
            vexpand=True,
            can_target=False,
            visible=False,
        )
        backdrop.add_css_class("rondino-drop-overlay")

        card = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            hexpand=True,
            vexpand=True,
            can_target=False,
        )
        card.add_css_class("rondino-drop-card")

        ico = Gtk.Image.new_from_icon_name("folder-music-symbolic")
        ico.set_pixel_size(48)
        ico.add_css_class("accent")

        self._drop_overlay_title = Gtk.Label(label=_("Drop to add to library"))
        self._drop_overlay_title.add_css_class("title-2")

        self._drop_overlay_sub = Gtk.Label(
            label=_("Songs and lyrics (.lrc) will be organized into Rondino/Music/Artist/Album")
        )
        self._drop_overlay_sub.add_css_class("dim-label")

        card.append(ico)
        card.append(self._drop_overlay_title)
        card.append(self._drop_overlay_sub)
        backdrop.append(card)
        return backdrop

    @staticmethod
    def _on_files_drop_accept(_target: Gtk.DropTarget, drop: Gdk.Drop) -> bool:
        formats = drop.get_formats()
        return formats.contain_gtype(Gdk.FileList.__gtype__) or formats.contain_gtype(
            Gio.File.__gtype__
        )

    def _on_files_drop_enter(
        self, _target: Gtk.DropTarget, _x: float, _y: float
    ) -> Gdk.DragAction:
        if self._prefs.copy_on_drop:
            self._drop_overlay_title.set_label(_("Drop to add to library"))
            self._drop_overlay_sub.set_label(
                _("Songs and lyrics (.lrc) will be organized into Rondino/Music/Artist/Album")
            )
        else:
            self._drop_overlay_title.set_label(_("Drop to play"))
            self._drop_overlay_sub.set_label(_("Tracks will start playing immediately"))
        self._drop_overlay.set_visible(True)
        return Gdk.DragAction.COPY

    def _on_files_drop_leave(self, _target: Gtk.DropTarget) -> None:
        self._drop_overlay.set_visible(False)

    def _on_files_dropped(self, _target: Gtk.DropTarget, value: object, _x: float, _y: float) -> bool:
        self._drop_overlay.set_visible(False)
        paths: list[Path] = []
        if isinstance(value, Gdk.FileList):
            for f in value.get_files():
                if f is not None and f.get_path():
                    paths.append(Path(f.get_path()))
        elif isinstance(value, Gio.File):
            if value.get_path():
                paths.append(Path(value.get_path()))
        if not paths:
            return False

        if self._prefs.copy_on_drop:
            self._handle_dropped_paths_import(paths)
        else:
            self.open_external_paths(paths)
        return True

    def _show_m3u_import_toast(self, playlist_name: str, matched: int, missing: int) -> None:
        word = n_("track", "tracks", matched)
        if missing:
            miss_txt = n_("1 not found", "{count} not found", missing).format(count=missing)
            self.show_toast(
                _('Imported "{name}" ({count} {word}, {missing})').format(
                    name=playlist_name, count=matched, word=word, missing=miss_txt
                )
            )
        else:
            self.show_toast(
                _('Imported "{name}" ({count} {word})').format(
                    name=playlist_name, count=matched, word=word
                )
            )

    def _handle_dropped_paths_import(self, paths: list[Path]) -> None:
        """Import dropped playlists (.m3u/.m3u8) and copy dropped audio (+ .lrc) into the library."""
        m3u_files = [p for p in paths if p.is_file() and p.suffix.lower() in (".m3u", ".m3u8")]
        other_paths = [
            p for p in paths
            if p not in m3u_files and not (p.is_file() and p.suffix.lower() == ".lrc")
        ]

        for m3u_path in m3u_files:
            pl, matched, missing = self._library.import_m3u_playlist(m3u_path)
            if pl is not None:
                self._show_m3u_import_toast(pl.name, matched, missing)
                self._sidebar.select_item("playlist", pl.playlist_id)
            else:
                self.show_toast(
                    _('No valid tracks found in "{name}"').format(name=m3u_path.name)
                )

        if not other_paths:
            return

        def _on_imported(_copied: list[Path], imported_count: int, already_count: int) -> None:
            if imported_count == 1:
                self.show_toast(_("Added 1 song to library"))
            elif imported_count > 1:
                self.show_toast(
                    _("Added {count} songs to library").format(count=imported_count)
                )
            elif already_count == 1:
                self.show_toast(_("This song is already in your library"))
            elif already_count > 1:
                self.show_toast(_("These songs are already in your library"))
            elif not m3u_files:
                self.show_toast(_("No compatible audio files found"))

        self._library.import_external_audio_paths_async(other_paths, on_done=_on_imported)

    def open_external_paths(self, paths: list[Path]) -> None:
        """Open audio files, folders, or M3U/M3U8 playlists opened from the desktop (play immediately)."""
        m3u_files = [p for p in paths if p.is_file() and p.suffix.lower() in (".m3u", ".m3u8")]
        other_paths = [p for p in paths if p not in m3u_files]

        for m3u_path in m3u_files:
            pl, matched, missing = self._library.import_m3u_playlist(m3u_path)
            if pl is not None:
                self._show_m3u_import_toast(pl.name, matched, missing)
                self._sidebar.select_item("playlist", pl.playlist_id)
            else:
                self.show_toast(
                    _('No valid tracks found in "{name}"').format(name=m3u_path.name)
                )

        if other_paths:
            tracks = self._library.load_external_audio_paths(other_paths)
            if tracks:
                self._player.set_queue(tracks, start_index=0, autoplay=True)
                if len(tracks) == 1:
                    self.show_toast(_('Playing "{title}"').format(title=tracks[0].title))
                else:
                    self.show_toast(_("Playing {count} tracks").format(count=len(tracks)))
            elif not m3u_files:
                self.show_toast(_("No compatible audio files found"))

    def _open_import_m3u_dialog(self) -> None:
        dlg = Gtk.FileDialog(title=_("Import Playlist"))
        filt = Gtk.FileFilter()
        filt.set_name(_("M3U Playlists"))
        filt.add_pattern("*.m3u")
        filt.add_pattern("*.m3u8")
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(filt)
        dlg.set_filters(store)

        def _done(source: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                gfile = source.open_finish(res)
            except Exception:
                return
            if gfile is None:
                return
            path_str = gfile.get_path()
            if path_str:
                self.open_external_paths([Path(path_str)])

        dlg.open(self, None, _done)

    # ------------------------------------------------------------------
    # Windowed 'Tocando Agora' View & Optional OS Fullscreen
    # ------------------------------------------------------------------

    def _on_window_fullscreened_changed(self, *_args: object) -> None:
        if hasattr(self, "_fullscreen_view"):
            self._fullscreen_view.set_fullscreen_active(self.is_fullscreen())

    def _on_stage_navigate_album(self, _view: object, album_id: str) -> None:
        self.close_now_playing()
        if album_id:
            self.navigate_to_album(album_id)

    def open_now_playing(self, *, fullscreen: bool = False) -> None:
        if not self._in_now_playing:
            dismiss_active_context_menu(self)
            self._floating_player.dismiss_popovers()
            if hasattr(self, "_menu_btn"):
                self._menu_btn.popdown()
            if self._right_drawer.get_show_sidebar():
                self._right_drawer.set_show_sidebar(False)
            self._in_now_playing = True
            self._stage_stack.set_visible_child_name("stage")
        if fullscreen and not self.is_fullscreen():
            self.fullscreen()

    def close_now_playing(self) -> None:
        if self.is_fullscreen():
            self.unfullscreen()
        if not self._in_now_playing:
            return
        self._in_now_playing = False
        self._fullscreen_view.pause_animations()
        self._stage_stack.set_visible_child_name("main")

    def toggle_os_fullscreen(self) -> None:
        if self.is_fullscreen():
            self.unfullscreen()
        else:
            self.fullscreen()

    def _start_background_prewarm(self) -> None:
        """Keep startup lean: views populate on demand with lazy scroll instead of prebuilding thousands of offscreen widgets."""
        self._cancel_background_prewarm()

    def _schedule_offscreen_trim(self, active_view_id: str) -> None:
        """Release offscreen widget trees & textures from inactive heavy views shortly after leaving them."""
        if self._offscreen_trim_timer != 0:
            GLib.source_remove(self._offscreen_trim_timer)
            self._offscreen_trim_timer = 0

        def _trim() -> bool:
            self._offscreen_trim_timer = 0
            if self._is_shutdown:
                return False
            current = self._content_stack.get_visible_child_name() or active_view_id
            for name, view in (
                ("albums", self._albums_view),
                ("recent", self._recent_view),
                ("artists", self._artists_view),
                ("songs", self._songs_view),
                ("genres", self._genres_view),
                ("composers", self._composers_view),
            ):
                if name != current and hasattr(view, "release_offscreen_widgets"):
                    view.release_offscreen_widgets()
            trim_texture_cache(10 * 1024 * 1024)
            return False

        self._offscreen_trim_timer = GLib.timeout_add(
            2500, _trim, priority=GLib.PRIORITY_LOW
        )

    def _cancel_background_prewarm(self) -> None:
        for tid in self._prewarm_timers:
            GLib.source_remove(tid)
        self._prewarm_timers.clear()
        if self._offscreen_trim_timer != 0:
            GLib.source_remove(self._offscreen_trim_timer)
            self._offscreen_trim_timer = 0
        if hasattr(self, "_home_view"):
            self._home_view.cancel_background_prewarm()

    def enter_background_mode(self) -> None:
        """Hide the main window cleanly while keeping playback & MPRIS2 controls active."""
        if self._in_now_playing:
            self.close_now_playing()
        self._cancel_background_prewarm()
        dismiss_active_context_menu(self)
        self._floating_player.dismiss_popovers()
        if hasattr(self, "_menu_btn"):
            self._menu_btn.popdown()
        self._lyrics_panel.pause_animations()
        self._home_view.pause_animations()
        self._fullscreen_view.pause_animations()
        self.set_focus(None)

        if not self._in_background:
            app = self.get_application()
            if app is not None:
                app.hold()
            self._in_background = True
        self.set_visible(False)
        # Release the Wayland GdkSurface/GdkFrameClock so re-presenting later never hits
        # GTK 4.24's GDK_FRAME_PREPARING throttling-hint warning, while preserving the widget tree.
        self.unrealize()
        for view in (
            self._albums_view,
            self._recent_view,
            self._artists_view,
            self._songs_view,
            self._genres_view,
            self._composers_view,
        ):
            if hasattr(view, "release_offscreen_widgets"):
                view.release_offscreen_widgets()
        trim_texture_cache(4 * 1024 * 1024)
        gc.collect()
        self._update_background_portal_status()

    def restore_from_background(self) -> None:
        """Restore the hidden window cleanly and release the background application hold."""
        if self._in_background:
            self._in_background = False
            app = self.get_application()
            if app is not None:
                app.release()
        self.present()

    def _update_background_portal_status(self) -> None:
        """Best-effort async XDG Background Portal status for GNOME Quick Settings."""
        track = self._player.current_track
        if track is not None:
            status_msg = (
                _("Playing {title} — {artist}").format(title=track.title, artist=track.artist)
                if self._player.is_playing
                else _("Paused: {title} — {artist}").format(
                    title=track.title, artist=track.artist
                )
            )
        else:
            status_msg = _("Running in background")

        def _on_bus_ready(_src, res) -> None:
            try:
                bus = Gio.bus_get_finish(res)
                bus.call(
                    "org.freedesktop.portal.Desktop",
                    "/org/freedesktop/portal/desktop",
                    "org.freedesktop.portal.Background",
                    "SetStatus",
                    GLib.Variant("(a{sv})", ({"message": GLib.Variant("s", status_msg)},)),
                    None,
                    Gio.DBusCallFlags.NONE,
                    1000,
                    None,
                    None,
                )
            except Exception:
                pass

        try:
            Gio.bus_get(Gio.BusType.SESSION, None, _on_bus_ready)
        except Exception:
            pass

    def prepare_for_quit(self) -> None:
        """Release any background hold and mark window for full shutdown."""
        self._force_quit = True
        if self._in_background:
            self._in_background = False
            app = self.get_application()
            if app is not None:
                app.release()

    def shutdown(self) -> None:
        if self._is_shutdown:
            return
        self._is_shutdown = True
        if self._prefs.restore_session_on_startup:
            q = self._player.queue
            cur_idx = self._player.current_index
            uris: list[str] = []
            mapped_idx = 0
            for idx, trk in enumerate(q):
                if trk.uri:
                    if idx == cur_idx:
                        mapped_idx = len(uris)
                    uris.append(trk.uri)
            self._prefs.save_playback_session(
                uris=uris,
                current_index=mapped_idx,
                position=self._player.position,
                shuffle=self._player.shuffle,
                repeat_mode=self._player.repeat_mode,
            )
        if self._search_debounce_id != 0:
            GLib.source_remove(self._search_debounce_id)
            self._search_debounce_id = 0
        self._cancel_background_prewarm()
        self._lyrics_panel.pause_animations()
        self._home_view.pause_animations()
        self._fullscreen_view.pause_animations()
        if hasattr(self, "_album_tint_backdrop"):
            self._album_tint_backdrop.pause_animation()
        if hasattr(self, "_drawer_tint_backdrop"):
            self._drawer_tint_backdrop.pause_animation()
        self._mpris.shutdown()
        self._player.shutdown()
        self._library.shutdown()
        get_playlist_cover_manager().shutdown()
        shutdown_artwork_pool()

    def _on_close_request(self, _window: Gtk.Window) -> bool:
        if (
            not self._force_quit
            and self._prefs.background_playback
            and self._player.current_track is not None
        ):
            self.enter_background_mode()
            return True
        self.shutdown()
        return False
