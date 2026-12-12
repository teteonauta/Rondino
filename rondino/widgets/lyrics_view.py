"""Apple Music inspired synced & plain lyrics side panel built with Libadwaita."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("GLib", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, GLib, Gtk, Pango

from rondino.artwork import load_item_cover_async
from rondino.library import LibraryManager
from rondino.models import Track
from rondino.player import PlayerController


class LyricsPanel(Adw.Bin):
    """Side panel displaying synced (animated) or plain lyrics for the active track."""

    def __init__(self, player: PlayerController, library: LibraryManager | None = None) -> None:
        super().__init__(vexpand=True, hexpand=False)
        self.add_css_class("lyrics-panel")
        self._player = player
        self._current_track: Track | None = None
        self._synced_lines: list[tuple[float, Gtk.Button]] = []
        self._active_index: int = -1
        self._scroll_anim: Adw.TimedAnimation | None = None
        self._dirty: bool = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)
        self.set_child(root)

        # Compact track header inside the lyrics panel
        self._header = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            margin_top=14,
            margin_bottom=12,
            margin_start=16,
            margin_end=16,
            visible=False,
        )
        cover_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        cover_frame.add_css_class("track-row-cover")
        cover_frame.set_size_request(38, 38)
        self._cover_img = Gtk.Image(pixel_size=38)
        cover_frame.append(self._cover_img)
        self._header.append(cover_frame)

        title_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=1,
            valign=Gtk.Align.CENTER,
            hexpand=True,
        )
        self._title_lbl = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
        )
        self._title_lbl.add_css_class("heading")
        self._artist_lbl = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
        )
        self._artist_lbl.add_css_class("caption")
        self._artist_lbl.add_css_class("dim-label")
        title_col.append(self._title_lbl)
        title_col.append(self._artist_lbl)
        self._header.append(title_col)

        self._mode_badge = Gtk.Label(valign=Gtk.Align.CENTER)
        self._mode_badge.add_css_class("caption")
        self._mode_badge.add_css_class("lyrics-mode-badge")
        self._header.append(self._mode_badge)

        root.append(self._header)
        self._header_sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL, visible=False)
        root.append(self._header_sep)

        # Main lyrics body stack
        self._stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            transition_duration=180,
            vexpand=True,
            hexpand=True,
        )
        root.append(self._stack)

        # Page 1: Idle
        idle_status = Adw.StatusPage(
            icon_name="rondino-lyrics-symbolic",
            title="Letras",
            description="Reproduza uma música para acompanhar a letra aqui.",
            vexpand=True,
        )
        idle_status.add_css_class("compact")
        self._stack.add_named(idle_status, "idle")

        # Page 2: Empty (track has no lyrics)
        empty_status = Adw.StatusPage(
            icon_name="rondino-lyrics-symbolic",
            title="Sem letra disponível",
            description="Esta faixa não possui letra sincronizada ou em texto.",
            vexpand=True,
        )
        empty_status.add_css_class("compact")
        self._stack.add_named(empty_status, "empty")

        # Page 3: Synced lyrics (Apple Music animated lines)
        self._synced_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
        )
        self._synced_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            margin_start=16,
            margin_end=16,
            margin_top=72,
            margin_bottom=140,
        )
        self._synced_scroll.set_child(self._synced_box)
        self._stack.add_named(self._synced_scroll, "synced")

        # Page 4: Plain unsynced lyrics
        plain_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
        )
        self._plain_label = Gtk.Label(
            xalign=0.0,
            yalign=0.0,
            wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
            selectable=True,
            margin_start=18,
            margin_end=18,
            margin_top=18,
            margin_bottom=112,
        )
        self._plain_label.add_css_class("lyrics-plain-text")
        plain_scroll.set_child(self._plain_label)
        self._stack.add_named(plain_scroll, "plain")

        self._stack.set_visible_child_name("idle")

        self.connect("map", self._on_mapped)
        self._player.connect("track-changed", self._on_track_changed)
        self._player.connect("progress-changed", self._on_progress_changed)
        if library is not None:
            library.connect("track-updated", self._on_track_updated)

    def _on_mapped(self, _widget: Gtk.Widget) -> None:
        if self._dirty:
            self._dirty = False
            self._render_track(self._player.current_track)
        elif self._synced_lines:
            self._update_active_line(self._player.position, animate=False)

    def _on_track_updated(self, _lib: LibraryManager, track: Track) -> None:
        if self._current_track is not None and self._current_track.track_id == track.track_id:
            self._on_track_changed(self._player, track)

    def _clear_synced_lines(self) -> None:
        self._synced_lines.clear()
        self._active_index = -1
        child = self._synced_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._synced_box.remove(child)
            child = nxt

    def _on_track_changed(self, _player: PlayerController, track: Track | None) -> None:
        self._current_track = track
        if not self.get_mapped():
            self._dirty = True
            return
        self._dirty = False
        self._render_track(track)

    def _render_track(self, track: Track | None) -> None:
        self._clear_synced_lines()

        if track is None:
            self._header.set_visible(False)
            self._header_sep.set_visible(False)
            self._stack.set_visible_child_name("idle")
            return

        self._cover_token = getattr(self, "_cover_token", 0) + 1
        tok = self._cover_token
        self._cover_img.set_from_paintable(
            load_item_cover_async(
                track,
                size=76,
                on_ready=lambda tex, t=tok: self._cover_img.set_from_paintable(tex)
                if getattr(self, "_cover_token", 0) == t
                else None,
            )
        )
        self._title_lbl.set_label(track.title)
        self._artist_lbl.set_label(track.artist)
        self._header.set_visible(True)
        self._header_sep.set_visible(True)

        if track.synced_lyrics:
            self._mode_badge.set_label("Sincronizada")
            self._mode_badge.set_visible(True)
            for ts, text in track.synced_lyrics:
                btn = Gtk.Button(halign=Gtk.Align.FILL, hexpand=True)
                btn.add_css_class("flat")
                btn.add_css_class("lyrics-line-btn")
                btn.add_css_class("upcoming")
                lbl = Gtk.Label(
                    label=text,
                    xalign=0.0,
                    wrap=True,
                    wrap_mode=Pango.WrapMode.WORD_CHAR,
                    hexpand=True,
                )
                lbl.add_css_class("lyrics-line-label")
                btn.set_child(lbl)
                btn.connect("clicked", lambda _b, t=ts: self._player.seek(t))
                self._synced_box.append(btn)
                self._synced_lines.append((ts, btn))

            self._stack.set_visible_child_name("synced")
            self._synced_scroll.get_vadjustment().set_value(0.0)
            self._update_active_line(self._player.position, animate=False)

        elif track.plain_lyrics.strip():
            self._mode_badge.set_label("Texto")
            self._mode_badge.set_visible(True)
            self._plain_label.set_label(track.plain_lyrics.strip())
            self._stack.set_visible_child_name("plain")

        else:
            self._mode_badge.set_visible(False)
            self._stack.set_visible_child_name("empty")

    def _on_progress_changed(
        self, _player: PlayerController, position: float, _duration: float
    ) -> None:
        if not self._synced_lines or not self.get_mapped():
            return
        self._update_active_line(position, animate=True)

    def _update_active_line(self, position: float, animate: bool) -> None:
        new_index = -1
        for idx, (ts, _btn) in enumerate(self._synced_lines):
            if position + 0.15 >= ts:
                new_index = idx
            else:
                break

        if new_index == self._active_index:
            return
        prev_index = self._active_index
        self._active_index = new_index

        if prev_index == -1 or abs(new_index - prev_index) > 1:
            for idx, (_ts, btn) in enumerate(self._synced_lines):
                btn.remove_css_class("past")
                btn.remove_css_class("active")
                btn.remove_css_class("upcoming")
                if idx < new_index:
                    btn.add_css_class("past")
                elif idx == new_index:
                    btn.add_css_class("active")
                else:
                    btn.add_css_class("upcoming")
        else:
            # Fast incremental path during normal sequential playback (touches only 2 rows!)
            if 0 <= prev_index < len(self._synced_lines):
                pbtn = self._synced_lines[prev_index][1]
                pbtn.remove_css_class("active")
                pbtn.add_css_class("past" if prev_index < new_index else "upcoming")
            if 0 <= new_index < len(self._synced_lines):
                nbtn = self._synced_lines[new_index][1]
                nbtn.remove_css_class("past")
                nbtn.remove_css_class("upcoming")
                nbtn.add_css_class("active")

        if 0 <= new_index < len(self._synced_lines):
            target_btn = self._synced_lines[new_index][1]
            if animate:
                GLib.idle_add(self._scroll_to_line, target_btn)
            else:
                GLib.idle_add(self._scroll_to_line, target_btn, False)

    def _scroll_to_line(self, btn: Gtk.Widget, animate: bool = True) -> bool:
        if not self.get_mapped() or not btn.get_mapped():
            return False
        ok, bounds = btn.compute_bounds(self._synced_box)
        if not ok:
            return False

        vadj = self._synced_scroll.get_vadjustment()
        page_size = vadj.get_page_size()
        upper = vadj.get_upper()
        if page_size <= 0 or upper <= page_size:
            return False

        line_center = bounds.origin.y + (bounds.size.height / 2.0)
        # Position active line slightly above vertical center (Apple Music feel)
        target_val = max(0.0, min(line_center - (page_size * 0.38), upper - page_size))

        if not animate:
            vadj.set_value(target_val)
            return False

        if self._scroll_anim is not None:
            self._scroll_anim.pause()

        target = Adw.CallbackAnimationTarget.new(lambda val: vadj.set_value(val))
        self._scroll_anim = Adw.TimedAnimation.new(
            self._synced_scroll,
            vadj.get_value(),
            target_val,
            420,
            target,
        )
        self._scroll_anim.set_easing(Adw.Easing.EASE_OUT_CUBIC)
        self._scroll_anim.play()
        return False
