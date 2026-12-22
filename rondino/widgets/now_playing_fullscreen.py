"""Apple Music–style Fullscreen 'Tocando Agora' (Stage Mode) with animated color backdrop & giant lyrics."""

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


def _stage_color(rgb: RGB, sat_mult: float = 1.05, val_cap: float = 0.44) -> Gdk.RGBA:
    h, s, v = colorsys.rgb_to_hsv(*rgb)
    s = min(0.88, max(0.18, s * sat_mult))
    v = min(val_cap, max(0.12, v * 0.65))
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return Gdk.RGBA(red=r, green=g, blue=b, alpha=1.0)


class _AnimatedStageBackdrop(Gtk.Widget):
    """GPU-rendered slowly drifting radial ambient mesh derived from album cover colors."""

    def __init__(self) -> None:
        super().__init__(hexpand=True, vexpand=True, can_target=False)
        self._palette: list[RGB] = [(0.16, 0.24, 0.42), (0.28, 0.16, 0.38), (0.12, 0.30, 0.34), (0.22, 0.18, 0.30)]
        self._phase: float = 0.0
        self._playing: bool = False
        self._tick_id: int = 0
        self._last_time_us: int = 0

        self.connect("map", lambda *_a: self._sync_tick())
        self.connect("unmap", lambda *_a: self.pause_animation())

    def set_palette(self, palette: list[RGB] | None) -> None:
        if palette and len(palette) >= 2:
            self._palette = list(palette[:4])
            while len(self._palette) < 4:
                self._palette.append(self._palette[-1])
        else:
            acc = get_system_accent_rgb()
            h, s, v = colorsys.rgb_to_hsv(*acc)
            self._palette = [
                colorsys.hsv_to_rgb((h - 0.05) % 1.0, s, v * 0.5),
                acc,
                colorsys.hsv_to_rgb((h + 0.09) % 1.0, min(0.9, s * 1.1), v * 0.75),
                colorsys.hsv_to_rgb((h + 0.16) % 1.0, s * 0.8, v * 0.4),
            ]
        self.queue_draw()

    def set_playing(self, playing: bool) -> None:
        self._playing = bool(playing)
        self._sync_tick()

    def pause_animation(self) -> None:
        if self._tick_id != 0:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0
        self._last_time_us = 0

    def _sync_tick(self) -> None:
        should_run = self.get_mapped() and self._playing
        if should_run and self._tick_id == 0:
            self._last_time_us = GLib.get_monotonic_time()
            self._tick_id = self.add_tick_callback(self._on_tick)
        elif not should_run:
            self.pause_animation()

    def _on_tick(self, _widget: Gtk.Widget, clock: Gdk.FrameClock) -> bool:
        if not self.get_mapped() or not self._playing:
            self._tick_id = 0
            return GLib.SOURCE_REMOVE
        now_us = clock.get_frame_time()
        if self._last_time_us > 0:
            dt = max(0.0, min(0.1, (now_us - self._last_time_us) / 1_000_000.0))
            self._phase = (self._phase + dt * 0.22) % (math.tau * 100.0)
        self._last_time_us = now_us
        self.queue_draw()
        return GLib.SOURCE_CONTINUE

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        w = float(self.get_width())
        h = float(self.get_height())
        if w <= 0 or h <= 0:
            return

        rect = Graphene.Rect().init(0.0, 0.0, w, h)
        base = _stage_color(self._palette[0], sat_mult=0.85, val_cap=0.16)
        snapshot.append_color(base, rect)

        # 3 slowly orbiting soft color blobs (Apple Music fluid stage feel)
        orbs = (
            (
                0.24 + 0.14 * math.sin(self._phase * 0.8),
                0.28 + 0.12 * math.cos(self._phase * 0.6),
                0.78,
                _stage_color(self._palette[1], sat_mult=1.15, val_cap=0.46),
                0.78,
            ),
            (
                0.76 + 0.13 * math.cos(self._phase * 0.7 + 1.4),
                0.32 + 0.14 * math.sin(self._phase * 0.5 + 0.8),
                0.72,
                _stage_color(self._palette[2], sat_mult=1.18, val_cap=0.44),
                0.68,
            ),
            (
                0.52 + 0.18 * math.sin(self._phase * 0.5 + 2.6),
                0.78 + 0.10 * math.cos(self._phase * 0.9 + 1.1),
                0.80,
                _stage_color(self._palette[3], sat_mult=1.10, val_cap=0.38),
                0.65,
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

        # Subtle dark scrim for guaranteed typography contrast
        scrim = Gdk.RGBA(red=0.03, green=0.03, blue=0.05, alpha=0.34)
        snapshot.append_color(scrim, rect)


class NowPlayingFullscreenView(Gtk.Overlay):
    """Fullscreen Apple Music 'Tocando Agora' stage view with artwork, controls, and giant lyrics."""

    __gsignals__ = {
        "exit-requested": (GObject.SignalFlags.RUN_FIRST, None, ()),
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
        self._show_lyrics: bool = True

        self._backdrop = _AnimatedStageBackdrop()
        self.set_child(self._backdrop)

        root = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            vexpand=True,
            hexpand=True,
            margin_top=14,
            margin_bottom=24,
            margin_start=28,
            margin_end=28,
        )
        self.add_overlay(root)

        # --- Top minimalist stage bar ---
        top_bar = Gtk.CenterBox(hexpand=True, margin_bottom=10)
        self._context_lbl = Gtk.Label(label="Tocando Agora", xalign=0.0)
        self._context_lbl.add_css_class("stage-context-label")
        top_bar.set_start_widget(self._context_lbl)

        top_end = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._lyrics_btn = Gtk.ToggleButton(
            icon_name="rondino-lyrics-symbolic",
            tooltip_text="Mostrar / Ocultar Letras",
            active=True,
        )
        self._lyrics_btn.add_css_class("flat")
        self._lyrics_btn.add_css_class("circular")
        self._lyrics_btn.add_css_class("stage-icon-btn")
        self._lyrics_btn.connect("toggled", self._on_lyrics_toggled)
        top_end.append(self._lyrics_btn)

        exit_btn = Gtk.Button(
            icon_name="view-restore-symbolic",
            tooltip_text="Sair da Tela Cheia (Esc / F11)",
        )
        exit_btn.add_css_class("flat")
        exit_btn.add_css_class("circular")
        exit_btn.add_css_class("stage-icon-btn")
        exit_btn.connect("clicked", lambda _b: self.emit("exit-requested"))
        top_end.append(exit_btn)

        top_bar.set_end_widget(top_end)
        root.append(top_bar)

        # --- Main stage body: Left (Cover + Controls) | Right (Giant Lyrics) ---
        body = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=44,
            vexpand=True,
            hexpand=True,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )

        # Left column
        left_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=16,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
            width_request=360,
        )

        cover_shadow = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        cover_shadow.add_css_class("stage-cover-shadow")
        cover_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN)
        cover_frame.add_css_class("stage-cover-frame")
        cover_frame.set_size_request(310, 310)
        self._cover_img = Gtk.Image(pixel_size=310)
        cover_frame.append(self._cover_img)
        cover_shadow.append(cover_frame)
        left_col.append(cover_shadow)

        # Title + Badges + Favorite
        meta_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, hexpand=True)
        meta_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)

        title_line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._title_lbl = Gtk.Label(
            label="Rondino",
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        self._title_lbl.add_css_class("stage-title")
        self._content_badge = ContentRatingBadge()
        title_line.append(self._title_lbl)
        title_line.append(self._content_badge)
        meta_text.append(title_line)

        self._artist_lbl = Gtk.Label(
            label="Nenhuma música tocando",
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        self._artist_lbl.add_css_class("stage-subtitle")
        meta_text.append(self._artist_lbl)

        self._quality_badge = AudioQualityBadge(compact=False)
        self._quality_badge.add_css_class("on-stage")
        meta_text.append(self._quality_badge)

        self._fav_btn = Gtk.Button(
            icon_name="non-starred-symbolic",
            tooltip_text="Favoritar",
            valign=Gtk.Align.CENTER,
        )
        self._fav_btn.add_css_class("flat")
        self._fav_btn.add_css_class("circular")
        self._fav_btn.add_css_class("stage-icon-btn")
        self._fav_btn.connect("clicked", self._on_fav_clicked)

        meta_row.append(meta_text)
        meta_row.append(self._fav_btn)
        left_col.append(meta_row)

        # Scrubber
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
        self._elapsed_lbl.add_css_class("numeric")
        self._elapsed_lbl.add_css_class("stage-time-label")
        self._remaining_lbl = Gtk.Label(label="-0:00", xalign=1.0)
        self._remaining_lbl.add_css_class("caption")
        self._remaining_lbl.add_css_class("numeric")
        self._remaining_lbl.add_css_class("stage-time-label")
        times_row.set_start_widget(self._elapsed_lbl)
        times_row.set_end_widget(self._remaining_lbl)
        scrubber_col.append(times_row)
        left_col.append(scrubber_col)

        # Transport controls
        controls = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=14,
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
            tooltip_text="Anterior",
            valign=Gtk.Align.CENTER,
        )
        prev_btn.add_css_class("flat")
        prev_btn.add_css_class("circular")
        prev_btn.add_css_class("stage-transport-btn")
        prev_btn.connect("clicked", lambda _b: self._player.previous_track())

        self._play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text="Reproduzir / Pausar",
            valign=Gtk.Align.CENTER,
        )
        self._play_btn.add_css_class("stage-play-btn")
        self._play_btn.connect("clicked", lambda _b: self._player.toggle_play_pause())

        next_btn = Gtk.Button(
            icon_name="media-skip-forward-symbolic",
            tooltip_text="Próxima",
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
            margin_top=4,
        )
        vol_lo = Gtk.Image.new_from_icon_name("audio-volume-low-symbolic")
        vol_lo.set_pixel_size(14)
        vol_lo.add_css_class("stage-time-label")
        self._vol_adj = Gtk.Adjustment(
            value=self._player.volume, lower=0.0, upper=1.0, step_increment=0.05
        )
        self._vol_scale = Gtk.Scale(
            orientation=Gtk.Orientation.HORIZONTAL,
            adjustment=self._vol_adj,
            draw_value=False,
            width_request=200,
        )
        self._vol_scale.add_css_class("stage-progress-scale")
        self._vol_scale.connect("value-changed", self._on_vol_changed)
        vol_hi = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
        vol_hi.set_pixel_size(14)
        vol_hi.add_css_class("stage-time-label")
        vol_row.append(vol_lo)
        vol_row.append(self._vol_scale)
        vol_row.append(vol_hi)
        left_col.append(vol_row)

        body.append(left_col)

        # Right column: Giant Lyrics panel
        self._lyrics_container = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            vexpand=True,
            hexpand=True,
            width_request=420,
        )
        self._lyrics_panel = LyricsPanel(player=player, library=library, show_header=False)
        self._lyrics_panel.add_css_class("stage-lyrics")
        self._lyrics_container.append(self._lyrics_panel)
        body.append(self._lyrics_container)

        root.append(body)

        # Reactive player & library signals
        player.connect("track-changed", self._on_track_changed)
        player.connect("state-changed", self._on_state_changed)
        player.connect("progress-changed", self._on_progress_changed)
        player.connect("volume-changed", self._on_volume_changed)
        player.connect("shuffle-changed", self._on_shuffle_changed)
        player.connect("repeat-changed", self._on_repeat_changed)
        library.connect("favorite-changed", lambda _l, t: self._sync_fav(t))
        library.connect("track-updated", self._on_track_updated)

        self._on_track_changed(player, player.current_track)
        self._on_state_changed(player, player.is_playing)
        self._on_shuffle_changed(player, player.shuffle)
        self._on_repeat_changed(player, player.repeat_mode)

    def pause_animations(self) -> None:
        self._backdrop.pause_animation()
        self._lyrics_panel.pause_animations()

    def _sync_lyrics_visibility(self) -> None:
        track = self._player.current_track
        has_lyrics = bool(track is not None and track.has_lyrics)
        self._lyrics_btn.set_sensitive(has_lyrics)
        self._lyrics_container.set_visible(has_lyrics and self._show_lyrics)

    def _on_lyrics_toggled(self, btn: Gtk.ToggleButton) -> None:
        self._show_lyrics = bool(btn.get_active())
        self._sync_lyrics_visibility()

    def _on_track_changed(self, _player: PlayerController, track: Track | None) -> None:
        if track is None:
            self._title_lbl.set_label("Rondino")
            self._artist_lbl.set_label("Nenhuma música tocando")
            self._context_lbl.set_label("Tocando Agora")
            self._content_badge.set_rating(None)
            self._quality_badge.set_item(None)
            self._fav_btn.set_sensitive(False)
            self._backdrop.set_palette(None)
            self._sync_lyrics_visibility()
            return

        self._title_lbl.set_label(track.title)
        self._artist_lbl.set_label(f"{track.artist} — {track.album}" if track.album else track.artist)
        self._context_lbl.set_label(track.album or "Tocando Agora")
        self._content_badge.set_rating(track.content_rating)
        self._quality_badge.set_item(track)
        self._fav_btn.set_sensitive(True)
        self._sync_fav(track)
        self._sync_lyrics_visibility()

        self._cover_token += 1
        tok = self._cover_token

        def _apply_cover(tex, expected=tok) -> None:
            if self._cover_token == expected:
                self._cover_img.set_from_paintable(tex)

        self._cover_img.set_from_paintable(
            load_item_cover_async(track, size=620, on_ready=_apply_cover)
        )

        self._palette_token += 1
        ptok = self._palette_token
        if track.cover_path:
            get_playlist_cover_manager().load_track_palette_async(
                track.cover_path,
                on_ready=lambda pal, exp=ptok: self._palette_token == exp and self._backdrop.set_palette(pal),
            )
        else:
            self._backdrop.set_palette(None)

    def _on_track_updated(self, _lib: LibraryManager, updated: Track) -> None:
        cur = self._player.current_track
        if cur is not None and cur.track_id == updated.track_id:
            self._on_track_changed(self._player, cur)

    def _sync_fav(self, track: Track | None) -> None:
        cur = self._player.current_track
        if cur is None or (track is not None and track.track_id != cur.track_id):
            return
        self._fav_btn.set_icon_name("starred-symbolic" if cur.is_favorite else "non-starred-symbolic")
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

    def _on_repeat_changed(self, _player: PlayerController, mode: str) -> None:
        if mode == "one":
            self._repeat_btn.set_icon_name("media-playlist-repeat-song-symbolic")
            self._repeat_btn.add_css_class("accent-active")
        elif mode == "all":
            self._repeat_btn.set_icon_name("media-playlist-repeat-symbolic")
            self._repeat_btn.add_css_class("accent-active")
        else:
            self._repeat_btn.set_icon_name("media-playlist-repeat-symbolic")
            self._repeat_btn.remove_css_class("accent-active")
