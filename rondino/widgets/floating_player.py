"""Responsive translucent floating bottom player bar (Apple Music + Libadwaita)."""

from __future__ import annotations

import colorsys

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("GLib", "2.0")
gi.require_version("GObject", "2.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, GLib, GObject, Graphene, Gsk, Gtk, Pango

from rondino.artwork import load_item_cover_async
from rondino.cover_generator import RGB, normalize_surface_palette, tune_surface_color
from rondino.library import LibraryManager
from rondino.models import Track, format_duration, format_remaining
from rondino.player import PlayerController
from rondino.widgets.audio_quality_badge import AudioQualityBadge
from rondino.widgets.content_badge import ContentRatingBadge


_BAR_TINT_TRANSITION_SECONDS = 0.65


class _FloatingBarTintLayer(Gtk.Widget):
    """GPU-rendered smooth color-morphing gradient wash behind FloatingPlayerBar controls."""

    def __init__(self) -> None:
        super().__init__(hexpand=True, vexpand=True, can_target=False)
        self._style_manager = Adw.StyleManager.get_default()
        self._style_manager.connect("notify::dark", lambda *_a: self.queue_draw())

        self._from_c0: RGB = (0.2, 0.2, 0.2)
        self._from_c1: RGB = (0.2, 0.2, 0.2)
        self._from_c2: RGB = (0.2, 0.2, 0.2)
        self._from_alpha: float = 0.0

        self._to_c0: RGB = (0.2, 0.2, 0.2)
        self._to_c1: RGB = (0.2, 0.2, 0.2)
        self._to_c2: RGB = (0.2, 0.2, 0.2)
        self._to_alpha: float = 0.0

        self._cur_c0: RGB = (0.2, 0.2, 0.2)
        self._cur_c1: RGB = (0.2, 0.2, 0.2)
        self._cur_c2: RGB = (0.2, 0.2, 0.2)
        self._cur_alpha: float = 0.0

        self._progress: float = 1.0
        self._tick_id: int = 0
        self._last_time_us: int = 0
        self._cached_colors: tuple[bool, RGB, RGB, RGB] | None = None

        self.connect("map", lambda *_a: self._sync_tick())
        self.connect("unmap", lambda *_a: self._stop_tick())

    def set_palette(self, palette: list[RGB] | None, *, animate: bool = True) -> None:
        has_pal = bool(palette and len(palette) >= 2)
        if has_pal:
            norm = normalize_surface_palette(palette)
            new_c0 = norm[1]  # primary
            new_c1 = norm[2]  # secondary
            new_c2 = norm[0]  # base
            new_alpha = 1.0
        else:
            new_c0 = self._cur_c0
            new_c1 = self._cur_c1
            new_c2 = self._cur_c2
            new_alpha = 0.0

        if not animate or not self.get_mapped():
            self._from_c0 = self._to_c0 = self._cur_c0 = new_c0
            self._from_c1 = self._to_c1 = self._cur_c1 = new_c1
            self._from_c2 = self._to_c2 = self._cur_c2 = new_c2
            self._from_alpha = self._to_alpha = self._cur_alpha = new_alpha
            self._progress = 1.0
            self._cached_colors = None
            self.queue_draw()
            return

        if self._cur_alpha <= 0.01 and new_alpha > 0.0:
            self._from_c0 = new_c0
            self._from_c1 = new_c1
            self._from_c2 = new_c2
        else:
            self._from_c0 = self._cur_c0
            self._from_c1 = self._cur_c1
            self._from_c2 = self._cur_c2
        self._from_alpha = self._cur_alpha
        self._to_c0 = new_c0
        self._to_c1 = new_c1
        self._to_c2 = new_c2
        self._to_alpha = new_alpha
        self._progress = 0.0
        self._sync_tick()
        self.queue_draw()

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

        self._progress = min(1.0, self._progress + dt / _BAR_TINT_TRANSITION_SECONDS)
        inv = 1.0 - self._progress
        t = 1.0 - inv * inv * inv

        self._cur_c0 = (
            self._from_c0[0] + (self._to_c0[0] - self._from_c0[0]) * t,
            self._from_c0[1] + (self._to_c0[1] - self._from_c0[1]) * t,
            self._from_c0[2] + (self._to_c0[2] - self._from_c0[2]) * t,
        )
        self._cur_c1 = (
            self._from_c1[0] + (self._to_c1[0] - self._from_c1[0]) * t,
            self._from_c1[1] + (self._to_c1[1] - self._from_c1[1]) * t,
            self._from_c1[2] + (self._to_c1[2] - self._from_c1[2]) * t,
        )
        self._cur_c2 = (
            self._from_c2[0] + (self._to_c2[0] - self._from_c2[0]) * t,
            self._from_c2[1] + (self._to_c2[1] - self._from_c2[1]) * t,
            self._from_c2[2] + (self._to_c2[2] - self._from_c2[2]) * t,
        )
        self._cur_alpha = self._from_alpha + (self._to_alpha - self._from_alpha) * t
        self._cached_colors = None
        self.queue_draw()

        if self._progress >= 1.0:
            self._tick_id = 0
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        if self._cur_alpha <= 0.005:
            return
        w = float(self.get_width())
        h = float(self.get_height())
        if w <= 0 or h <= 0:
            return

        is_dark = self._style_manager.get_dark()
        cached = self._cached_colors
        if cached is None or cached[0] != is_dark:
            c_p = tune_surface_color(
                self._cur_c0, is_dark=is_dark, sat_mult=1.15, val_cap=0.68, val_floor=0.30
            )
            c_s = tune_surface_color(
                self._cur_c1, is_dark=is_dark, sat_mult=1.18, val_cap=0.62, val_floor=0.26
            )
            c_b = tune_surface_color(
                self._cur_c2, is_dark=is_dark, sat_mult=0.90, val_cap=0.26, val_floor=0.12
            )
            cached = (is_dark, c_p, c_s, c_b)
            self._cached_colors = cached
        pr, pg, pb = cached[1]
        sr, sg, sb = cached[2]
        br, bg, bb = cached[3]

        a = self._cur_alpha
        if is_dark:
            a0, a1, a2 = 0.44 * a, 0.34 * a, 0.28 * a
        else:
            a0, a1, a2 = 0.28 * a, 0.20 * a, 0.10 * a

        rect = Graphene.Rect().init(0.0, 0.0, w, h)
        p0 = Graphene.Point().init(0.0, 0.0)
        p1 = Graphene.Point().init(w, h * 0.28)

        s0 = Gsk.ColorStop()
        s0.offset = 0.0
        s0.color = Gdk.RGBA(red=pr, green=pg, blue=pb, alpha=a0)
        s1 = Gsk.ColorStop()
        s1.offset = 0.54
        s1.color = Gdk.RGBA(red=sr, green=sg, blue=sb, alpha=a1)
        s2 = Gsk.ColorStop()
        s2.offset = 1.0
        s2.color = Gdk.RGBA(red=br, green=bg, blue=bb, alpha=a2)
        snapshot.append_linear_gradient(rect, p0, p1, [s0, s1, s2])


def _volume_icon_name(volume: float) -> str:
    if volume <= 0.01:
        return "audio-volume-muted-symbolic"
    if volume < 0.34:
        return "audio-volume-low-symbolic"
    if volume < 0.67:
        return "audio-volume-medium-symbolic"
    return "audio-volume-high-symbolic"


class FloatingPlayerBar(Adw.BreakpointBin):
    """Detached floating bottom player bar that adapts smoothly to its allocated width.

    - Uses Adw.BreakpointBin to adapt directly to the content pane width so it never
      clips or forces Adw.OverlaySplitView to overflow at narrow or intermediate widths.
    - Symmetric 3-zone layout keeps transport controls dead-center at all widths.
    - Compact horizontal volume popover instead of GTK's tall VolumeButton popup.
    - Lyrics toggle automatically disabled when the active track has no lyrics.
    """

    __gsignals__ = {
        "now-playing-requested": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "favorite-toggled": (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
    }

    COVER_SIZE = 40

    def __init__(self, player: PlayerController, library: LibraryManager) -> None:
        super().__init__(
            width_request=360,
            height_request=56,
            hexpand=False,
            vexpand=False,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.END,
            margin_start=12,
            margin_end=12,
            margin_bottom=22,
        )
        # Allow the floating bar's drop-shadow to extend unclipped on all 4 sides
        self.set_overflow(Gtk.Overflow.VISIBLE)
        self._player = player
        self._library = library
        self._compact_tier = 0
        self._updating_scale = False
        self._is_scrubbing = False
        self._commit_idle_id = 0
        self._pending_scrub_value = 0.0
        self._syncing_volume = False
        self._last_nonzero_volume = 0.8
        self._tick_id: int = 0
        self._anchor_pos: float = 0.0
        self._anchor_duration: float = 0.0
        self._anchor_time_us: int = GLib.get_monotonic_time()

        # Outer shadow wrapper (no overflow:hidden) separated from inner rounded bar
        # so the drop-shadow renders cleanly on top, bottom, left, and right.
        shadow_wrap = Gtk.Box(hexpand=True, valign=Gtk.Align.CENTER)
        shadow_wrap.add_css_class("floating-player-shadow")
        self.set_child(shadow_wrap)

        # Outer rounded bar container clipping the GPU tint layer cleanly to its 16px corners
        self._bar_overlay = Gtk.Overlay(
            hexpand=True,
            valign=Gtk.Align.CENTER,
            overflow=Gtk.Overflow.HIDDEN,
        )
        self._bar_overlay.add_css_class("floating-player-bar")
        self._tint_layer = _FloatingBarTintLayer()
        self._bar_overlay.set_child(self._tint_layer)
        shadow_wrap.append(self._bar_overlay)

        # Symmetric 3-slot Box + horizontal SizeGroup on start & end slots:
        # guarantees transport controls stay DEAD-CENTER (0px drift) at EVERY
        # window width while the left track title ellipsizes smoothly!
        self._bar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            hexpand=True,
            valign=Gtk.Align.CENTER,
        )
        self._bar.add_css_class("floating-player-inner")
        self._bar_overlay.add_overlay(self._bar)
        self._bar_overlay.set_measure_overlay(self._bar, True)

        start_slot = self._build_start_section()
        center_slot = self._build_center_section()
        end_slot = self._build_end_section()

        self._side_size_group = Gtk.SizeGroup.new(Gtk.SizeGroupMode.HORIZONTAL)
        self._side_size_group.add_widget(start_slot)
        self._side_size_group.add_widget(end_slot)

        self._bar.append(start_slot)
        self._bar.append(center_slot)
        self._bar.append(end_slot)

        # Self-contained breakpoints based on the bar's own allocated width:
        #   <= 780sp: compact scrubber + hide audio-quality badge (prevents SizeGroup overflow on Hi-Res tracks)
        #   <= 560sp: ultra-compact (for narrow / tiling windows; hides timestamps & shuffle/repeat)
        for max_w, tier in ((780, 1), (560, 2)):
            bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(f"max-width: {max_w}sp"))
            bp.add_setter(self, "compact-tier", tier)
            self.add_breakpoint(bp)

        # Connect player & library signals
        self._player.connect("track-changed", self._on_track_changed)
        self._player.connect("state-changed", self._on_state_changed)
        self._player.connect("progress-changed", self._on_progress_changed)
        self._player.connect("seeked", self._on_seeked)
        self._player.connect("volume-changed", self._on_player_volume_changed)
        self._player.connect("shuffle-changed", self._on_shuffle_changed)
        self._player.connect("repeat-changed", self._on_repeat_changed)
        self._library.connect("favorite-changed", self._on_favorite_changed)
        self._library.connect("track-updated", self._on_track_updated)
        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)

        self._sync_volume_ui(self._player.volume)

    def do_measure(
        self, orientation: Gtk.Orientation, for_size: int
    ) -> tuple[int, int, int, int]:
        mn, nat, mn_b, nat_b = Adw.BreakpointBin.do_measure(self, orientation, for_size)
        if orientation == Gtk.Orientation.HORIZONTAL:
            # Cap natural width at 920px so halign=CENTER allocates ONLY the bar itself,
            # leaving empty space on both sides 100% click-through in wide/fullscreen windows.
            nat = max(mn, 920)
        return mn, nat, mn_b, nat_b

    @GObject.Property(type=int, default=0)
    def compact_tier(self) -> int:
        return self._compact_tier

    @compact_tier.setter
    def compact_tier(self, value: int) -> None:
        if self._compact_tier == value:
            return
        self._compact_tier = value
        if value == 0:
            self._bar_overlay.remove_css_class("compact-bar")
            self._bar.set_spacing(8)
            self._scale.set_size_request(210, -1)
            self._quality_badge_slot.set_visible(True)
            self._elapsed_lbl.set_visible(True)
            self._remaining_lbl.set_visible(True)
            self._shuffle_btn.set_visible(True)
            self._repeat_btn.set_visible(True)
        elif value == 1:
            self._bar_overlay.add_css_class("compact-bar")
            self._bar.set_spacing(6)
            self._scale.set_size_request(112, -1)
            self._quality_badge_slot.set_visible(False)
            self._elapsed_lbl.set_visible(True)
            self._remaining_lbl.set_visible(True)
            self._shuffle_btn.set_visible(True)
            self._repeat_btn.set_visible(True)
        else:
            self._bar_overlay.add_css_class("compact-bar")
            self._bar.set_spacing(6)
            self._scale.set_size_request(88, -1)
            self._quality_badge_slot.set_visible(False)
            self._elapsed_lbl.set_visible(False)
            self._remaining_lbl.set_visible(False)
            self._shuffle_btn.set_visible(False)
            self._repeat_btn.set_visible(False)

    @property
    def lyrics_toggle(self) -> Gtk.ToggleButton:
        return self._lyrics_toggle

    @property
    def queue_toggle(self) -> Gtk.ToggleButton:
        return self._queue_toggle

    def set_tinted(self, enabled: bool) -> None:
        if enabled:
            self._bar_overlay.add_css_class("has-track-tint")
        else:
            self._bar_overlay.remove_css_class("has-track-tint")

    def set_tint_palette(self, palette: list[RGB] | None, *, animate: bool = True) -> None:
        self._tint_layer.set_palette(palette, animate=animate)

    def dismiss_popovers(self) -> None:
        if self._volume_popover.get_visible():
            self._volume_popover.popdown()

    def _on_map(self, _widget: Gtk.Widget) -> None:
        if self._player.current_track is not None and not self._is_scrubbing:
            dur = float(max(self._player.duration, self._player.current_track.duration, 0))
            self._set_progress_anchor(self._player.position, dur)
            if dur > 0:
                self._apply_progress_ui(self._anchor_pos, dur)
        self._sync_tick_callback()

    def _on_unmap(self, _widget: Gtk.Widget) -> None:
        if self._tick_id != 0:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0
        if self._commit_idle_id != 0:
            GLib.source_remove(self._commit_idle_id)
            self._commit_idle_id = 0
        if self._is_scrubbing:
            self._is_scrubbing = False
            self._player.set_scrubbing(False)
        self.dismiss_popovers()

    def _set_progress_anchor(self, position: float, duration: float) -> None:
        self._anchor_pos = max(0.0, position)
        if duration > 0:
            self._anchor_duration = duration
        self._anchor_time_us = GLib.get_monotonic_time()

    def _sync_tick_callback(self) -> None:
        should_run = (
            self.get_mapped()
            and self._player.is_playing
            and self._player.current_track is not None
            and not self._is_scrubbing
        )
        if should_run and self._tick_id == 0:
            dur = float(max(self._player.duration, self._player.current_track.duration, 0))
            self._set_progress_anchor(self._player.position, dur)
            self._tick_id = self.add_tick_callback(self._on_frame_tick)
        elif not should_run and self._tick_id != 0:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0

    def _on_frame_tick(self, _widget: Gtk.Widget, clock: Gdk.FrameClock) -> bool:
        if (
            not self.get_mapped()
            or not self._player.is_playing
            or self._player.current_track is None
            or self._is_scrubbing
        ):
            self._tick_id = 0
            return GLib.SOURCE_REMOVE

        duration = self._anchor_duration
        if duration <= 0:
            return GLib.SOURCE_CONTINUE

        elapsed = max(0.0, (clock.get_frame_time() - self._anchor_time_us) / 1_000_000.0)
        interp = min(duration, self._anchor_pos + elapsed)
        self._apply_progress_ui(interp, duration)
        return GLib.SOURCE_CONTINUE

    # ------------------------------------------------------------------
    # Layout Sections
    # ------------------------------------------------------------------

    def _build_start_section(self) -> Gtk.Widget:
        box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.FILL,
            hexpand=True,
        )

        self._cover_btn = Gtk.Button(
            tooltip_text="Abrir Tocando Agora",
            sensitive=False,
            valign=Gtk.Align.CENTER,
        )
        self._cover_btn.add_css_class("flat")
        self._cover_btn.add_css_class("floating-cover-btn")
        self._cover_btn.connect("clicked", self._on_cover_clicked)

        cover_frame = Gtk.Box(
            overflow=Gtk.Overflow.HIDDEN,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        cover_frame.add_css_class("floating-cover-frame")
        cover_frame.set_size_request(self.COVER_SIZE, self.COVER_SIZE)

        self._cover_stack = Gtk.Stack(hhomogeneous=True, vhomogeneous=True)
        idle_icon = Gtk.Image.new_from_icon_name("io.github.teteonauta.Rondino-symbolic")
        idle_icon.set_pixel_size(20)
        idle_icon.add_css_class("dim-label")
        self._cover_stack.add_named(idle_icon, "idle")

        self._cover_img = Gtk.Image(pixel_size=self.COVER_SIZE)
        self._cover_stack.add_named(self._cover_img, "art")
        self._cover_stack.set_visible_child_name("idle")

        cover_frame.append(self._cover_stack)
        self._cover_btn.set_child(cover_frame)
        box.append(self._cover_btn)

        text_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=0,
            valign=Gtk.Align.CENTER,
            margin_start=2,
            hexpand=True,
        )
        title_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=5,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.FILL,
            hexpand=True,
        )
        self._title_lbl = Gtk.Label(
            label="Rondino",
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
            hexpand=False,
        )
        self._title_lbl.add_css_class("floating-track-title")
        self._rating_badge = ContentRatingBadge()
        title_row.append(self._title_lbl)
        title_row.append(self._rating_badge)

        sub_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=5,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.FILL,
            hexpand=True,
        )
        self._subtitle_lbl = Gtk.Label(
            label="Nenhuma música tocando",
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
            hexpand=False,
        )
        self._subtitle_lbl.add_css_class("caption")
        self._subtitle_lbl.add_css_class("dim-label")
        self._quality_badge = AudioQualityBadge(compact=True)
        self._quality_badge_slot = Gtk.Box(valign=Gtk.Align.CENTER)
        self._quality_badge_slot.append(self._quality_badge)
        sub_row.append(self._subtitle_lbl)
        sub_row.append(self._quality_badge_slot)

        text_col.append(title_row)
        text_col.append(sub_row)
        box.append(text_col)

        self._fav_btn = Gtk.Button(
            icon_name="non-starred-symbolic",
            tooltip_text="Adicionar aos Favoritos",
            sensitive=False,
            valign=Gtk.Align.CENTER,
        )
        self._fav_btn.add_css_class("flat")
        self._fav_btn.add_css_class("song-fav-button")
        self._fav_btn.connect("clicked", self._on_fav_clicked)
        box.append(self._fav_btn)

        return box

    def _build_center_section(self) -> Gtk.Widget:
        col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=2,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
            hexpand=False,
        )

        # Row 1: Shuffle | Prev | Play/Pause | Next | Repeat
        controls = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=2,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )

        self._shuffle_btn = Gtk.ToggleButton(
            icon_name="media-playlist-shuffle-symbolic",
            tooltip_text="Ordem Aleatória",
            valign=Gtk.Align.CENTER,
        )
        self._shuffle_btn.add_css_class("flat")
        self._shuffle_btn.add_css_class("floating-secondary-btn")
        self._shuffle_btn.connect("toggled", self._on_shuffle_toggled)

        self._prev_btn = Gtk.Button(
            icon_name="media-skip-backward-symbolic",
            tooltip_text="Anterior (Ctrl+←)",
            valign=Gtk.Align.CENTER,
        )
        self._prev_btn.add_css_class("flat")
        self._prev_btn.add_css_class("floating-transport-btn")
        self._prev_btn.connect("clicked", lambda _b: self._player.previous_track())

        self._play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text="Reproduzir / Pausar (Espaço)",
            valign=Gtk.Align.CENTER,
        )
        self._play_btn.add_css_class("floating-play-btn")
        self._play_btn.connect("clicked", self._on_play_pause_clicked)

        self._next_btn = Gtk.Button(
            icon_name="media-skip-forward-symbolic",
            tooltip_text="Próxima (Ctrl+→)",
            valign=Gtk.Align.CENTER,
        )
        self._next_btn.add_css_class("flat")
        self._next_btn.add_css_class("floating-transport-btn")
        self._next_btn.connect("clicked", lambda _b: self._player.next_track())

        self._repeat_btn = Gtk.Button(
            icon_name="media-playlist-repeat-symbolic",
            tooltip_text="Repetir: Desligado",
            valign=Gtk.Align.CENTER,
        )
        self._repeat_btn.add_css_class("flat")
        self._repeat_btn.add_css_class("floating-secondary-btn")
        self._repeat_btn.connect("clicked", lambda _b: self._player.cycle_repeat_mode())

        controls.append(self._shuffle_btn)
        controls.append(self._prev_btn)
        controls.append(self._play_btn)
        controls.append(self._next_btn)
        controls.append(self._repeat_btn)
        col.append(controls)

        # Row 2: Wider scrubber spanning from Shuffle to Repeat, with timestamps outside
        timeline = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=6,
            hexpand=False,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )

        self._elapsed_lbl = Gtk.Label(
            label="0:00", xalign=1.0, width_chars=5, single_line_mode=True
        )
        self._last_elapsed_text = "0:00"
        self._last_remaining_text = "-0:00"
        self._elapsed_lbl.add_css_class("caption")
        self._elapsed_lbl.add_css_class("dim-label")
        self._elapsed_lbl.add_css_class("numeric")
        self._elapsed_lbl.add_css_class("floating-time-label")

        self._adjustment = Gtk.Adjustment(value=0.0, lower=0.0, upper=100.0, step_increment=1.0)
        self._scale = Gtk.Scale(
            orientation=Gtk.Orientation.HORIZONTAL,
            adjustment=self._adjustment,
            draw_value=False,
            sensitive=False,
        )
        self._scale.set_size_request(210, -1)
        self._scale.add_css_class("floating-progress-scale")
        self._scale.connect("change-value", self._on_scale_change_value)

        # Observe primary press BEFORE Gtk.Scale handles it (never connect 'stopped'/'cancel'
        # because Gtk.Scale's internal GestureDrag claims the sequence on drag start!).
        press_gesture = Gtk.GestureClick.new()
        press_gesture.set_button(Gdk.BUTTON_PRIMARY)
        press_gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        press_gesture.connect("pressed", self._on_scrub_pressed)
        press_gesture.connect("released", lambda *_a: self._schedule_commit_scrub())
        self._scale.add_controller(press_gesture)

        # Hook Gtk.Scale's OWN internal GestureDrag and GestureClick for reliable release
        # detection (works for both trough clicks and drags, even if pointer leaves widget).
        ctrls = self._scale.observe_controllers()
        for i in range(ctrls.get_n_items()):
            ctrl = ctrls.get_item(i)
            if isinstance(ctrl, Gtk.GestureDrag):
                ctrl.connect_after("drag-end", lambda *_a: self._schedule_commit_scrub())
            elif isinstance(ctrl, Gtk.GestureClick) and ctrl is not press_gesture:
                ctrl.connect_after("released", lambda *_a: self._schedule_commit_scrub())

        self._remaining_lbl = Gtk.Label(
            label="-0:00", xalign=0.0, width_chars=6, single_line_mode=True
        )
        self._remaining_lbl.add_css_class("caption")
        self._remaining_lbl.add_css_class("dim-label")
        self._remaining_lbl.add_css_class("numeric")
        self._remaining_lbl.add_css_class("floating-time-label")

        timeline.append(self._elapsed_lbl)
        timeline.append(self._scale)
        timeline.append(self._remaining_lbl)
        col.append(timeline)

        return col

    def _build_end_section(self) -> Gtk.Widget:
        wrapper = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.FILL,
            hexpand=True,
        )
        box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=2,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.END,
            hexpand=True,
        )
        wrapper.append(box)

        # Compact, discreet horizontal volume popover (replaces tall Gtk.VolumeButton popup)
        self._volume_popover = self._build_compact_volume_popover()
        self._volume_btn = Gtk.MenuButton(
            icon_name=_volume_icon_name(self._player.volume),
            tooltip_text="Volume",
            popover=self._volume_popover,
            valign=Gtk.Align.CENTER,
        )
        self._volume_btn.add_css_class("flat")
        self._volume_btn.add_css_class("floating-secondary-btn")

        # Lyrics toggle starts disabled until a track WITH lyrics is playing
        self._lyrics_toggle = Gtk.ToggleButton(
            icon_name="rondino-lyrics-symbolic",
            tooltip_text="Nenhuma música tocando",
            sensitive=False,
            valign=Gtk.Align.CENTER,
        )
        self._lyrics_toggle.add_css_class("flat")
        self._lyrics_toggle.add_css_class("floating-secondary-btn")

        self._queue_toggle = Gtk.ToggleButton(
            icon_name="view-list-symbolic",
            tooltip_text="A Seguir (Ctrl+U)",
            valign=Gtk.Align.CENTER,
        )
        self._queue_toggle.add_css_class("flat")
        self._queue_toggle.add_css_class("floating-secondary-btn")

        box.append(self._volume_btn)
        box.append(self._lyrics_toggle)
        box.append(self._queue_toggle)
        return wrapper

    def _build_compact_volume_popover(self) -> Gtk.Popover:
        popover = Gtk.Popover(position=Gtk.PositionType.TOP)
        popover.add_css_class("compact-volume-popover")

        row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            valign=Gtk.Align.CENTER,
            margin_top=2,
            margin_bottom=2,
            margin_start=4,
            margin_end=6,
        )

        self._mute_btn = Gtk.Button(
            icon_name=_volume_icon_name(self._player.volume),
            tooltip_text="Silenciar / Ativar som",
            valign=Gtk.Align.CENTER,
        )
        self._mute_btn.add_css_class("flat")
        self._mute_btn.add_css_class("compact-mute-btn")
        self._mute_btn.connect("clicked", self._on_mute_clicked)

        self._vol_adj = Gtk.Adjustment(
            value=self._player.volume,
            lower=0.0,
            upper=1.0,
            step_increment=0.05,
            page_increment=0.1,
        )
        self._vol_scale = Gtk.Scale(
            orientation=Gtk.Orientation.HORIZONTAL,
            adjustment=self._vol_adj,
            draw_value=False,
            valign=Gtk.Align.CENTER,
        )
        self._vol_scale.set_size_request(104, -1)
        self._vol_scale.add_css_class("compact-volume-scale")
        self._vol_scale.connect("value-changed", self._on_vol_scale_changed)

        self._vol_pct_lbl = Gtk.Label(
            label=f"{int(round(self._player.volume * 100))}%",
            xalign=1.0,
            width_chars=4,
            single_line_mode=True,
        )
        self._vol_pct_lbl.add_css_class("caption")
        self._vol_pct_lbl.add_css_class("dim-label")
        self._vol_pct_lbl.add_css_class("numeric")

        row.append(self._mute_btn)
        row.append(self._vol_scale)
        row.append(self._vol_pct_lbl)
        popover.set_child(row)
        return popover

    # ------------------------------------------------------------------
    # Signal handlers
    # ------------------------------------------------------------------

    def _on_play_pause_clicked(self, _btn: Gtk.Button) -> None:
        if self._player.current_track is None and self._library.tracks:
            self._player.set_queue(self._library.tracks, start_index=0, autoplay=True)
        else:
            self._player.toggle_play_pause()

    def _on_cover_clicked(self, _btn: Gtk.Button) -> None:
        if self._player.current_track is not None:
            self.emit("now-playing-requested")

    def _on_fav_clicked(self, _btn: Gtk.Button) -> None:
        track = self._player.current_track
        if track is not None:
            now_fav = self._library.toggle_favorite(track)
            self.emit("favorite-toggled", now_fav)

    def _on_shuffle_toggled(self, btn: Gtk.ToggleButton) -> None:
        self._player.set_shuffle(btn.get_active())

    def _on_shuffle_changed(self, _player: PlayerController, enabled: bool) -> None:
        if self._shuffle_btn.get_active() != enabled:
            self._shuffle_btn.set_active(enabled)
        if enabled:
            self._shuffle_btn.add_css_class("accent-active")
        else:
            self._shuffle_btn.remove_css_class("accent-active")

    def _on_repeat_changed(self, _player: PlayerController, mode: str) -> None:
        if mode == "one":
            self._repeat_btn.set_icon_name("media-playlist-repeat-song-symbolic")
            self._repeat_btn.set_tooltip_text("Repetir: Faixa Atual")
            self._repeat_btn.add_css_class("accent-active")
        elif mode == "all":
            self._repeat_btn.set_icon_name("media-playlist-repeat-symbolic")
            self._repeat_btn.set_tooltip_text("Repetir: Tudo")
            self._repeat_btn.add_css_class("accent-active")
        else:
            self._repeat_btn.set_icon_name("media-playlist-repeat-symbolic")
            self._repeat_btn.set_tooltip_text("Repetir: Desligado")
            self._repeat_btn.remove_css_class("accent-active")

    def _on_state_changed(self, _player: PlayerController, is_playing: bool) -> None:
        icon = "media-playback-pause-symbolic" if is_playing else "media-playback-start-symbolic"
        self._play_btn.set_icon_name(icon)
        track = self._player.current_track
        if track is not None:
            dur = float(max(self._player.duration, track.duration, 0))
            self._set_progress_anchor(self._player.position, dur)
        self._sync_tick_callback()

    def _on_seeked(self, _player: PlayerController, position: float) -> None:
        if self._is_scrubbing:
            return
        dur = self._anchor_duration or self._adjustment.get_upper()
        self._set_progress_anchor(position, dur)
        if dur > 0:
            self._apply_progress_ui(min(position, dur), dur)
        self._sync_tick_callback()

    def _on_track_changed(self, _player: PlayerController, track: Track | None) -> None:
        if self._is_scrubbing:
            self._is_scrubbing = False
            self._player.set_scrubbing(False)

        if track is None:
            self._cover_stack.set_visible_child_name("idle")
            self._cover_btn.set_sensitive(False)
            self._title_lbl.set_label("Rondino")
            self._rating_badge.set_rating(None)
            self._quality_badge.set_item(None)
            self._subtitle_lbl.set_label("Nenhuma música tocando")
            self._scale.set_sensitive(False)
            self._last_elapsed_text = "0:00"
            self._last_remaining_text = "-0:00"
            self._elapsed_lbl.set_label("0:00")
            self._remaining_lbl.set_label("-0:00")
            self._lyrics_toggle.set_active(False)
            self._lyrics_toggle.set_sensitive(False)
            self._lyrics_toggle.set_tooltip_text("Nenhuma música tocando")
            self._sync_fav(None)
            self._anchor_pos = 0.0
            self._anchor_duration = 0.0
            self._sync_tick_callback()
            return

        self._cover_token = getattr(self, "_cover_token", 0) + 1
        tok = self._cover_token
        self._cover_img.set_from_paintable(
            load_item_cover_async(
                track,
                size=self.COVER_SIZE * 2,
                on_ready=lambda tex, t=tok: self._cover_img.set_from_paintable(tex)
                if getattr(self, "_cover_token", 0) == t
                else None,
            )
        )
        self._cover_stack.set_visible_child_name("art")
        self._cover_btn.set_sensitive(True)
        self._title_lbl.set_label(track.title)
        self._rating_badge.set_rating(track.content_rating)
        self._quality_badge.set_item(track)
        self._subtitle_lbl.set_label(track.subtitle)
        self._scale.set_sensitive(True)

        # Enable lyrics button ONLY if the track has synced or plain lyrics
        if track.has_lyrics:
            self._lyrics_toggle.set_sensitive(True)
            self._lyrics_toggle.set_tooltip_text("Letras (Ctrl+L)")
        else:
            if self._lyrics_toggle.get_active():
                self._lyrics_toggle.set_active(False)
            self._lyrics_toggle.set_sensitive(False)
            self._lyrics_toggle.set_tooltip_text("Letra indisponível para esta faixa")

        self._updating_scale = True
        self._adjustment.set_upper(float(max(1, track.duration)))
        self._adjustment.set_value(0.0)
        self._updating_scale = False

        self._last_elapsed_text = "0:00"
        rem_init = format_remaining(0.0, float(track.duration))
        self._last_remaining_text = rem_init
        self._elapsed_lbl.set_label("0:00")
        self._remaining_lbl.set_label(rem_init)
        self._sync_fav(track)
        self._set_progress_anchor(0.0, float(max(1, track.duration)))
        self._sync_tick_callback()

    def _on_favorite_changed(self, _lib: LibraryManager, changed: Track) -> None:
        current = self._player.current_track
        if current is not None and current.track_id == changed.track_id:
            self._sync_fav(current)

    def _on_track_updated(self, _lib: LibraryManager, updated: Track) -> None:
        current = self._player.current_track
        if current is None or current.track_id != updated.track_id:
            return
        self._cover_token = getattr(self, "_cover_token", 0) + 1
        tok = self._cover_token
        self._cover_img.set_from_paintable(
            load_item_cover_async(
                updated,
                size=self.COVER_SIZE * 2,
                on_ready=lambda tex, t=tok: self._cover_img.set_from_paintable(tex)
                if getattr(self, "_cover_token", 0) == t
                else None,
            )
        )
        self._title_lbl.set_label(updated.title)
        self._rating_badge.set_rating(updated.content_rating)
        self._quality_badge.set_item(updated)
        self._subtitle_lbl.set_label(updated.subtitle)
        if updated.has_lyrics:
            self._lyrics_toggle.set_sensitive(True)
            self._lyrics_toggle.set_tooltip_text("Letras (Ctrl+L)")
        else:
            if self._lyrics_toggle.get_active():
                self._lyrics_toggle.set_active(False)
            self._lyrics_toggle.set_sensitive(False)
            self._lyrics_toggle.set_tooltip_text("Letra indisponível para esta faixa")

    def _sync_fav(self, track: Track | None) -> None:
        if track is None:
            self._fav_btn.set_sensitive(False)
            self._fav_btn.set_icon_name("non-starred-symbolic")
            self._fav_btn.remove_css_class("is-favorite")
            return
        self._fav_btn.set_sensitive(True)
        if track.is_favorite:
            self._fav_btn.set_icon_name("starred-symbolic")
            self._fav_btn.set_tooltip_text("Remover dos Favoritos")
            self._fav_btn.add_css_class("is-favorite")
        else:
            self._fav_btn.set_icon_name("non-starred-symbolic")
            self._fav_btn.set_tooltip_text("Adicionar aos Favoritos")
            self._fav_btn.remove_css_class("is-favorite")

    def _apply_progress_ui(self, position: float, duration: float) -> None:
        clamped = min(max(0.0, position), duration)
        # Update slider only when movement is visually meaningful (~1/3 px) to avoid
        # 120-240 Hz redundant GTK layout/composite passes over the floating overlay.
        min_step = max(0.08, duration / 900.0)
        upper_changed = abs(self._adjustment.get_upper() - duration) > 0.5
        val_changed = abs(self._adjustment.get_value() - clamped) >= min_step
        if upper_changed or val_changed:
            self._updating_scale = True
            if upper_changed:
                self._adjustment.set_upper(duration)
            if val_changed:
                self._adjustment.set_value(clamped)
            self._updating_scale = False

        elapsed_txt = format_duration(clamped)
        if elapsed_txt != self._last_elapsed_text:
            self._last_elapsed_text = elapsed_txt
            self._elapsed_lbl.set_label(elapsed_txt)

        rem_txt = format_remaining(clamped, duration)
        if rem_txt != self._last_remaining_text:
            self._last_remaining_text = rem_txt
            self._remaining_lbl.set_label(rem_txt)

    def _on_progress_changed(
        self, _player: PlayerController, position: float, duration: float
    ) -> None:
        if duration <= 0 or self._is_scrubbing:
            return
        self._anchor_duration = duration
        now_us = GLib.get_monotonic_time()
        if self._tick_id != 0 and self._player.is_playing:
            est = self._anchor_pos + max(0.0, (now_us - self._anchor_time_us) / 1_000_000.0)
            drift = position - est
            # Gently correct tiny GStreamer query jitter; hard-snap on real discontinuities
            if abs(drift) < 0.12:
                self._anchor_pos = est + drift * 0.25
            else:
                self._anchor_pos = position
            self._anchor_time_us = now_us
            if abs(self._adjustment.get_upper() - duration) > 0.5:
                self._updating_scale = True
                self._adjustment.set_upper(duration)
                self._updating_scale = False
            return

        self._anchor_pos = position
        self._anchor_time_us = now_us
        self._apply_progress_ui(position, duration)

    # ------------------------------------------------------------------
    # Compact Volume Controls
    # ------------------------------------------------------------------

    def _on_vol_scale_changed(self, scale: Gtk.Scale) -> None:
        if self._syncing_volume:
            return
        val = scale.get_value()
        if val > 0.01:
            self._last_nonzero_volume = val
        self._player.set_volume(val)
        self._sync_volume_ui(val)

    def _on_mute_clicked(self, _btn: Gtk.Button) -> None:
        if self._player.volume > 0.01:
            self._last_nonzero_volume = self._player.volume
            self._player.set_volume(0.0)
        else:
            self._player.set_volume(self._last_nonzero_volume or 0.8)

    def _on_player_volume_changed(self, _player: PlayerController, value: float) -> None:
        self._sync_volume_ui(value)

    def _sync_volume_ui(self, value: float) -> None:
        self._syncing_volume = True
        self._vol_adj.set_value(value)
        icon = _volume_icon_name(value)
        self._volume_btn.set_icon_name(icon)
        self._mute_btn.set_icon_name(icon)
        self._vol_pct_lbl.set_label(f"{int(round(value * 100))}%")
        self._syncing_volume = False

    # ------------------------------------------------------------------
    # Scrub-safe dragging (only seeks once the user releases the slider)
    # ------------------------------------------------------------------

    def _on_scrub_pressed(
        self, _gesture: Gtk.GestureClick, _n_press: int, _x: float, _y: float
    ) -> None:
        if self._player.current_track is None:
            return
        self._is_scrubbing = True
        self._pending_scrub_value = self._adjustment.get_value()
        self._sync_tick_callback()
        self._player.set_scrubbing(True)

    def _schedule_commit_scrub(self) -> None:
        if self._is_scrubbing and self._commit_idle_id == 0:
            self._commit_idle_id = GLib.idle_add(self._commit_scrub)

    def _commit_scrub(self) -> bool:
        self._commit_idle_id = 0
        if not self._is_scrubbing:
            return False
        target = self._adjustment.get_value()
        self._is_scrubbing = False
        self._set_progress_anchor(target, self._anchor_duration or self._adjustment.get_upper())
        self._player.end_scrub(target)
        self._sync_tick_callback()
        return False

    def _on_scale_change_value(
        self, _scale: Gtk.Scale, _scroll_type: Gtk.ScrollType, value: float
    ) -> bool:
        if self._updating_scale or self._player.current_track is None:
            return False
        duration = self._adjustment.get_upper()
        clamped = max(0.0, min(value, duration))
        self._pending_scrub_value = clamped
        elapsed_txt = format_duration(clamped)
        rem_txt = format_remaining(clamped, duration)
        self._last_elapsed_text = elapsed_txt
        self._last_remaining_text = rem_txt
        self._elapsed_lbl.set_label(elapsed_txt)
        self._remaining_lbl.set_label(rem_txt)

        # Only seek immediately for non-pointer adjustments (e.g. keyboard arrows).
        # While dragging/holding with mouse or touch, wait until release!
        if not self._is_scrubbing:
            self._player.seek(min(clamped, max(0.0, duration - 0.5)))
        return False
