"""GNOME HIG / Libadwaita 'Tocando Agora' expanded view with living color backdrop, responsive scale & giant lyrics.

Opens inside the main window (with native Adw.HeaderBar and optional OS fullscreen toggle),
scales up generously when maximized or fullscreen, harmonizes with GNOME Dark & Light themes,
and offers animated Lyrics + GNOME-native Queue ('A Seguir') side panels.
"""

from __future__ import annotations

import colorsys
import math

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
from rondino.cover_generator import (
    RGB,
    get_playlist_cover_manager,
    normalize_surface_palette,
    tune_surface_color,
)
from rondino.library import LibraryManager
from rondino.models import Track, format_duration, format_remaining
from rondino.player import PlayerController
from rondino.widgets.audio_quality_badge import AudioQualityBadge
from rondino.widgets.content_badge import ContentRatingBadge
from rondino.widgets.lyrics_view import LyricsPanel
from rondino.widgets.queue_view import QueuePanel

_COLOR_TRANSITION_SECONDS = 0.78


def _ease_out_cubic(t: float) -> float:
    inv = 1.0 - max(0.0, min(1.0, t))
    return 1.0 - inv * inv * inv


def _lerp_rgb(a: RGB, b: RGB, t: float) -> RGB:
    return (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    )


def _stage_rgba(
    rgb: RGB,
    *,
    is_dark: bool,
    sat_mult: float = 1.0,
    val_cap: float = 0.72,
    val_floor: float = 0.28,
) -> Gdk.RGBA:
    r, g, b = tune_surface_color(
        rgb,
        is_dark=is_dark,
        sat_mult=sat_mult,
        val_cap=val_cap,
        val_floor=val_floor,
    )
    return Gdk.RGBA(red=r, green=g, blue=b, alpha=1.0)


