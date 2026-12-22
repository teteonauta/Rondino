"""Apple Music inspired 'A Seguir' (Up Next) playback queue side panel.

Virtualized with Gtk.ListView + Gio.ListStore and lazy mapped refresh so queues
with thousands of tracks never freeze playback or UI interactions.
"""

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
from rondino.models import Track
from rondino.player import PlayerController
from rondino.widgets.content_badge import ContentRatingBadge


class _QueueItem(GObject.Object):
    """Lightweight model wrapper pairing a queue index with its Track."""

    def __init__(self, queue_index: int, track: Track) -> None:
        super().__init__()
        self.queue_index = queue_index
        self.track = track


class QueuePanel(Adw.Bin):
    """Side panel showing Now Playing + virtualized upcoming tracks with jump & remove."""

    def __init__(
        self, player: PlayerController, library: LibraryManager | None = None
    ) -> None:
        super().__init__(vexpand=True, hexpand=False)
        self.add_css_class("lyrics-panel")
        self._player = player
        self._dirty: bool = True
        self._refresh_idle_id: int = 0
        self._now_cover_token: int = 0

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)
        self.set_child(root)

        self._stack = Gtk.Stack(vexpand=True, hexpand=True)
        root.append(self._stack)

        empty = Adw.StatusPage(
            icon_name="view-list-symbolic",
            title="Fila vazia",
            description="Reproduza um álbum ou clique com o botão direito em uma música para adicioná-la à fila.",
            vexpand=True,
        )
        empty.add_css_class("compact")
        self._stack.add_named(empty, "empty")

        queue_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
            margin_top=12,
            margin_start=12,
            margin_end=12,
            vexpand=True,
            hexpand=True,
        )

        # --- Now Playing header (static widgets updated in-place) ---
        self._now_heading = Gtk.Label(label="Tocando Agora", xalign=0.0, margin_start=4)
        self._now_heading.add_css_class("caption-heading")
        self._now_heading.add_css_class("dim-label")
        queue_box.append(self._now_heading)

        self._now_row, self._now_cover, self._now_title, self._now_badge, self._now_artist = (
            self._build_now_playing_row()
        )
        queue_box.append(self._now_row)

        # --- Up Next heading ---
        self._next_heading = Gtk.Label(
            label="A Seguir",
            xalign=0.0,
            margin_start=4,
            margin_top=4,
        )
        self._next_heading.add_css_class("caption-heading")
        self._next_heading.add_css_class("dim-label")
        queue_box.append(self._next_heading)

        self._no_upcoming_lbl = Gtk.Label(
            label="Nenhuma outra faixa na fila.",
            xalign=0.0,
            margin_start=4,
            visible=False,
        )
        self._no_upcoming_lbl.add_css_class("caption")
        self._no_upcoming_lbl.add_css_class("dim-label")
        queue_box.append(self._no_upcoming_lbl)

        # --- Virtualized Upcoming Gtk.ListView (O(visible rows), supports 10,000+ tracks) ---
        self._store = Gio.ListStore(item_type=_QueueItem)
        self._selection = Gtk.NoSelection(model=self._store)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)

        self._listview = Gtk.ListView(
            model=self._selection,
            factory=factory,
            single_click_activate=True,
            vexpand=True,
            hexpand=True,
        )
        self._listview.add_css_class("navigation-sidebar")
        self._listview.connect("activate", self._on_item_activated)

        self._scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
        )
        self._scroll.set_child(self._listview)
        queue_box.append(self._scroll)

        self._stack.add_named(queue_box, "queue")

        self.connect("map", self._on_mapped)
        self._player.connect("queue-changed", lambda _p: self._schedule_refresh())
        self._player.connect("track-changed", lambda _p, _t: self._schedule_refresh())
        if library is not None:
            library.connect("track-updated", lambda _l, _t: self._schedule_refresh())
        self._stack.set_visible_child_name("empty")

    def _build_now_playing_row(
        self,
    ) -> tuple[Gtk.Box, Gtk.Image, Gtk.Label, ContentRatingBadge, Gtk.Label]:
        box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            margin_top=4,
            margin_bottom=4,
            margin_start=8,
            margin_end=6,
            valign=Gtk.Align.CENTER,
        )
        cover_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        cover_frame.add_css_class("track-row-cover")
        cover_frame.set_size_request(34, 34)
        img = Gtk.Image(pixel_size=34)
        cover_frame.append(img)
        box.append(cover_frame)

        text_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=1,
            hexpand=True,
            valign=Gtk.Align.CENTER,
        )
        title_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=5,
            hexpand=True,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.CENTER,
        )
        t_lbl = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
            hexpand=False,
        )
        t_lbl.add_css_class("track-row-title")
        t_lbl.add_css_class("is-playing")
        badge = ContentRatingBadge()
        title_row.append(t_lbl)
        title_row.append(badge)

        a_lbl = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        a_lbl.add_css_class("caption")
        a_lbl.add_css_class("dim-label")
        text_col.append(title_row)
        text_col.append(a_lbl)
        box.append(text_col)
        return box, img, t_lbl, badge, a_lbl

    def _setup_row(self, _factory: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
        box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            margin_top=5,
            margin_bottom=5,
            margin_start=6,
            margin_end=6,
            valign=Gtk.Align.CENTER,
        )

        drag_icon = Gtk.Image.new_from_icon_name("list-drag-handle-symbolic")
        drag_icon.set_pixel_size(14)
        drag_icon.add_css_class("dim-label")
        drag_icon.set_tooltip_text("Arraste para reordenar na fila")
        box.append(drag_icon)

        cover_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        cover_frame.add_css_class("track-row-cover")
        cover_frame.set_size_request(34, 34)
        img = Gtk.Image(pixel_size=34)
        cover_frame.append(img)
        box.append(cover_frame)

        text_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=1,
            hexpand=True,
            valign=Gtk.Align.CENTER,
        )
        title_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=5,
            hexpand=True,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.CENTER,
        )
        t_lbl = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
            hexpand=False,
        )
        t_lbl.add_css_class("track-row-title")
        badge = ContentRatingBadge()
        title_row.append(t_lbl)
        title_row.append(badge)

        a_lbl = Gtk.Label(
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        a_lbl.add_css_class("caption")
        a_lbl.add_css_class("dim-label")
        text_col.append(title_row)
        text_col.append(a_lbl)
        box.append(text_col)

        rm_btn = Gtk.Button(
            icon_name="window-close-symbolic",
            tooltip_text="Remover da fila",
            valign=Gtk.Align.CENTER,
        )
        rm_btn.add_css_class("flat")
        rm_btn.add_css_class("queue-remove-btn")
        rm_btn.connect("clicked", self._on_remove_btn_clicked, box)
        box.append(rm_btn)

        # Drag & drop reordering for Up Next queue items
        drag_src = Gtk.DragSource.new()
        drag_src.set_actions(Gdk.DragAction.MOVE)
        drag_src.connect("prepare", self._on_queue_drag_prepare, box)
        box.add_controller(drag_src)

        drop_tgt = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
        drop_tgt.connect("enter", lambda _t, _x, _y, b=box: (b.add_css_class("drop-highlight"), Gdk.DragAction.MOVE)[1])
        drop_tgt.connect("leave", lambda _t, b=box: b.remove_css_class("drop-highlight"))
        drop_tgt.connect("drop", self._on_queue_drop, box)
        box.add_controller(drop_tgt)

        box._RondinoParts = (img, t_lbl, badge, a_lbl)  # type: ignore[attr-defined]
        box._RondinoQueueIdx = -1  # type: ignore[attr-defined]
        box._RondinoCoverToken = 0  # type: ignore[attr-defined]
        list_item.set_child(box)

    def _on_queue_drag_prepare(
        self, _src: Gtk.DragSource, _x: float, _y: float, box: Gtk.Box
    ) -> Gdk.ContentProvider | None:
        idx = getattr(box, "_RondinoQueueIdx", -1)
        if isinstance(idx, int) and idx > self._player.current_index:
            return Gdk.ContentProvider.new_for_value(f"rondino-queue:{idx}")
        return None

    def _on_queue_drop(
        self, _target: Gtk.DropTarget, value: str, _x: float, _y: float, box: Gtk.Box
    ) -> bool:
        box.remove_css_class("drop-highlight")
        if not isinstance(value, str) or not value.startswith("rondino-queue:"):
            return False
        try:
            src_idx = int(value.split(":", 1)[1])
        except ValueError:
            return False
        dst_idx = getattr(box, "_RondinoQueueIdx", -1)
        if isinstance(dst_idx, int) and dst_idx > self._player.current_index:
            return self._player.move_queue_item(src_idx, dst_idx)
        return False

    def _bind_row(self, _factory: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
        entry: _QueueItem = list_item.get_item()
        box: Gtk.Box = list_item.get_child()
        img, t_lbl, badge, a_lbl = box._RondinoParts  # type: ignore[attr-defined]
        box._RondinoQueueIdx = entry.queue_index  # type: ignore[attr-defined]

        track = entry.track
        t_lbl.set_label(track.title)
        badge.set_rating(track.content_rating)
        a_lbl.set_label(track.artist)

        token = getattr(box, "_RondinoCoverToken", 0) + 1
        box._RondinoCoverToken = token  # type: ignore[attr-defined]

        def _apply_tex(tex, b=box, i=img, tok=token) -> None:
            if getattr(b, "_RondinoCoverToken", 0) == tok:
                i.set_from_paintable(tex)

        initial = load_item_cover_async(track, size=68, on_ready=_apply_tex)
        img.set_from_paintable(initial)

    def _on_remove_btn_clicked(self, _btn: Gtk.Button, box: Gtk.Box) -> None:
        idx = getattr(box, "_RondinoQueueIdx", -1)
        if isinstance(idx, int) and idx >= 0:
            self._player.remove_from_queue(idx)

    def _on_item_activated(self, _listview: Gtk.ListView, position: int) -> None:
        entry = self._store.get_item(position)
        if entry is not None:
            self._player.jump_to_queue_index(entry.queue_index)

    def _on_mapped(self, _widget: Gtk.Widget) -> None:
        if self._dirty:
            self.refresh()

    def _schedule_refresh(self) -> None:
        """Coalesce track-changed + queue-changed and skip work while panel is hidden."""
        self._dirty = True
        if not self.get_mapped():
            return
        if self._refresh_idle_id != 0:
            return

        def _run() -> bool:
            self._refresh_idle_id = 0
            if self._dirty and self.get_mapped():
                self.refresh()
            return False

        self._refresh_idle_id = GLib.idle_add(_run)

    def refresh(self) -> None:
        self._dirty = False
        current = self._player.current_track
        upcoming = self._player.upcoming_tracks

        if current is None and not upcoming:
            self._store.remove_all()
            self._stack.set_visible_child_name("empty")
            return

        self._stack.set_visible_child_name("queue")

        has_cur = current is not None
        self._now_heading.set_visible(has_cur)
        self._now_row.set_visible(has_cur)
        if current is not None:
            self._now_title.set_label(current.title)
            self._now_badge.set_rating(current.content_rating)
            self._now_artist.set_label(current.artist)
            self._now_cover_token += 1
            tok = self._now_cover_token

            def _apply_now(tex, expected=tok) -> None:
                if self._now_cover_token == expected:
                    self._now_cover.set_from_paintable(tex)

            self._now_cover.set_from_paintable(
                load_item_cover_async(current, size=68, on_ready=_apply_now)
            )

        self._next_heading.set_label(f"A Seguir ({len(upcoming)})" if upcoming else "A Seguir")

        if not upcoming:
            self._store.remove_all()
            self._no_upcoming_lbl.set_visible(True)
            self._scroll.set_visible(False)
            return

        self._no_upcoming_lbl.set_visible(False)
        self._scroll.set_visible(True)
        items = [_QueueItem(q_idx, trk) for q_idx, trk in upcoming]
        self._store.splice(0, self._store.get_n_items(), items)
