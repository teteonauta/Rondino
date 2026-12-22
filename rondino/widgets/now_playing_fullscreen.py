"""GNOME HIG / Libadwaita 'Tocando Agora' expanded view with smooth color transitions & giant lyrics.

Opens inside the main window (with native Adw.HeaderBar and optional OS fullscreen toggle),
harmonizing with GNOME Dark & Light themes while offering Apple Music–grade lyrics and atmosphere.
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
from rondino.cover_generator import RGB, get_playlist_cover_manager, get_system_accent_rgb
from rondino.library import LibraryManager
from rondino.models import Track, format_duration, format_remaining
from rondino.player import PlayerController
from rondino.widgets.audio_quality_badge import AudioQualityBadge
from rondino.widgets.content_badge import ContentRatingBadge
from rondino.widgets.lyrics_view import LyricsPanel
from rondino.widgets.queue_view import QueuePanel

_COLOR_TRANSITION_SECONDS = 0.72


def _ease_out_cubic(t: float) -> float:
    inv = 1.0 - max(0.0, min(1.0, t))
    return 1.0 - inv * inv * inv


def _lerp_rgb(a: RGB, b: RGB, t: float) -> RGB:
    return (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    )


def _normalize_palette(palette: list[RGB] | None) -> list[RGB]:
    if palette and len(palette) >= 2:
        out = list(palette[:4])
        while len(out) < 4:
            out.append(out[-1])
        return out
    acc = get_system_accent_rgb()
    h, s, v = colorsys.rgb_to_hsv(*acc)
    return [
        colorsys.hsv_to_rgb((h - 0.05) % 1.0, s * 0.75, max(0.25, v * 0.6)),
        acc,
        colorsys.hsv_to_rgb((h + 0.08) % 1.0, min(0.85, s * 1.05), max(0.30, v * 0.8)),
        colorsys.hsv_to_rgb((h + 0.15) % 1.0, s * 0.70, max(0.22, v * 0.5)),
    ]


def _stage_rgba(rgb: RGB, *, is_dark: bool, sat_mult: float = 1.0, val_cap: float = 0.40) -> Gdk.RGBA:
    h, s, v = colorsys.rgb_to_hsv(*rgb)
    if is_dark:
        s = min(0.74, max(0.14, s * sat_mult))
        v = min(val_cap, max(0.12, v * 0.56))
    else:
        # Soft, airy GNOME Light-mode ambient wash (inspired by Amberol)
        s = min(0.42, max(0.10, s * 0.65 * sat_mult))
        v = min(0.96, max(0.84, 0.88 + v * 0.08))
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return Gdk.RGBA(red=r, green=g, blue=b, alpha=1.0)


class _AnimatedStageBackdrop(Gtk.Widget):
    """GPU ambient backdrop with smooth track-to-track RGB crossfades and Dark/Light GNOME adaptation."""

    def __init__(self) -> None:
        super().__init__(hexpand=True, vexpand=True, can_target=False)
        initial = _normalize_palette(None)
        self._from_palette: list[RGB] = list(initial)
        self._to_palette: list[RGB] = list(initial)
        self._cur_palette: list[RGB] = list(initial)
        self._transition_t: float = 1.0
        self._has_initialized_palette: bool = False
        self._phase: float = 0.0
        self._playing: bool = False
        self._tick_id: int = 0
        self._last_time_us: int = 0

        self._style_manager = Adw.StyleManager.get_default()
        self._style_manager.connect("notify::dark", lambda *_a: self.queue_draw())

        self.connect("map", lambda *_a: self._sync_tick())
        self.connect("unmap", lambda *_a: self.pause_animation())

    def set_palette(self, palette: list[RGB] | None, *, animate: bool = True) -> None:
        target = _normalize_palette(palette)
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

    def pause_animation(self) -> None:
        if self._tick_id != 0:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0
        self._last_time_us = 0

    def _needs_tick(self) -> bool:
        return self.get_mapped() and (self._playing or self._transition_t < 1.0)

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

        if self._playing:
            self._phase = (self._phase + dt * 0.18) % (math.tau * 100.0)

        if self._transition_t < 1.0:
            self._transition_t = min(1.0, self._transition_t + dt / _COLOR_TRANSITION_SECONDS)
            eased = _ease_out_cubic(self._transition_t)
            self._cur_palette = [
                _lerp_rgb(self._from_palette[i], self._to_palette[i], eased)
                for i in range(4)
            ]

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

        # Base Adwaita-harmonized canvas
        base = _stage_rgba(
            self._cur_palette[0],
            is_dark=is_dark,
            sat_mult=0.72,
            val_cap=0.17,
        )
        snapshot.append_color(base, rect)

        # 3 soft gently drifting ambient orbs
        alpha_scale = 0.62 if is_dark else 0.44
        orbs = (
            (
                0.22 + 0.12 * math.sin(self._phase * 0.8),
                0.26 + 0.10 * math.cos(self._phase * 0.6),
                0.76,
                _stage_rgba(self._cur_palette[1], is_dark=is_dark, sat_mult=1.08, val_cap=0.40),
                0.85 * alpha_scale,
            ),
            (
                0.78 + 0.11 * math.cos(self._phase * 0.7 + 1.4),
                0.30 + 0.12 * math.sin(self._phase * 0.5 + 0.8),
                0.70,
                _stage_rgba(self._cur_palette[2], is_dark=is_dark, sat_mult=1.12, val_cap=0.38),
                0.76 * alpha_scale,
            ),
            (
                0.50 + 0.14 * math.sin(self._phase * 0.5 + 2.6),
                0.82 + 0.08 * math.cos(self._phase * 0.9 + 1.1),
                0.78,
                _stage_rgba(self._cur_palette[3], is_dark=is_dark, sat_mult=1.04, val_cap=0.34),
                0.70 * alpha_scale,
            ),
        )

        diag = max(w, h)
        for cx_frac, cy_frac, rad_frac, rgba, peak_alpha in orbs:
            center = Graphene.Point().init(w * cx_frac, h * cy_frac)
            radius = diag * rad_frac
            c_mid = Gdk.RGBA(red=rgba.red, green=rgba.green, blue=rgba.blue, alpha=peak_alpha)
            c_edge = Gdk.RGBA(red=rgba.red, green=rgba.green, blue=rgba.blue, alpha=0.0)
            stop0 = Gsk.ColorStop()
            stop0.offset = 0.0
            stop0.color = c_mid
            stop1 = Gsk.ColorStop()
            stop1.offset = 1.0
            stop1.color = c_edge
            snapshot.append_radial_gradient(
                rect, center, radius, radius, 0.0, 1.0, [stop0, stop1]
            )

        # Gentle GNOME contrast scrim (dark in dark mode, frosted white in light mode)
        scrim = (
            Gdk.RGBA(red=0.06, green=0.06, blue=0.08, alpha=0.28)
            if is_dark
            else Gdk.RGBA(red=0.97, green=0.97, blue=0.98, alpha=0.32)
        )
        snapshot.append_color(scrim, rect)


class NowPlayingFullscreenView(Gtk.Overlay):
    """GNOME HIG 'Tocando Agora' expanded view (windowed by default, with optional fullscreen)."""

    __gsignals__ = {
        "exit-requested": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "fullscreen-toggled": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "navigate-album": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self, player: PlayerController, library: LibraryManager) -> None:
        super().__init__(vexpand=True, hexpand=True)
        self.add_css_class("fullscreen-stage")
        self._player = player
        self._library = library
        self._cover_token: int = 0
        self._palette_token: int = 0
        self._updating_scale: bool = False
        self._syncing_volume: bool = False
        self._syncing_side_toggles: bool = False
        self._active_side_panel: str = "lyrics"  # "lyrics" | "queue" | ""
        self._side_opacity_anim: Adw.TimedAnimation | None = None
        self._is_fullscreen: bool = False

        self._backdrop = _AnimatedStageBackdrop()
        self.set_child(self._backdrop)

        # Native Libadwaita ToolbarView + transparent Adw.HeaderBar for real GNOME look & window buttons
        toolbar = Adw.ToolbarView(vexpand=True, hexpand=True)
        toolbar.add_css_class("stage-toolbar")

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
            tooltip_text="Mostrar / Ocultar Fila (A Seguir)",
            active=False,
        )
        self._queue_btn.connect("toggled", self._on_queue_toggled)
        self._header.pack_end(self._queue_btn)

        self._lyrics_btn = Gtk.ToggleButton(
            icon_name="rondino-lyrics-symbolic",
            tooltip_text="Mostrar / Ocultar Letras",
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
            margin_top=12,
            margin_bottom=28,
            margin_start=32,
            margin_end=32,
        )

        # Left column
        left_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=14,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
            width_request=348,
        )

        cover_shadow = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        cover_shadow.add_css_class("stage-cover-shadow")
        cover_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN)
        cover_frame.add_css_class("stage-cover-frame")
        cover_frame.set_size_request(292, 292)
        self._cover_img = Gtk.Image(pixel_size=292)
        cover_frame.append(self._cover_img)
        cover_shadow.append(cover_frame)
        left_col.append(cover_shadow)

        # Track title + badges + favorite button
        meta_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            hexpand=True,
            margin_top=4,
        )
        meta_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True)

        title_line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._title_lbl = Gtk.Label(
            label="Rondino",
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        self._title_lbl.add_css_class("title-2")
        self._title_lbl.add_css_class("stage-title")
        self._content_badge = ContentRatingBadge()
        title_line.append(self._title_lbl)
        title_line.append(self._content_badge)
        meta_text.append(title_line)

        self._artist_btn = Gtk.Button(
            halign=Gtk.Align.START,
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
        left_col.append(meta_row)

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
        left_col.append(scrubber_col)

        # GNOME circular transport controls
        controls = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=12,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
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
        left_col.append(controls)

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
            width_request=196,
        )
        self._vol_scale.add_css_class("stage-progress-scale")
        self._vol_scale.connect("value-changed", self._on_vol_changed)
        vol_hi = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
        vol_hi.set_pixel_size(14)
        vol_hi.add_css_class("dim-label")
        vol_row.append(vol_lo)
        vol_row.append(self._vol_scale)
        vol_row.append(vol_hi)
        left_col.append(vol_row)

        body.append(left_col)

        # Right column: Smooth animated Revealer hosting both Lyrics & Queue ('A Seguir')
        self._side_revealer = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT,
            transition_duration=320,
            reveal_child=False,
            vexpand=True,
            hexpand=False,
        )
        self._side_wrap = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            vexpand=True,
            hexpand=True,
            width_request=430,
            margin_start=44,
        )
        self._side_wrap.set_opacity(0.0)

        self._side_stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            transition_duration=220,
            vexpand=True,
            hexpand=True,
        )

        self._lyrics_panel = LyricsPanel(player=player, library=library, show_header=False)
        self._lyrics_panel.add_css_class("stage-lyrics")
        self._side_stack.add_named(self._lyrics_panel, "lyrics")

        # Queue ('A Seguir') page styled harmoniously for the ambient GNOME stage
        queue_page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=4,
            vexpand=True,
            hexpand=True,
        )
        queue_page.add_css_class("stage-queue")

        queue_top = Gtk.CenterBox(margin_start=12, margin_end=12, margin_top=4)
        q_title = Gtk.Label(label="Fila de Reprodução", xalign=0.0)
        q_title.add_css_class("heading")
        queue_top.set_start_widget(q_title)

        self._stage_clear_queue_btn = Gtk.Button(
            label="Limpar",
            sensitive=False,
            tooltip_text="Limpar próximas faixas da fila",
        )
        self._stage_clear_queue_btn.add_css_class("flat")
        self._stage_clear_queue_btn.connect("clicked", lambda _b: self._player.clear_upcoming())
        queue_top.set_end_widget(self._stage_clear_queue_btn)
        queue_page.append(queue_top)

        self._queue_panel = QueuePanel(player=player, library=library)
        queue_page.append(self._queue_panel)
        self._side_stack.add_named(queue_page, "queue")

        self._side_wrap.append(self._side_stack)
        self._side_revealer.set_child(self._side_wrap)
        body.append(self._side_revealer)

        toolbar.set_content(body)
        self.add_overlay(toolbar)
        self.set_measure_overlay(toolbar, True)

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

    def set_fullscreen_active(self, active: bool) -> None:
        self._is_fullscreen = bool(active)
        if active:
            self._fullscreen_btn.set_icon_name("view-restore-symbolic")
            self._fullscreen_btn.set_tooltip_text("Sair da Tela Cheia (F11)")
            self._header.set_show_end_title_buttons(False)
        else:
            self._fullscreen_btn.set_icon_name("view-fullscreen-symbolic")
            self._fullscreen_btn.set_tooltip_text("Tela Cheia (F11)")
            self._header.set_show_end_title_buttons(True)

    def pause_animations(self) -> None:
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

    def _animate_side_panel(self, reveal: bool, *, instant: bool = False) -> None:
        self._side_revealer.set_reveal_child(reveal)
        target_opacity = 1.0 if reveal else 0.0
        if self._side_opacity_anim is not None:
            self._side_opacity_anim.pause()
            self._side_opacity_anim = None
        if instant or not self.get_mapped():
            self._side_wrap.set_opacity(target_opacity)
            return
        cur_op = self._side_wrap.get_opacity()
        if abs(cur_op - target_opacity) < 0.01:
            self._side_wrap.set_opacity(target_opacity)
            return
        target = Adw.CallbackAnimationTarget.new(lambda v: self._side_wrap.set_opacity(v))
        duration = 280 if reveal else 210
        anim = Adw.TimedAnimation.new(self._side_wrap, cur_op, target_opacity, duration, target)
        anim.set_easing(Adw.Easing.EASE_OUT_CUBIC)
        self._side_opacity_anim = anim
        anim.play()

    def _sync_side_panel(self, *, instant: bool = False) -> None:
        track = self._player.current_track
        has_lyrics = bool(track is not None and track.has_lyrics)
        self._lyrics_btn.set_sensitive(has_lyrics)
        self._lyrics_btn.set_tooltip_text(
            "Mostrar / Ocultar Letras" if has_lyrics else "Letra indisponível para esta faixa"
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

    def _on_track_changed(self, _player: PlayerController, track: Track | None) -> None:
        if track is None:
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

        self._cover_token += 1
        tok = self._cover_token

        def _apply_cover(tex, expected=tok) -> None:
            if self._cover_token == expected:
                self._cover_img.set_from_paintable(tex)

        self._cover_img.set_from_paintable(
            load_item_cover_async(track, size=584, on_ready=_apply_cover)
        )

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