class _AnimatedStageBackdrop(Gtk.Widget):
    """GPU-rendered fluid living color mesh with smooth track crossfades and GNOME Dark/Light harmony."""

    def __init__(self) -> None:
        super().__init__(hexpand=True, vexpand=True, can_target=False)
        initial = normalize_surface_palette(None)
        self._from_palette: list[RGB] = list(initial)
        self._to_palette: list[RGB] = list(initial)
        self._cur_palette: list[RGB] = list(initial)
        self._transition_t: float = 1.0
        self._has_initialized_palette: bool = False
        self._phase: float = 0.7
        self._playing: bool = False
        self._animated: bool = True
        self._tick_id: int = 0
        self._last_time_us: int = 0
        self._ambient_accum_s: float = 0.0
        self._cached_stage_rgba: tuple[bool, Gdk.RGBA, Gdk.RGBA, Gdk.RGBA, Gdk.RGBA, Gdk.RGBA] | None = None

        self._style_manager = Adw.StyleManager.get_default()
        self._style_manager.connect("notify::dark", self._on_theme_changed)

        self.connect("map", lambda *_a: self._sync_tick())
        self.connect("unmap", lambda *_a: self.pause_animation())

    def _on_theme_changed(self, *_a: object) -> None:
        self._cached_stage_rgba = None
        self.queue_draw()

    def set_palette(self, palette: list[RGB] | None, *, animate: bool = True) -> None:
        target = normalize_surface_palette(palette)
        self._cached_stage_rgba = None
        if not self._has_initialized_palette or not animate or not self.get_mapped():
            self._has_initialized_palette = True
            self._from_palette = list(target)
            self._to_palette = list(target)
            self._cur_palette = list(target)
            self._transition_t = 1.0
            self.queue_draw()
            return

        self._from_palette = list(self._cur_palette)
        self._to_palette = list(target)
        self._transition_t = 0.0
        self._sync_tick()
        self.queue_draw()

    def set_playing(self, playing: bool) -> None:
        self._playing = bool(playing)
        self._sync_tick()

    def set_animated(self, animated: bool) -> None:
        self._animated = bool(animated)
        self._sync_tick()

    def pause_animation(self) -> None:
        if self._tick_id != 0:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0
        self._last_time_us = 0

    def _needs_tick(self) -> bool:
        return self.get_mapped() and (self._animated or self._transition_t < 1.0)

    def _sync_tick(self) -> None:
        if self._needs_tick() and self._tick_id == 0:
            self._last_time_us = GLib.get_monotonic_time()
            self._tick_id = self.add_tick_callback(self._on_tick)
        elif not self._needs_tick():
            self.pause_animation()

    def _on_tick(self, _widget: Gtk.Widget, clock: Gdk.FrameClock) -> bool:
        if not self._needs_tick():
            self._tick_id = 0
            return GLib.SOURCE_REMOVE

        now_us = clock.get_frame_time()
        dt = 0.0
        if self._last_time_us > 0:
            dt = max(0.0, min(0.1, (now_us - self._last_time_us) / 1_000_000.0))
        self._last_time_us = now_us

        if self._animated:
            speed = 0.62 if self._playing else 0.20
            self._phase = (self._phase + dt * speed) % (math.tau * 100.0)

        in_transition = self._transition_t < 1.0
        if in_transition:
            self._transition_t = min(1.0, self._transition_t + dt / _COLOR_TRANSITION_SECONDS)
            eased = _ease_out_cubic(self._transition_t)
            self._cur_palette = [
                _lerp_rgb(self._from_palette[i], self._to_palette[i], eased)
                for i in range(4)
            ]
            self._cached_stage_rgba = None
            self._ambient_accum_s = 0.0
            self.queue_draw()
        elif self._animated:
            # Pace slow 10-second ambient drift to ~30fps so fullscreen GPU fill-rate stays
            # whisper-quiet while karaoke lyrics & spring transitions run at full 120-240Hz.
            self._ambient_accum_s += dt
            if self._ambient_accum_s >= 0.032:
                self._ambient_accum_s = 0.0
                self.queue_draw()

        if not self._needs_tick():
            self._tick_id = 0
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        w = float(self.get_width())
        h = float(self.get_height())
        if w <= 0 or h <= 0:
            return

        is_dark = self._style_manager.get_dark()
        rect = Graphene.Rect().init(0.0, 0.0, w, h)
        p = self._phase

        cached = self._cached_stage_rgba
        if cached is None or cached[0] != is_dark:
            base = _stage_rgba(
                self._cur_palette[0],
                is_dark=is_dark,
                sat_mult=0.85,
                val_cap=0.14,
                val_floor=0.07,
            )
            c1 = _stage_rgba(
                self._cur_palette[1], is_dark=is_dark, sat_mult=1.15, val_cap=0.72, val_floor=0.34
            )
            c2 = _stage_rgba(
                self._cur_palette[2], is_dark=is_dark, sat_mult=1.18, val_cap=0.68, val_floor=0.32
            )
            c3 = _stage_rgba(
                self._cur_palette[3], is_dark=is_dark, sat_mult=1.12, val_cap=0.64, val_floor=0.30
            )
            c4 = _stage_rgba(
                self._cur_palette[1], is_dark=is_dark, sat_mult=1.20, val_cap=0.70, val_floor=0.32
            )
            cached = (is_dark, base, c1, c2, c3, c4)
            self._cached_stage_rgba = cached

        _dark, base, c1, c2, c3, c4 = cached
        snapshot.append_color(base, rect)

        # 4 distinct, vivid color clouds orbiting across separate quadrants so complementary
        # colors stay luminous and alive instead of mixing into gray.
        alpha_boost = 0.88 if is_dark else 0.72
        orbs = (
            (
                0.20 + 0.18 * math.sin(p * 0.73),
                0.22 + 0.18 * math.cos(p * 0.59),
                0.42 + 0.06 * math.sin(p * 0.41),
                c1,
                0.88 * alpha_boost,
            ),
            (
                0.82 + 0.16 * math.cos(p * 0.67 + 1.2),
                0.24 + 0.18 * math.sin(p * 0.53 + 0.7),
                0.40 + 0.06 * math.cos(p * 0.47 + 1.1),
                c2,
                0.84 * alpha_boost,
            ),
            (
                0.76 + 0.18 * math.sin(p * 0.61 + 2.5),
                0.80 + 0.15 * math.cos(p * 0.83 + 1.6),
                0.44 + 0.06 * math.sin(p * 0.37 + 2.0),
                c3,
                0.80 * alpha_boost,
            ),
            (
                0.24 + 0.18 * math.cos(p * 0.89 + 3.8),
                0.78 + 0.16 * math.sin(p * 0.71 + 2.9),
                0.38 + 0.06 * math.cos(p * 0.55 + 0.4),
                c4,
                0.68 * alpha_boost,
            ),
        )

        diag = max(w, h)
        for cx_frac, cy_frac, rad_frac, rgba, peak_alpha in orbs:
            center = Graphene.Point().init(w * cx_frac, h * cy_frac)
            radius = diag * rad_frac
            c_core = Gdk.RGBA(red=rgba.red, green=rgba.green, blue=rgba.blue, alpha=peak_alpha)
            c_mid = Gdk.RGBA(red=rgba.red, green=rgba.green, blue=rgba.blue, alpha=peak_alpha * 0.46)
            c_edge = Gdk.RGBA(red=rgba.red, green=rgba.green, blue=rgba.blue, alpha=0.0)
            s0 = Gsk.ColorStop()
            s0.offset = 0.0
            s0.color = c_core
            s1 = Gsk.ColorStop()
            s1.offset = 0.48
            s1.color = c_mid
            s2 = Gsk.ColorStop()
            s2.offset = 1.0
            s2.color = c_edge
            snapshot.append_radial_gradient(
                rect, center, radius, radius, 0.0, 1.0, [s0, s1, s2]
            )

        # Gentle readability scrim so typography always stays crisp without killing color vibrancy
        scrim = (
            Gdk.RGBA(red=0.04, green=0.04, blue=0.06, alpha=0.22)
            if is_dark
            else Gdk.RGBA(red=0.98, green=0.98, blue=0.99, alpha=0.22)
        )
        snapshot.append_color(scrim, rect)


