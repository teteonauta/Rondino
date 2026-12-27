"""Apple Music inspired synced & plain lyrics side panel built with Libadwaita."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("GLib", "2.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, GLib, Graphene, Gsk, Gtk, Pango

from rondino.artwork import load_item_cover_async
from rondino.library import LibraryManager
from rondino.models import Track
from rondino.player import PlayerController
from rondino.widgets.content_badge import ContentRatingBadge

_SWEEP_FEATHER_PX = 34.0
_WHITE_OPAQUE = Gdk.RGBA(red=1.0, green=1.0, blue=1.0, alpha=1.0)
_WHITE_CLEAR = Gdk.RGBA(red=1.0, green=1.0, blue=1.0, alpha=0.0)


class _ProgressiveLyricLabel(Gtk.Widget):
    """GPU-accelerated wrapped lyric widget supporting syllable/word karaoke and line sweep."""

    def __init__(
        self,
        text: str,
        word_segments: list[tuple[float, float, str]] | None = None,
    ) -> None:
        super().__init__(
            hexpand=True,
            vexpand=False,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.CENTER,
        )
        self.add_css_class("lyrics-line-label")
        self._text: str = text
        self._word_spans: list[tuple[float, float, int, int]] = []
        if word_segments:
            rebuilt = "".join(seg[2] for seg in word_segments)
            if rebuilt.strip():
                self._text = rebuilt
                byte_cursor = 0
                spans: list[tuple[float, float, int, int]] = []
                for s_ts, e_ts, chunk in word_segments:
                    b_len = len(chunk.encode("utf-8"))
                    s_f = float(s_ts)
                    e_f = max(s_f + 0.03, float(e_ts))
                    spans.append((s_f, e_f, byte_cursor, byte_cursor + b_len))
                    byte_cursor += b_len
                self._word_spans = spans

        self._active: bool = False
        self._progress: float = 0.0
        self._position: float = 0.0
        self._layout: Pango.Layout | None = None
        self._layout_width: int = -1

    @property
    def has_word_timing(self) -> bool:
        return bool(self._word_spans)

    def set_active_progress(self, active: bool, progress: float) -> None:
        clamped = max(0.0, min(1.0, progress))
        # Fine threshold so 100 Hz–240 Hz displays never skip frames on long verses
        if active == self._active and abs(clamped - self._progress) < 0.0003:
            return
        self._active = active
        self._progress = clamped
        self.queue_draw()

    def set_active_time(self, active: bool, position: float) -> None:
        pos = max(0.0, float(position))
        if active == self._active and abs(pos - self._position) < 0.004:
            return
        self._active = active
        self._position = pos
        self.queue_draw()

    def _get_layout(self, width_px: int) -> Pango.Layout:
        w = max(1, width_px)
        if self._layout is None:
            layout = self.create_pango_layout(self._text)
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
            layout.set_alignment(Pango.Alignment.LEFT)
            layout.set_line_spacing(1.24)
            self._layout = layout
            self._layout_width = -1
        if self._layout_width != w:
            self._layout.set_width(w * Pango.SCALE)
            self._layout_width = w
        return self._layout

    def do_css_changed(self, change: Gtk.CssStyleChange) -> None:
        Gtk.Widget.do_css_changed(self, change)
        self._layout = None
        self._layout_width = -1

    def do_get_request_mode(self) -> Gtk.SizeRequestMode:
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(
        self, orientation: Gtk.Orientation, for_size: int
    ) -> tuple[int, int, int, int]:
        if orientation == Gtk.Orientation.HORIZONTAL:
            prev_w = self._layout_width
            layout = self._get_layout(prev_w if prev_w > 0 else 260)
            layout.set_width(-1)
            w, _h = layout.get_pixel_size()
            if prev_w > 0:
                layout.set_width(prev_w * Pango.SCALE)
                self._layout_width = prev_w
            else:
                self._layout_width = -1
            return (1, max(1, w), -1, -1)

        avail = for_size if for_size > 0 else 260
        layout = self._get_layout(avail)
        _w, h = layout.get_pixel_size()
        return (max(1, h), max(1, h), -1, -1)

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        alloc_w = self.get_width()
        alloc_h = self.get_height()
        if alloc_w <= 0 or alloc_h <= 0:
            return

        layout = self._get_layout(alloc_w)
        fg = self.get_color()

        # Word / syllable karaoke mode (true per-syllable timing)
        if self._word_spans:
            if not self._active:
                snapshot.append_layout(layout, fg)
                return
            pos = self._position
            if pos >= self._word_spans[-1][1] + 0.04:
                snapshot.append_layout(layout, fg)
                return

            dim_fg = Gdk.RGBA(
                red=fg.red,
                green=fg.green,
                blue=fg.blue,
                alpha=fg.alpha * 0.34,
            )
            snapshot.append_layout(layout, dim_fg)
            if pos <= self._word_spans[0][0] - 0.02:
                return

            snapshot.push_mask(Gsk.MaskMode.ALPHA)
            p_iter = layout.get_iter()
            while True:
                p_line = p_iter.get_line_readonly()
                line_b0 = p_line.start_index
                line_b1 = line_b0 + p_line.length
                _ink, logical = p_iter.get_line_extents()
                lx = logical.x / Pango.SCALE
                ly = logical.y / Pango.SCALE
                lw = max(1.0, logical.width / Pango.SCALE)
                lh = max(1.0, logical.height / Pango.SCALE)
                line_right = lx + lw

                for s_ts, e_ts, b0, b1 in self._word_spans:
                    if b1 <= line_b0 or b0 >= line_b1:
                        continue
                    if pos <= s_ts:
                        continue
                    ov0 = max(b0, line_b0)
                    ov1 = min(b1, line_b1)
                    if ov1 <= ov0:
                        continue

                    sx0 = layout.index_to_pos(ov0).x / Pango.SCALE
                    if ov1 >= line_b1:
                        sx1 = line_right
                    else:
                        sx1 = layout.index_to_pos(ov1).x / Pango.SCALE
                        if sx1 < sx0:
                            sx1 = line_right
                    sx0 = max(lx, min(line_right, sx0))
                    sx1 = max(sx0, min(line_right, sx1))
                    sw = sx1 - sx0
                    if sw < 0.5:
                        continue

                    seg_p = (pos - s_ts) / max(0.03, e_ts - s_ts)
                    if seg_p >= 1.0:
                        r = Graphene.Rect().init(sx0 - 0.5, ly - 2.0, sw + 1.0, lh + 4.0)
                        snapshot.append_color(_WHITE_OPAQUE, r)
                    else:
                        feather = min(18.0, max(6.0, sw * 0.45))
                        local_head = seg_p * (sw + feather)
                        solid_w = local_head - feather
                        if solid_w > 0.0:
                            r_solid = Graphene.Rect().init(
                                sx0 - 0.5, ly - 2.0, min(sw, solid_w) + 0.5, lh + 4.0
                            )
                            snapshot.append_color(_WHITE_OPAQUE, r_solid)
                        gx0 = sx0 + max(0.0, solid_w)
                        gx1 = sx0 + min(sw, local_head)
                        gw = gx1 - gx0
                        if gw > 0.5:
                            start_alpha = (
                                1.0
                                if solid_w >= 0.0
                                else max(0.0, min(1.0, local_head / feather))
                            )
                            c_start = Gdk.RGBA(
                                red=1.0, green=1.0, blue=1.0, alpha=start_alpha
                            )
                            stop0 = Gsk.ColorStop()
                            stop0.offset = 0.0
                            stop0.color = c_start
                            stop1 = Gsk.ColorStop()
                            stop1.offset = 1.0
                            stop1.color = _WHITE_CLEAR
                            g_rect = Graphene.Rect().init(gx0, ly - 2.0, gw, lh + 4.0)
                            p_start = Graphene.Point().init(gx0, ly)
                            p_end = Graphene.Point().init(gx1, ly)
                            snapshot.append_linear_gradient(
                                g_rect, p_start, p_end, [stop0, stop1]
                            )

                if not p_iter.next_line():
                    break
            snapshot.pop()

            snapshot.append_layout(layout, fg)
            snapshot.pop()
            return

        # Standard line-level progressive sweep fallback
        if not self._active or self._progress >= 0.999:
            snapshot.append_layout(layout, fg)
            return

        # Active line at start (0%): dimmed base only
        dim_fg = Gdk.RGBA(
            red=fg.red,
            green=fg.green,
            blue=fg.blue,
            alpha=fg.alpha * 0.34,
        )
        snapshot.append_layout(layout, dim_fg)
        if self._progress <= 0.001:
            return

        # Collect visual line bounding boxes from Pango so the wipe sweeps across wrapped lines
        lines: list[tuple[float, float, float, float]] = []
        p_iter = layout.get_iter()
        while True:
            _ink, logical = p_iter.get_line_extents()
            lx = logical.x / Pango.SCALE
            ly = logical.y / Pango.SCALE
            lw = logical.width / Pango.SCALE
            lh = logical.height / Pango.SCALE
            lines.append((lx, ly, max(1.0, lw), max(1.0, lh)))
            if not p_iter.next_line():
                break

        total_w = sum(line[2] for line in lines)
        if total_w <= 0.0:
            return

        feather = _SWEEP_FEATHER_PX
        head_px = self._progress * (total_w + feather)

        # GPU alpha mask: solid white behind the sweep head + soft linear gradient at the leading edge
        snapshot.push_mask(Gsk.MaskMode.ALPHA)
        cum_x = 0.0
        for lx, ly, lw, lh in lines:
            local_head = head_px - cum_x
            cum_x += lw
            if local_head <= 0.0:
                break

            solid_end = local_head - feather
            if solid_end >= lw:
                # Entire visual line is already sung
                r = Graphene.Rect().init(0.0, ly - 2.0, float(alloc_w), lh + 4.0)
                snapshot.append_color(_WHITE_OPAQUE, r)
            else:
                if solid_end > 0.0:
                    r_solid = Graphene.Rect().init(
                        0.0, ly - 2.0, lx + solid_end, lh + 4.0
                    )
                    snapshot.append_color(_WHITE_OPAQUE, r_solid)
                gx0 = lx + max(0.0, solid_end)
                gx1 = lx + min(lw + feather, local_head)
                gw = gx1 - gx0
                if gw > 0.5:
                    # Interpolate start alpha if the feather is still entering from the left edge
                    start_alpha = 1.0 if solid_end >= 0.0 else max(0.0, min(1.0, local_head / feather))
                    c_start = Gdk.RGBA(red=1.0, green=1.0, blue=1.0, alpha=start_alpha)
                    stop0 = Gsk.ColorStop()
                    stop0.offset = 0.0
                    stop0.color = c_start
                    stop1 = Gsk.ColorStop()
                    stop1.offset = 1.0
                    stop1.color = _WHITE_CLEAR
                    g_rect = Graphene.Rect().init(gx0, ly - 2.0, gw, lh + 4.0)
                    p_start = Graphene.Point().init(gx0, ly)
                    p_end = Graphene.Point().init(gx1, ly)
                    snapshot.append_linear_gradient(g_rect, p_start, p_end, [stop0, stop1])
        snapshot.pop()

        # Render full-brightness foreground text clipped cleanly through the soft alpha mask
        snapshot.append_layout(layout, fg)
        snapshot.pop()


class LyricsPanel(Adw.Bin):
    """Side panel displaying synced (progressive Apple Music sweep) or plain lyrics."""

    def __init__(
        self,
        player: PlayerController,
        library: LibraryManager | None = None,
        *,
        show_header: bool = True,
    ) -> None:
        super().__init__(vexpand=True, hexpand=False)
        self.add_css_class("lyrics-panel")
        self._player = player
        self._show_header = show_header
        self._current_track: Track | None = None
        # Each entry: (start_ts, end_ts, button, progressive_label)
        self._synced_lines: list[tuple[float, float, Gtk.Button, _ProgressiveLyricLabel]] = []
        self._active_index: int = -1
        self._scroll_anim: Adw.TimedAnimation | None = None
        self._tick_id: int = 0
        self._anchor_pos: float = 0.0
        self._anchor_time_us: int = GLib.get_monotonic_time()
        self._dirty: bool = False
        self._manual_scroll_timers: dict[Gtk.ScrolledWindow, int] = {}
        self._scrollbar_dragging: set[Gtk.ScrolledWindow] = set()
        self._scrollbar_hovering: set[Gtk.ScrolledWindow] = set()

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)
        self.set_child(root)

        # Compact track header inside the lyrics panel
        self._header = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            margin_top=12,
            margin_bottom=10,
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
        title_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=5,
            hexpand=True,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.CENTER,
        )
        self._title_lbl = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            hexpand=False,
        )
        self._title_lbl.add_css_class("heading")
        self._rating_badge = ContentRatingBadge()
        title_row.append(self._title_lbl)
        title_row.append(self._rating_badge)
        self._artist_lbl = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
        )
        self._artist_lbl.add_css_class("caption")
        self._artist_lbl.add_css_class("dim-label")
        title_col.append(title_row)
        title_col.append(self._artist_lbl)
        self._header.append(title_col)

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

        # Page 3: Synced lyrics (Apple Music progressive animated lines)
        self._synced_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
        )
        self._setup_manual_scrollbar(self._synced_scroll)
        self._synced_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_start=14,
            margin_end=14,
            margin_top=14,
            margin_bottom=140,
        )
        self._synced_scroll.set_child(self._synced_box)
        self._stack.add_named(self._synced_scroll, "synced")

        # Page 4: Plain unsynced lyrics (styled identically to synced verses)
        self._plain_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
        )
        self._setup_manual_scrollbar(self._plain_scroll)
        self._plain_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=14,
            margin_start=20,
            margin_end=20,
            margin_top=16,
            margin_bottom=140,
        )
        self._plain_scroll.set_child(self._plain_box)
        self._stack.add_named(self._plain_scroll, "plain")

        self._stack.set_visible_child_name("idle")

        self.connect("map", self._on_mapped)
        self.connect("unmap", self._on_unmapped)
        self._player.connect("track-changed", self._on_track_changed)
        self._player.connect("state-changed", self._on_state_changed)
        self._player.connect("progress-changed", self._on_progress_changed)
        self._player.connect("seeked", self._on_seeked)
        if library is not None:
            library.connect("track-updated", self._on_track_updated)

    # ------------------------------------------------------------------
    # Native refresh-rate Gdk.FrameClock tick (60/100/120/144/240 Hz / VRR)
    # Runs ONLY while mapped & playing (0% CPU when paused or hidden)
    # ------------------------------------------------------------------

    def _set_anchor(self, position: float) -> None:
        self._anchor_pos = position
        self._anchor_time_us = GLib.get_monotonic_time()

    def _sync_tick_callback(self) -> None:
        should_run = (
            self.get_mapped()
            and bool(self._synced_lines)
            and self._player.is_playing
        )
        if should_run and self._tick_id == 0:
            self._set_anchor(self._player.position)
            self._tick_id = self.add_tick_callback(self._on_frame_tick)
        elif not should_run and self._tick_id != 0:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0

    def _on_frame_tick(self, _widget: Gtk.Widget, clock: Gdk.FrameClock) -> bool:
        if not self._synced_lines or not self._player.is_playing or not self.get_mapped():
            self._tick_id = 0
            return GLib.SOURCE_REMOVE
        elapsed = max(0.0, (clock.get_frame_time() - self._anchor_time_us) / 1_000_000.0)
        interp_pos = self._anchor_pos + elapsed
        self._update_active_line(interp_pos, animate=True)
        self._update_active_sweep(interp_pos)
        return GLib.SOURCE_CONTINUE

    def _on_mapped(self, _widget: Gtk.Widget) -> None:
        if self._dirty:
            self._dirty = False
            self._render_track(self._player.current_track)
        elif self._synced_lines:
            self._set_anchor(self._player.position)
            self._update_active_line(self._anchor_pos, animate=False)
            self._update_active_sweep(self._anchor_pos)
        self._sync_tick_callback()

    def _on_unmapped(self, _widget: Gtk.Widget) -> None:
        self.pause_animations()

    def _on_state_changed(self, _player: PlayerController, _is_playing: bool) -> None:
        self._set_anchor(self._player.position)
        self._sync_tick_callback()

    def _on_seeked(self, _player: PlayerController, position: float) -> None:
        self._set_anchor(position)
        if self._synced_lines and self.get_mapped():
            self._update_active_line(position, animate=True)
            self._update_active_sweep(position)

    def _on_track_updated(self, _lib: LibraryManager, track: Track) -> None:
        if self._current_track is not None and self._current_track.track_id == track.track_id:
            self._on_track_changed(self._player, track)

    # ------------------------------------------------------------------
    # Manual-only scrollbar visibility (hidden on programmatic auto-scroll)
    # ------------------------------------------------------------------

    def _setup_manual_scrollbar(self, scroll: Gtk.ScrolledWindow) -> None:
        """Keep the vertical scrollbar hidden on auto-scroll; reveal only on user mouse input."""
        scroll.add_css_class("lyrics-scroll-auto")

        scroll_ctrl = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        scroll_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        scroll_ctrl.connect("scroll", self._on_manual_wheel_scroll, scroll)
        scroll.add_controller(scroll_ctrl)

        click_ctrl = Gtk.GestureClick.new()
        click_ctrl.set_button(0)
        click_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click_ctrl.connect("pressed", self._on_scroll_pointer_pressed, scroll)
        click_ctrl.connect("released", self._on_scroll_pointer_released, scroll)
        scroll.add_controller(click_ctrl)

        motion_ctrl = Gtk.EventControllerMotion.new()
        motion_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        motion_ctrl.connect("motion", self._on_scroll_pointer_motion, scroll)
        motion_ctrl.connect("leave", self._on_scroll_pointer_leave, scroll)
        scroll.add_controller(motion_ctrl)

    def _cancel_scrollbar_hide_timer(self, scroll: Gtk.ScrolledWindow) -> None:
        tid = self._manual_scroll_timers.pop(scroll, 0)
        if tid != 0:
            GLib.source_remove(tid)

    def _reveal_manual_scrollbar(self, scroll: Gtk.ScrolledWindow, *, auto_hide: bool = True) -> None:
        scroll.remove_css_class("lyrics-scroll-auto")
        self._cancel_scrollbar_hide_timer(scroll)
        if auto_hide and scroll not in self._scrollbar_dragging and scroll not in self._scrollbar_hovering:
            self._schedule_scrollbar_hide(scroll)

    def _schedule_scrollbar_hide(self, scroll: Gtk.ScrolledWindow, delay_ms: int = 1400) -> None:
        self._cancel_scrollbar_hide_timer(scroll)

        def _hide() -> bool:
            self._manual_scroll_timers.pop(scroll, None)
            if scroll not in self._scrollbar_dragging and scroll not in self._scrollbar_hovering:
                scroll.add_css_class("lyrics-scroll-auto")
            return False

        self._manual_scroll_timers[scroll] = GLib.timeout_add(delay_ms, _hide)

    def _on_manual_wheel_scroll(
        self,
        _ctrl: Gtk.EventControllerScroll,
        _dx: float,
        _dy: float,
        scroll: Gtk.ScrolledWindow,
    ) -> bool:
        if scroll is self._synced_scroll and self._scroll_anim is not None:
            self._scroll_anim.pause()
            self._scroll_anim = None
        self._reveal_manual_scrollbar(scroll, auto_hide=True)
        return False

    def _on_scroll_pointer_pressed(
        self,
        _gesture: Gtk.GestureClick,
        _n_press: int,
        x: float,
        _y: float,
        scroll: Gtk.ScrolledWindow,
    ) -> None:
        width = scroll.get_width()
        if width > 0 and x >= width - 24:
            self._scrollbar_dragging.add(scroll)
            self._reveal_manual_scrollbar(scroll, auto_hide=False)

    def _on_scroll_pointer_released(
        self,
        _gesture: Gtk.GestureClick,
        _n_press: int,
        _x: float,
        _y: float,
        scroll: Gtk.ScrolledWindow,
    ) -> None:
        if scroll in self._scrollbar_dragging:
            self._scrollbar_dragging.discard(scroll)
            if scroll not in self._scrollbar_hovering:
                self._schedule_scrollbar_hide(scroll, delay_ms=1200)

    def _on_scroll_pointer_motion(
        self,
        _ctrl: Gtk.EventControllerMotion,
        x: float,
        _y: float,
        scroll: Gtk.ScrolledWindow,
    ) -> None:
        width = scroll.get_width()
        near_edge = width > 0 and x >= width - 18
        if near_edge:
            if scroll not in self._scrollbar_hovering:
                self._scrollbar_hovering.add(scroll)
                self._reveal_manual_scrollbar(scroll, auto_hide=False)
        elif scroll in self._scrollbar_hovering:
            self._scrollbar_hovering.discard(scroll)
            if scroll not in self._scrollbar_dragging:
                self._schedule_scrollbar_hide(scroll, delay_ms=900)

    def _on_scroll_pointer_leave(
        self, _ctrl: Gtk.EventControllerMotion, scroll: Gtk.ScrolledWindow
    ) -> None:
        if scroll in self._scrollbar_hovering:
            self._scrollbar_hovering.discard(scroll)
            if scroll not in self._scrollbar_dragging:
                self._schedule_scrollbar_hide(scroll, delay_ms=900)

    def pause_animations(self) -> None:
        if self._tick_id != 0:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0
        if getattr(self, "_scroll_idle_id", 0) != 0:
            GLib.source_remove(self._scroll_idle_id)
            self._scroll_idle_id = 0
        if self._scroll_anim is not None:
            self._scroll_anim.pause()
            self._scroll_anim = None
        for tid in list(self._manual_scroll_timers.values()):
            if tid != 0:
                GLib.source_remove(tid)
        self._manual_scroll_timers.clear()
        self._scrollbar_dragging.clear()
        self._scrollbar_hovering.clear()
        self._synced_scroll.add_css_class("lyrics-scroll-auto")
        self._plain_scroll.add_css_class("lyrics-scroll-auto")

    def _clear_synced_lines(self) -> None:
        self.pause_animations()
        root = self.get_root()
        if isinstance(root, Gtk.Window):
            focus = root.get_focus()
            if focus is not None and focus.is_ancestor(self._synced_box):
                root.set_focus(None)

        self._synced_lines.clear()
        self._active_index = -1
        child = self._synced_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._synced_box.remove(child)
            child = nxt

    def _on_track_changed(self, _player: PlayerController, track: Track | None) -> None:
        self._current_track = track
        self._set_anchor(0.0)
        if not self.get_mapped():
            self._dirty = True
            self._sync_tick_callback()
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
        self._rating_badge.set_rating(track.content_rating)
        self._artist_lbl.set_label(track.artist)
        self._header.set_visible(self._show_header)
        self._header_sep.set_visible(self._show_header)

        if track.synced_lyrics:
            entries = track.synced_lyrics
            word_lines = track.word_synced_lyrics
            total_dur = float(max(track.duration, 0))
            for idx, (ts, text) in enumerate(entries):
                word_segs = word_lines[idx] if idx < len(word_lines) else []
                if word_segs:
                    end_ts = max(ts + 0.15, word_segs[-1][1])
                else:
                    # Estimate natural sung duration for smooth Apple Music sweep pacing:
                    # uses gap to next line, capped so instrumental pauses don't stall the sweep.
                    est_vocal = max(1.8, min(6.5, len(text.strip()) * 0.095 + 0.6))
                    if idx + 1 < len(entries):
                        gap = max(0.35, entries[idx + 1][0] - ts)
                        end_ts = ts + min(gap * 0.92, est_vocal)
                    else:
                        rem = max(0.5, total_dur - ts) if total_dur > ts else est_vocal
                        end_ts = ts + min(rem, est_vocal)

                btn = Gtk.Button(halign=Gtk.Align.FILL, hexpand=True)
                btn.add_css_class("flat")
                btn.add_css_class("lyrics-line-btn")
                btn.add_css_class("upcoming")

                lbl = _ProgressiveLyricLabel(text, word_segments=word_segs or None)
                btn.set_child(lbl)
                btn.connect("clicked", lambda _b, t=ts: self._player.seek(t))
                self._synced_box.append(btn)
                self._synced_lines.append((ts, end_ts, btn, lbl))

            self._stack.set_visible_child_name("synced")
            self._synced_scroll.get_vadjustment().set_value(0.0)
            self._set_anchor(self._player.position)
            self._update_active_line(self._anchor_pos, animate=False)
            self._update_active_sweep(self._anchor_pos)
            self._sync_tick_callback()

        elif track.plain_lyrics.strip():
            self._render_plain_lyrics(track.plain_lyrics.strip())
            self._plain_scroll.get_vadjustment().set_value(0.0)
            self._stack.set_visible_child_name("plain")

        else:
            self._stack.set_visible_child_name("empty")

    def _render_plain_lyrics(self, text: str) -> None:
        child = self._plain_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._plain_box.remove(child)
            child = nxt

        prev_blank = False
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                if not prev_blank:
                    spacer = Gtk.Box(height_request=14)
                    self._plain_box.append(spacer)
                    prev_blank = True
                continue
            prev_blank = False
            lbl = Gtk.Label(
                label=line,
                xalign=0.0,
                wrap=True,
                wrap_mode=Pango.WrapMode.WORD_CHAR,
                selectable=True,
                hexpand=True,
            )
            lbl.add_css_class("lyrics-plain-line")
            self._plain_box.append(lbl)

    def _on_progress_changed(
        self, _player: PlayerController, position: float, _duration: float
    ) -> None:
        now_us = GLib.get_monotonic_time()
        if self._tick_id != 0 and self._player.is_playing:
            est = self._anchor_pos + max(0.0, (now_us - self._anchor_time_us) / 1_000_000.0)
            drift = position - est
            # Gently blend small GStreamer query jitter; hard-snap only on real discontinuity
            if abs(drift) < 0.12:
                self._anchor_pos = est + drift * 0.25
            else:
                self._anchor_pos = position
            self._anchor_time_us = now_us
            return
        self._anchor_pos = position
        self._anchor_time_us = now_us
        if not self._synced_lines or not self.get_mapped():
            return
        self._update_active_line(position, animate=True)
        self._update_active_sweep(position)

    def _update_active_sweep(self, position: float) -> None:
        idx = self._active_index
        if not (0 <= idx < len(self._synced_lines)):
            return
        start_ts, end_ts, _btn, lbl = self._synced_lines[idx]
        if lbl.has_word_timing:
            lbl.set_active_time(True, position)
            return
        span = max(0.25, end_ts - start_ts)
        raw_p = max(0.0, min(1.0, (position - start_ts) / span))
        lbl.set_active_progress(True, raw_p)

    def _update_active_line(self, position: float, animate: bool) -> None:
        new_index = -1
        for idx, (ts, _end_ts, _btn, lbl) in enumerate(self._synced_lines):
            lead = 0.06 if lbl.has_word_timing else 0.12
            if position + lead >= ts:
                new_index = idx
            else:
                break

        if new_index == self._active_index:
            return
        prev_index = self._active_index
        self._active_index = new_index

        if prev_index == -1 or abs(new_index - prev_index) > 1:
            for idx, (_ts, _end_ts, btn, lbl) in enumerate(self._synced_lines):
                btn.remove_css_class("past")
                btn.remove_css_class("active")
                btn.remove_css_class("upcoming")
                if idx < new_index:
                    btn.add_css_class("past")
                    if lbl.has_word_timing:
                        lbl.set_active_time(False, 0.0)
                    else:
                        lbl.set_active_progress(False, 1.0)
                elif idx == new_index:
                    btn.add_css_class("active")
                    if lbl.has_word_timing:
                        lbl.set_active_time(True, position)
                    else:
                        lbl.set_active_progress(True, 0.0)
                else:
                    btn.add_css_class("upcoming")
                    if lbl.has_word_timing:
                        lbl.set_active_time(False, 0.0)
                    else:
                        lbl.set_active_progress(False, 0.0)
        else:
            if 0 <= prev_index < len(self._synced_lines):
                _pts, _pend, pbtn, plbl = self._synced_lines[prev_index]
                pbtn.remove_css_class("active")
                pbtn.add_css_class("past" if prev_index < new_index else "upcoming")
                if plbl.has_word_timing:
                    plbl.set_active_time(False, 0.0)
                else:
                    plbl.set_active_progress(False, 1.0 if prev_index < new_index else 0.0)
            if 0 <= new_index < len(self._synced_lines):
                _nts, _nend, nbtn, nlbl = self._synced_lines[new_index]
                nbtn.remove_css_class("past")
                nbtn.remove_css_class("upcoming")
                nbtn.add_css_class("active")
                if nlbl.has_word_timing:
                    nlbl.set_active_time(True, position)
                else:
                    nlbl.set_active_progress(True, 0.0)

        if 0 <= new_index < len(self._synced_lines):
            target_btn = self._synced_lines[new_index][2]
            if getattr(self, "_scroll_idle_id", 0) != 0:
                GLib.source_remove(self._scroll_idle_id)
            self._scroll_idle_id = GLib.idle_add(self._scroll_to_line, target_btn, animate)

    def _scroll_to_line(self, btn: Gtk.Widget, animate: bool = True) -> bool:
        self._scroll_idle_id = 0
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
        target_val = max(0.0, min(line_center - (page_size * 0.34), upper - page_size))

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
