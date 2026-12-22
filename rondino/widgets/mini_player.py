"""Compact floating Mini Player window for controlling Rondino alongside other apps."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gtk, Pango

from rondino.artwork import load_item_cover_async
from rondino.library import LibraryManager
from rondino.models import Track
from rondino.player import PlayerController
from rondino.widgets.audio_quality_badge import AudioQualityBadge
from rondino.widgets.content_badge import ContentRatingBadge


class MiniPlayerWindow(Adw.Window):
    """Compact GNOME HIG Mini Player window with cover, metadata, progress, and transport controls."""

    def __init__(
        self,
        application: Adw.Application,
        player: PlayerController,
        library: LibraryManager,
        on_restore_main,
    ) -> None:
        super().__init__(
            application=application,
            title="Rondino Mini Player",
            default_width=364,
            default_height=148,
            resizable=False,
        )
        self.add_css_class("mini-player-window")
        self._player = player
        self._library = library
        self._on_restore_main = on_restore_main
        self._cover_token: int = 0
        self._updating_scale: bool = False
        self._signal_ids: list[tuple[object, int]] = []

        toolbar = Adw.ToolbarView()

        header = Adw.HeaderBar(
            show_start_title_buttons=False,
            show_end_title_buttons=True,
        )
        header.add_css_class("flat")

        expand_btn = Gtk.Button(
            icon_name="view-fullscreen-symbolic",
            tooltip_text="Voltar para a janela principal do Rondino",
        )
        expand_btn.add_css_class("flat")
        expand_btn.connect("clicked", self._on_expand_clicked)
        header.pack_start(expand_btn)

        title_lbl = Gtk.Label(label="Mini Player")
        title_lbl.add_css_class("caption-heading")
        title_lbl.add_css_class("dim-label")
        header.set_title_widget(title_lbl)
        toolbar.add_top_bar(header)

        body = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
            margin_top=2,
            margin_bottom=12,
            margin_start=14,
            margin_end=14,
        )

        # Row 1: Cover + Title/Artist + Favorite
        info_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, hexpand=True)
        cover_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        cover_frame.add_css_class("floating-cover-frame")
        cover_frame.set_size_request(54, 54)
        self._cover_img = Gtk.Image(pixel_size=54)
        cover_frame.append(self._cover_img)
        info_row.append(cover_frame)

        text_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=2,
            valign=Gtk.Align.CENTER,
            hexpand=True,
        )
        title_line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self._title_lbl = Gtk.Label(
            label="Rondino",
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        self._title_lbl.add_css_class("floating-track-title")
        self._content_badge = ContentRatingBadge()
        title_line.append(self._title_lbl)
        title_line.append(self._content_badge)
        text_col.append(title_line)

        sub_line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._artist_lbl = Gtk.Label(
            label="Nenhuma música tocando",
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        self._artist_lbl.add_css_class("caption")
        self._artist_lbl.add_css_class("dim-label")
        self._quality_badge = AudioQualityBadge(compact=True)
        sub_line.append(self._artist_lbl)
        sub_line.append(self._quality_badge)
        text_col.append(sub_line)
        info_row.append(text_col)

        self._fav_btn = Gtk.Button(
            icon_name="non-starred-symbolic",
            tooltip_text="Favoritar",
            valign=Gtk.Align.CENTER,
        )
        self._fav_btn.add_css_class("flat")
        self._fav_btn.add_css_class("circular")
        self._fav_btn.connect("clicked", self._on_fav_clicked)
        info_row.append(self._fav_btn)
        body.append(info_row)

        # Row 2: Slim scrubber
        self._adj = Gtk.Adjustment(value=0.0, lower=0.0, upper=100.0, step_increment=1.0)
        self._scale = Gtk.Scale(
            orientation=Gtk.Orientation.HORIZONTAL,
            adjustment=self._adj,
            draw_value=False,
            hexpand=True,
        )
        self._scale.add_css_class("floating-progress-scale")
        self._scale.connect("change-value", self._on_scale_change_value)
        body.append(self._scale)

        # Row 3: Transport buttons
        controls = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        prev_btn = Gtk.Button(
            icon_name="media-skip-backward-symbolic",
            tooltip_text="Anterior",
        )
        prev_btn.add_css_class("flat")
        prev_btn.add_css_class("floating-transport-btn")
        prev_btn.connect("clicked", lambda _b: self._player.previous_track())

        self._play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text="Reproduzir / Pausar",
        )
        self._play_btn.add_css_class("floating-play-btn")
        self._play_btn.connect("clicked", lambda _b: self._player.toggle_play_pause())

        next_btn = Gtk.Button(
            icon_name="media-skip-forward-symbolic",
            tooltip_text="Próxima",
        )
        next_btn.add_css_class("flat")
        next_btn.add_css_class("floating-transport-btn")
        next_btn.connect("clicked", lambda _b: self._player.next_track())

        controls.append(prev_btn)
        controls.append(self._play_btn)
        controls.append(next_btn)
        body.append(controls)

        toolbar.set_content(body)
        self.set_content(toolbar)

        self._connect_managed(player, "track-changed", self._on_track_changed)
        self._connect_managed(player, "state-changed", self._on_state_changed)
        self._connect_managed(player, "progress-changed", self._on_progress_changed)
        self._connect_managed(library, "favorite-changed", lambda _l, t: self._sync_fav(t))
        self._connect_managed(library, "track-updated", self._on_track_updated)

        self.connect("close-request", self._on_close_request)

        self._on_track_changed(player, player.current_track)
        self._on_state_changed(player, player.is_playing)
        self._on_progress_changed(player, player.position, player.duration)

    def _connect_managed(self, obj, signal_name: str, handler) -> None:
        sid = obj.connect(signal_name, handler)
        self._signal_ids.append((obj, sid))

    def cleanup(self) -> None:
        for obj, sid in self._signal_ids:
            try:
                obj.disconnect(sid)
            except Exception:
                pass
        self._signal_ids.clear()

    def _on_close_request(self, _win: Gtk.Window) -> bool:
        self.set_visible(False)
        return True

    def _on_expand_clicked(self, _btn: Gtk.Button) -> None:
        self.set_visible(False)
        if self._on_restore_main is not None:
            self._on_restore_main()

    def _on_track_changed(self, _player: PlayerController, track: Track | None) -> None:
        if track is None:
            self._title_lbl.set_label("Rondino")
            self._artist_lbl.set_label("Nenhuma música tocando")
            self._content_badge.set_rating(None)
            self._quality_badge.set_item(None)
            self._fav_btn.set_sensitive(False)
            self._scale.set_sensitive(False)
            return

        self._title_lbl.set_label(track.title)
        self._artist_lbl.set_label(track.artist)
        self._content_badge.set_rating(track.content_rating)
        self._quality_badge.set_item(track)
        self._fav_btn.set_sensitive(True)
        self._scale.set_sensitive(True)
        self._sync_fav(track)

        self._cover_token += 1
        tok = self._cover_token

        def _apply(tex, expected=tok) -> None:
            if self._cover_token == expected:
                self._cover_img.set_from_paintable(tex)

        self._cover_img.set_from_paintable(
            load_item_cover_async(track, size=108, on_ready=_apply)
        )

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

    def _on_progress_changed(self, _player: PlayerController, pos: float, dur: float) -> None:
        if dur <= 0:
            return
        self._updating_scale = True
        self._adj.set_upper(dur)
        self._adj.set_value(min(max(0.0, pos), dur))
        self._updating_scale = False

    def _on_scale_change_value(self, _scale: Gtk.Scale, _stype: Gtk.ScrollType, val: float) -> bool:
        if self._updating_scale:
            return False
        self._player.seek(val)
        return False