class NowPlayingFullscreenView(Adw.BreakpointBin):
    """GNOME HIG 'Tocando Agora' expanded view (windowed by default, with responsive fullscreen scale)."""

    __gsignals__ = {
        "exit-requested": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "fullscreen-toggled": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "navigate-album": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self, player: PlayerController, library: LibraryManager) -> None:
        super().__init__(
            width_request=360,
            height_request=380,
            vexpand=True,
            hexpand=True,
        )
        self.add_css_class("fullscreen-stage")
        self._player = player
        self._library = library
        self._cover_token: int = 0
        self._palette_token: int = 0
        self._updating_scale: bool = False
        self._syncing_volume: bool = False
        self._syncing_side_toggles: bool = False
        self._active_side_panel: str = "lyrics"  # "lyrics" | "queue" | ""
        self._side_opacity_anim: Adw.Animation | None = None
        self._is_fullscreen: bool = False
        self._header_hide_timer_id: int = 0
        self._pointer_in_top_zone: bool = False
        self._size_tier: int = 2  # -1=narrow, 0=compact, 1=standard, 2=large (maximized/fullscreen)
        self._cover_px: int = 316

        overlay = Gtk.Overlay(vexpand=True, hexpand=True)
        self.set_child(overlay)

        self._backdrop = _AnimatedStageBackdrop()
        overlay.set_child(self._backdrop)

        # Native Libadwaita ToolbarView + transparent Adw.HeaderBar for real GNOME look & window buttons.
        # extend_content_to_top_edge=True keeps the stage dead-center while the header slides in/out in fullscreen!
        toolbar = Adw.ToolbarView(
            vexpand=True,
            hexpand=True,
            extend_content_to_top_edge=True,
            reveal_top_bars=True,
        )
        toolbar.add_css_class("stage-toolbar")
        self._toolbar = toolbar

        # Track mouse movement at the top edge in fullscreen to smoothly reveal/hide the header bar
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_stage_pointer_motion)
        motion.connect("leave", self._on_stage_pointer_leave)
        self.add_controller(motion)

        self._header = Adw.HeaderBar(
            show_start_title_buttons=False,
            show_end_title_buttons=True,
        )
        self._header.add_css_class("flat")

        back_btn = Gtk.Button(
            icon_name="go-previous-symbolic",
            tooltip_text="Voltar para a biblioteca (Esc)",
        )
        back_btn.connect("clicked", lambda _b: self.emit("exit-requested"))
        self._header.pack_start(back_btn)

        self._window_title = Adw.WindowTitle(title="Tocando Agora", subtitle="")
        self._header.set_title_widget(self._window_title)

        self._fullscreen_btn = Gtk.Button(
            icon_name="view-fullscreen-symbolic",
            tooltip_text="Tela Cheia (F11)",
        )
        self._fullscreen_btn.connect("clicked", lambda _b: self.emit("fullscreen-toggled"))
        self._header.pack_end(self._fullscreen_btn)

        self._queue_btn = Gtk.ToggleButton(
            icon_name="view-list-symbolic",
            tooltip_text="Mostrar / Ocultar Fila (Ctrl+U)",
            active=False,
        )
        self._queue_btn.connect("toggled", self._on_queue_toggled)
        self._header.pack_end(self._queue_btn)

        self._lyrics_btn = Gtk.ToggleButton(
            icon_name="rondino-lyrics-symbolic",
            tooltip_text="Mostrar / Ocultar Letras (Ctrl+L)",
            active=True,
        )
        self._lyrics_btn.connect("toggled", self._on_lyrics_toggled)
        self._header.pack_end(self._lyrics_btn)

        toolbar.add_top_bar(self._header)

        # --- Main centered body: Left (Cover + GNOME controls) | Right (Animated Revealer: Lyrics / Queue) ---
        body = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=0,
            vexpand=True,
            hexpand=True,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            margin_top=52,
            margin_bottom=30,
            margin_start=32,
            margin_end=32,
        )
        self._body = body

        # Left column strictly clamped so long track/artist names NEVER stretch the scrubber bar
        self._left_clamp = Adw.Clamp(
            maximum_size=364,
            tightening_threshold=364,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            hexpand=False,
        )
        self._left_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=16,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.FILL,
            hexpand=True,
            width_request=364,
        )
        self._left_clamp.set_child(self._left_col)

        cover_shadow = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        cover_shadow.add_css_class("stage-cover-shadow")
        self._cover_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN)
        self._cover_frame.add_css_class("stage-cover-frame")
        self._cover_frame.set_size_request(316, 316)
        self._cover_img = Gtk.Picture(
            content_fit=Gtk.ContentFit.COVER,
            can_shrink=True,
            hexpand=True,
            vexpand=True,
        )
        self._cover_frame.append(self._cover_img)
        cover_shadow.append(self._cover_frame)
        self._left_col.append(cover_shadow)

        # Track title + badges + favorite button
        meta_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            hexpand=True,
            margin_top=4,
        )
        meta_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True)

        title_line = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            hexpand=True,
            halign=Gtk.Align.FILL,
        )
        self._title_lbl = Gtk.Label(
            label="Rondino",
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
            max_width_chars=24,
            hexpand=False,
        )
        self._title_lbl.add_css_class("stage-title")
        self._content_badge = ContentRatingBadge()
        title_line.append(self._title_lbl)
        title_line.append(self._content_badge)
        meta_text.append(title_line)

        self._artist_btn = Gtk.Button(
            halign=Gtk.Align.START,
            hexpand=False,
            tooltip_text="Abrir álbum na biblioteca",
            sensitive=False,
        )
        self._artist_btn.add_css_class("flat")
        self._artist_btn.add_css_class("stage-album-link")
        self._artist_btn.connect("clicked", self._on_album_link_clicked)
        self._artist_lbl = Gtk.Label(
            label="Nenhuma música tocando",
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
            max_width_chars=34,
        )
        self._artist_lbl.add_css_class("dim-label")
        self._artist_lbl.add_css_class("stage-subtitle")
        self._artist_btn.set_child(self._artist_lbl)
        meta_text.append(self._artist_btn)

        self._quality_badge = AudioQualityBadge(compact=False)
        self._quality_badge.add_css_class("on-stage")
        self._quality_badge.set_margin_top(2)
        meta_text.append(self._quality_badge)

        self._fav_btn = Gtk.Button(
            icon_name="non-starred-symbolic",
            tooltip_text="Adicionar aos Favoritos",
            valign=Gtk.Align.CENTER,
        )
        self._fav_btn.add_css_class("flat")
        self._fav_btn.add_css_class("circular")
        self._fav_btn.add_css_class("stage-icon-btn")
        self._fav_btn.connect("clicked", self._on_fav_clicked)

        meta_row.append(meta_text)
        meta_row.append(self._fav_btn)
        self._left_col.append(meta_row)

        # Progress bar
        scrubber_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        self._adj = Gtk.Adjustment(value=0.0, lower=0.0, upper=100.0, step_increment=1.0)
        self._scale = Gtk.Scale(
            orientation=Gtk.Orientation.HORIZONTAL,
            adjustment=self._adj,
            draw_value=False,
            hexpand=True,
        )
        self._scale.add_css_class("stage-progress-scale")
        self._scale.connect("change-value", self._on_scale_change_value)
        scrubber_col.append(self._scale)

        times_row = Gtk.CenterBox(hexpand=True)
        self._elapsed_lbl = Gtk.Label(label="0:00", xalign=0.0)
        self._elapsed_lbl.add_css_class("caption")
        self._elapsed_lbl.add_css_class("dim-label")
        self._elapsed_lbl.add_css_class("numeric")
        self._remaining_lbl = Gtk.Label(label="-0:00", xalign=1.0)
        self._remaining_lbl.add_css_class("caption")
        self._remaining_lbl.add_css_class("dim-label")
        self._remaining_lbl.add_css_class("numeric")
        times_row.set_start_widget(self._elapsed_lbl)
        times_row.set_end_widget(self._remaining_lbl)
        scrubber_col.append(times_row)
        self._left_col.append(scrubber_col)

        # GNOME circular transport controls
        controls = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=14,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        self._controls = controls
        self._shuffle_btn = Gtk.ToggleButton(
            icon_name="media-playlist-shuffle-symbolic",
            tooltip_text="Ordem Aleatória",
            valign=Gtk.Align.CENTER,
        )
        self._shuffle_btn.add_css_class("flat")
        self._shuffle_btn.add_css_class("circular")
        self._shuffle_btn.add_css_class("stage-icon-btn")
        self._shuffle_btn.connect("toggled", self._on_shuffle_toggled)

        prev_btn = Gtk.Button(
            icon_name="media-skip-backward-symbolic",
            tooltip_text="Anterior (Ctrl+←)",
            valign=Gtk.Align.CENTER,
        )
        prev_btn.add_css_class("flat")
        prev_btn.add_css_class("circular")
        prev_btn.add_css_class("stage-transport-btn")
        prev_btn.connect("clicked", lambda _b: self._player.previous_track())

        self._play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text="Reproduzir / Pausar (Espaço)",
            valign=Gtk.Align.CENTER,
        )
        self._play_btn.add_css_class("circular")
        self._play_btn.add_css_class("stage-play-btn")
        self._play_btn.connect("clicked", lambda _b: self._player.toggle_play_pause())

        next_btn = Gtk.Button(
            icon_name="media-skip-forward-symbolic",
            tooltip_text="Próxima (Ctrl+→)",
            valign=Gtk.Align.CENTER,
        )
        next_btn.add_css_class("flat")
        next_btn.add_css_class("circular")
        next_btn.add_css_class("stage-transport-btn")
        next_btn.connect("clicked", lambda _b: self._player.next_track())

        self._repeat_btn = Gtk.Button(
            icon_name="media-playlist-repeat-symbolic",
            tooltip_text="Repetir",
            valign=Gtk.Align.CENTER,
        )
        self._repeat_btn.add_css_class("flat")
        self._repeat_btn.add_css_class("circular")
        self._repeat_btn.add_css_class("stage-icon-btn")
        self._repeat_btn.connect("clicked", lambda _b: self._player.cycle_repeat_mode())

        controls.append(self._shuffle_btn)
        controls.append(prev_btn)
        controls.append(self._play_btn)
        controls.append(next_btn)
        controls.append(self._repeat_btn)
        self._left_col.append(controls)

        # Volume strip
        vol_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            halign=Gtk.Align.CENTER,
            margin_top=2,
        )
        vol_lo = Gtk.Image.new_from_icon_name("audio-volume-low-symbolic")
        vol_lo.set_pixel_size(14)
        vol_lo.add_css_class("dim-label")
        self._vol_adj = Gtk.Adjustment(
            value=self._player.volume, lower=0.0, upper=1.0, step_increment=0.05
        )
        self._vol_scale = Gtk.Scale(
            orientation=Gtk.Orientation.HORIZONTAL,
            adjustment=self._vol_adj,
            draw_value=False,
            width_request=210,
        )
        self._vol_scale.add_css_class("stage-progress-scale")
        self._vol_scale.connect("value-changed", self._on_vol_changed)
        vol_hi = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
        vol_hi.set_pixel_size(14)
        vol_hi.add_css_class("dim-label")
        vol_row.append(vol_lo)
        vol_row.append(self._vol_scale)
        vol_row.append(vol_hi)
        self._left_col.append(vol_row)

        body.append(self._left_clamp)

        # Right column: Smooth animated Revealer hosting both Lyrics & native Libadwaita Queue card
        self._side_revealer = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT,
            transition_duration=320,
            reveal_child=False,
            visible=False,
            vexpand=True,
            hexpand=False,
        )
        self._side_revealer.connect("notify::child-revealed", self._on_side_revealer_settled)
        self._side_wrap = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            vexpand=True,
            hexpand=True,
            width_request=450,
            margin_start=48,
        )
        self._side_wrap.set_opacity(0.0)

        self._side_stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            transition_duration=220,
            hhomogeneous=False,
            vhomogeneous=False,
            vexpand=True,
            hexpand=True,
        )

        self._lyrics_panel = LyricsPanel(player=player, library=library, show_header=False)
        self._lyrics_panel.add_css_class("stage-lyrics")
        self._side_stack.add_named(self._lyrics_panel, "lyrics")

        # Pure GNOME / Libadwaita glass card for Queue ('A Seguir') — clipped cleanly to rounded corners
        queue_card = Adw.ToolbarView(
            overflow=Gtk.Overflow.HIDDEN,
            vexpand=True,
            hexpand=True,
        )
        queue_card.add_css_class("stage-queue-card")

        queue_header = Adw.HeaderBar(
            show_start_title_buttons=False,
            show_end_title_buttons=False,
        )
        queue_header.add_css_class("flat")
        queue_header.set_title_widget(Adw.WindowTitle(title="A Seguir", subtitle=""))

        self._stage_clear_queue_btn = Gtk.Button(
            label="Limpar",
            sensitive=False,
            tooltip_text="Limpar próximas faixas da fila",
        )
        self._stage_clear_queue_btn.add_css_class("flat")
        self._stage_clear_queue_btn.connect("clicked", lambda _b: self._player.clear_upcoming())
        queue_header.pack_end(self._stage_clear_queue_btn)
        queue_card.add_top_bar(queue_header)

        queue_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)
        queue_sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        queue_body.append(queue_sep)

        self._queue_panel = QueuePanel(
            player=player,
            library=library,
            show_now_playing=False,
        )
        queue_body.append(self._queue_panel)
        queue_card.set_content(queue_body)

        self._side_stack.add_named(queue_card, "queue")

        self._side_wrap.append(self._side_stack)
        self._side_revealer.set_child(self._side_wrap)
        body.append(self._side_revealer)

        toolbar.set_content(body)
        overlay.add_overlay(toolbar)
        overlay.set_measure_overlay(toolbar, True)

        # Responsive breakpoints checking BOTH width AND height so 'Tocando Agora'
        # never overflows vertically or horizontally down to the 540×460 minimum window size:
        #   tier  2: > 1319sp wide AND > 760sp tall (cinema / maximized / fullscreen)
        #   tier  1: <= 1319sp wide OR <= 760sp tall (standard windowed ~1140×740)
        #   tier  0: <= 900sp wide OR <= 630sp tall (compact half-screen)
        #   tier -1: <= 660sp wide OR <= 520sp tall (ultra-compact down to 540×460)
        for cond, tier in (
            ("max-width: 1319sp or max-height: 760sp", 1),
            ("max-width: 900sp or max-height: 630sp", 0),
            ("max-width: 660sp or max-height: 520sp", -1),
        ):
            bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(cond))
            bp.add_setter(self, "stage-tier", tier)
            self.add_breakpoint(bp)

        self._apply_stage_tier(self._size_tier)

        # Reactive player & library signals
        player.connect("track-changed", self._on_track_changed)
        player.connect("queue-changed", lambda _p: self._sync_clear_queue_btn())
        player.connect("state-changed", self._on_state_changed)
        player.connect("progress-changed", self._on_progress_changed)
        player.connect("volume-changed", self._on_volume_changed)
        player.connect("shuffle-changed", self._on_shuffle_changed)
        player.connect("repeat-changed", self._on_repeat_changed)
        library.connect("favorite-changed", lambda _l, t: self._sync_fav(t))
        library.connect("track-updated", self._on_track_updated)

        self._on_track_changed(player, player.current_track)
        self._sync_clear_queue_btn()
        self._on_state_changed(player, player.is_playing)
        self._on_progress_changed(player, player.position, player.duration)
        self._on_shuffle_changed(player, player.shuffle)
        self._on_repeat_changed(player, player.repeat_mode)

    @GObject.Property(type=int, default=2)
    def stage_tier(self) -> int:
        return self._size_tier

    @stage_tier.setter
    def stage_tier(self, value: int) -> None:
        if self._size_tier == value:
            return
        self._size_tier = value
        self._apply_stage_tier(value)

    def _apply_stage_tier(self, tier: int) -> None:
        effective = tier
        self.remove_css_class("stage-compact")
        self.remove_css_class("stage-ultra-compact")
        self.remove_css_class("stage-large")

        if effective >= 2:
            self.add_css_class("stage-large")
            cover_px = 396
            col_w = 436
            self._body.set_margin_top(28 if self._is_fullscreen else 52)
            self._body.set_margin_bottom(24)
            self._body.set_margin_start(32)
            self._body.set_margin_end(32)
            self._left_clamp.set_maximum_size(col_w)
            self._left_clamp.set_tightening_threshold(col_w)
            self._left_col.set_size_request(col_w, -1)
            self._left_col.set_spacing(16)
            self._controls.set_spacing(14)
            self._title_lbl.set_max_width_chars(24)
            self._artist_lbl.set_max_width_chars(38)
            self._side_wrap.set_size_request(540, -1)
            self._side_wrap.set_margin_start(60)
            self._vol_scale.set_size_request(260, -1)
        elif effective == 1:
            cover_px = 292
            col_w = 352
            self._body.set_margin_top(24 if self._is_fullscreen else 48)
            self._body.set_margin_bottom(20)
            self._body.set_margin_start(28)
            self._body.set_margin_end(28)
            self._left_clamp.set_maximum_size(col_w)
            self._left_clamp.set_tightening_threshold(col_w)
            self._left_col.set_size_request(col_w, -1)
            self._left_col.set_spacing(13)
            self._controls.set_spacing(12)
            self._title_lbl.set_max_width_chars(22)
            self._artist_lbl.set_max_width_chars(34)
            self._side_wrap.set_size_request(420, -1)
            self._side_wrap.set_margin_start(44)
            self._vol_scale.set_size_request(204, -1)
        elif effective == 0:
            self.add_css_class("stage-compact")
            cover_px = 196
            col_w = 248
            self._body.set_margin_top(20 if self._is_fullscreen else 44)
            self._body.set_margin_bottom(14)
            self._body.set_margin_start(16)
            self._body.set_margin_end(16)
            self._left_clamp.set_maximum_size(col_w)
            self._left_clamp.set_tightening_threshold(col_w)
            self._left_col.set_size_request(col_w, -1)
            self._left_col.set_spacing(10)
            self._controls.set_spacing(8)
            self._title_lbl.set_max_width_chars(17)
            self._artist_lbl.set_max_width_chars(24)
            self._side_wrap.set_size_request(256, -1)
            self._side_wrap.set_margin_start(18)
            self._vol_scale.set_size_request(156, -1)
        else:
            self.add_css_class("stage-compact")
            self.add_css_class("stage-ultra-compact")
            cover_px = 132
            col_w = 216
            self._body.set_margin_top(16 if self._is_fullscreen else 40)
            self._body.set_margin_bottom(10)
            self._body.set_margin_start(12)
            self._body.set_margin_end(12)
            self._left_clamp.set_maximum_size(col_w)
            self._left_clamp.set_tightening_threshold(col_w)
            self._left_col.set_size_request(col_w, -1)
            self._left_col.set_spacing(6)
            self._controls.set_spacing(4)
            self._title_lbl.set_max_width_chars(14)
            self._artist_lbl.set_max_width_chars(18)
            self._side_wrap.set_size_request(210, -1)
            self._side_wrap.set_margin_start(12)
            self._vol_scale.set_size_request(132, -1)

        if cover_px != self._cover_px:
            self._cover_px = cover_px
            self._cover_frame.set_size_request(cover_px, cover_px)
            cur = self._player.current_track
            if cur is not None:
                self._load_cover_async(cur)

    def _cancel_header_hide_timer(self) -> None:
        if self._header_hide_timer_id != 0:
            GLib.source_remove(self._header_hide_timer_id)
            self._header_hide_timer_id = 0

    def _show_fullscreen_header(self) -> None:
        self._cancel_header_hide_timer()
        if not self._toolbar.get_reveal_top_bars():
            self._toolbar.set_reveal_top_bars(True)

    def _schedule_fullscreen_header_hide(self, delay_ms: int = 1100) -> None:
        self._cancel_header_hide_timer()
        if not self._is_fullscreen or self._pointer_in_top_zone:
            return

        def _do_hide() -> bool:
            self._header_hide_timer_id = 0
            if self._is_fullscreen and not self._pointer_in_top_zone:
                self._toolbar.set_reveal_top_bars(False)
            return False

        self._header_hide_timer_id = GLib.timeout_add(delay_ms, _do_hide)

    def _on_stage_pointer_motion(
        self, _ctrl: Gtk.EventControllerMotion, _x: float, y: float
    ) -> None:
        if not self._is_fullscreen:
            return
        if y <= 68.0:
            self._pointer_in_top_zone = True
            self._show_fullscreen_header()
        elif y > 92.0:
            self._pointer_in_top_zone = False
            if self._toolbar.get_reveal_top_bars() and self._header_hide_timer_id == 0:
                self._schedule_fullscreen_header_hide(1100)

    def _on_stage_pointer_leave(self, _ctrl: Gtk.EventControllerMotion) -> None:
        self._pointer_in_top_zone = False
        if self._is_fullscreen and self._toolbar.get_reveal_top_bars():
            self._schedule_fullscreen_header_hide(650)

    def set_fullscreen_active(self, active: bool) -> None:
        self._is_fullscreen = bool(active)
        self._pointer_in_top_zone = False
        self._cancel_header_hide_timer()
        if active:
            self.add_css_class("is-fullscreen")
            self._fullscreen_btn.set_icon_name("view-restore-symbolic")
            self._fullscreen_btn.set_tooltip_text("Sair da Tela Cheia (F11)")
            self._header.set_show_end_title_buttons(False)
            self._toolbar.set_reveal_top_bars(True)
            self._schedule_fullscreen_header_hide(1250)
        else:
            self.remove_css_class("is-fullscreen")
            self._fullscreen_btn.set_icon_name("view-fullscreen-symbolic")
            self._fullscreen_btn.set_tooltip_text("Tela Cheia (F11)")
            self._header.set_show_end_title_buttons(True)
            self._toolbar.set_reveal_top_bars(True)
        self._apply_stage_tier(self._size_tier)

    def set_backdrop_animated(self, enabled: bool) -> None:
        self._backdrop.set_animated(enabled)

    def pause_animations(self) -> None:
        self._cancel_header_hide_timer()
        self._backdrop.pause_animation()
        self._lyrics_panel.pause_animations()
        if self._side_opacity_anim is not None:
            self._side_opacity_anim.pause()
            self._side_opacity_anim = None

    def _sync_clear_queue_btn(self) -> None:
        self._stage_clear_queue_btn.set_sensitive(bool(self._player.upcoming_tracks))

    def _on_album_link_clicked(self, _btn: Gtk.Button) -> None:
        cur = self._player.current_track
        if cur is not None and cur.album_id:
            self.emit("navigate-album", cur.album_id)

    def _on_side_revealer_settled(self, revealer: Gtk.Revealer, _pspec: object) -> None:
        if not revealer.get_reveal_child() and not revealer.get_child_revealed():
            revealer.set_visible(False)

    def _animate_side_panel(self, reveal: bool, *, instant: bool = False) -> None:
        if reveal:
            self._side_revealer.set_visible(True)
        self._side_revealer.set_reveal_child(reveal)
        target_opacity = 1.0 if reveal else 0.0
        if self._side_opacity_anim is not None:
            self._side_opacity_anim.pause()
            self._side_opacity_anim = None
        if instant or not self.get_mapped():
            self._side_wrap.set_opacity(target_opacity)
            if not reveal:
                self._side_revealer.set_visible(False)
            return
        cur_op = self._side_wrap.get_opacity()
        if abs(cur_op - target_opacity) < 0.01:
            self._side_wrap.set_opacity(target_opacity)
            return
        target = Adw.CallbackAnimationTarget.new(lambda v: self._side_wrap.set_opacity(v))
        spring = Adw.SpringParams.new(0.92, 1.0, 260.0 if reveal else 340.0)
        anim = Adw.SpringAnimation.new(
            self._side_wrap, cur_op, target_opacity, spring, target
        )
        anim.set_clamp(True)
        self._side_opacity_anim = anim
        anim.play()

    def _sync_side_panel(self, *, instant: bool = False) -> None:
        track = self._player.current_track
        has_lyrics = bool(track is not None and track.has_lyrics)
        self._lyrics_btn.set_sensitive(has_lyrics)
        self._lyrics_btn.set_tooltip_text(
            "Mostrar / Ocultar Letras (Ctrl+L)"
            if has_lyrics
            else "Letra indisponível para esta faixa"
        )

        desired = self._active_side_panel
        if desired == "lyrics" and not has_lyrics:
            desired = ""

        self._syncing_side_toggles = True
        self._lyrics_btn.set_active(desired == "lyrics")
        self._queue_btn.set_active(desired == "queue")
        self._syncing_side_toggles = False

        if desired in ("lyrics", "queue"):
            self._side_stack.set_visible_child_name(desired)
            self._animate_side_panel(True, instant=instant)
        else:
            self._animate_side_panel(False, instant=instant)

    def _on_lyrics_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing_side_toggles:
            return
        if btn.get_active():
            self._active_side_panel = "lyrics"
        elif self._active_side_panel == "lyrics":
            self._active_side_panel = ""
        self._sync_side_panel(instant=False)

    def _on_queue_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing_side_toggles:
            return
        if btn.get_active():
            self._active_side_panel = "queue"
        elif self._active_side_panel == "queue":
            self._active_side_panel = ""
        self._sync_side_panel(instant=False)

    def _load_cover_async(self, track: Track) -> None:
        self._cover_token += 1
        tok = self._cover_token

        def _apply_cover(tex, expected=tok) -> None:
            if self._cover_token == expected:
                self._cover_img.set_paintable(tex)

        self._cover_img.set_paintable(
            load_item_cover_async(
                track,
                size=max(584, self._cover_px * 2),
                on_ready=_apply_cover,
            )
        )

    def _on_track_changed(self, _player: PlayerController, track: Track | None) -> None:
        if track is None:
            self._cover_token += 1
            self._cover_img.set_paintable(None)
            self._title_lbl.set_label("Rondino")
            self._artist_lbl.set_label("Nenhuma música tocando")
            self._artist_btn.set_sensitive(False)
            self._window_title.set_subtitle("")
            self._content_badge.set_rating(None)
            self._quality_badge.set_item(None)
            self._fav_btn.set_sensitive(False)
            self._backdrop.set_palette(None, animate=True)
            self._sync_side_panel(instant=False)
            self._sync_clear_queue_btn()
            return

        self._title_lbl.set_label(track.title)
        self._artist_lbl.set_label(
            f"{track.artist} — {track.album}" if track.album else track.artist
        )
        self._artist_btn.set_sensitive(bool(track.album_id))
        self._window_title.set_subtitle(track.album or track.artist)
        self._content_badge.set_rating(track.content_rating)
        self._quality_badge.set_item(track)
        self._fav_btn.set_sensitive(True)
        self._sync_fav(track)
        self._sync_side_panel(instant=False)
        self._sync_clear_queue_btn()
        self._load_cover_async(track)

        self._palette_token += 1
        ptok = self._palette_token
        if track.cover_path:
            get_playlist_cover_manager().load_track_palette_async(
                track.cover_path,
                on_ready=lambda pal, exp=ptok: self._palette_token == exp
                and self._backdrop.set_palette(pal, animate=True),
            )
        else:
            self._backdrop.set_palette(None, animate=True)

    def _on_track_updated(self, _lib: LibraryManager, updated: Track) -> None:
        cur = self._player.current_track
        if cur is not None and cur.track_id == updated.track_id:
            self._on_track_changed(self._player, cur)

    def _sync_fav(self, track: Track | None) -> None:
        cur = self._player.current_track
        if cur is None or (track is not None and track.track_id != cur.track_id):
            return
        self._fav_btn.set_icon_name(
            "starred-symbolic" if cur.is_favorite else "non-starred-symbolic"
        )
        self._fav_btn.set_tooltip_text(
            "Remover dos Favoritos" if cur.is_favorite else "Adicionar aos Favoritos"
        )
        if cur.is_favorite:
            self._fav_btn.add_css_class("is-favorite")
        else:
            self._fav_btn.remove_css_class("is-favorite")

    def _on_fav_clicked(self, _btn: Gtk.Button) -> None:
        cur = self._player.current_track
        if cur is not None:
            self._library.toggle_favorite(cur)

    def _on_state_changed(self, _player: PlayerController, is_playing: bool) -> None:
        self._play_btn.set_icon_name(
            "media-playback-pause-symbolic" if is_playing else "media-playback-start-symbolic"
        )
        self._backdrop.set_playing(is_playing)

    def _on_progress_changed(self, _player: PlayerController, pos: float, dur: float) -> None:
        if dur <= 0:
            return
        self._updating_scale = True
        self._adj.set_upper(dur)
        self._adj.set_value(min(max(0.0, pos), dur))
        self._updating_scale = False
        self._elapsed_lbl.set_label(format_duration(pos))
        self._remaining_lbl.set_label(format_remaining(pos, dur))

    def _on_scale_change_value(self, _scale: Gtk.Scale, _stype: Gtk.ScrollType, val: float) -> bool:
        if self._updating_scale:
            return False
        self._player.seek(val)
        return False

    def _on_vol_changed(self, scale: Gtk.Scale) -> None:
        if self._syncing_volume:
            return
        self._player.set_volume(scale.get_value())

    def _on_volume_changed(self, _player: PlayerController, val: float) -> None:
        self._syncing_volume = True
        self._vol_adj.set_value(val)
        self._syncing_volume = False

    def _on_shuffle_toggled(self, btn: Gtk.ToggleButton) -> None:
        self._player.set_shuffle(bool(btn.get_active()))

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
