"""Synchronous zero-flicker fixed-card grid layout with harmonic spacing."""

from __future__ import annotations

import math

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk

# 3 fixed user-controlled cover sizes (px); window resizing never alters cover dimensions
GRID_COVER_SIZES: dict[str, int] = {
    "small": 116,
    "medium": 152,
    "large": 196,
}

GRID_ROW_SPACING: dict[str, int] = {
    "small": 12,
    "medium": 14,
    "large": 18,
}

CARD_HORIZONTAL_PADDING = 14  # 6px*2 card padding + 1px*2 cover border
GRID_BASE_MARGIN = 16  # aligns card cover edge (16 + 6 = 22px) with .content-view-header
GRID_MIN_GAP = 12
GRID_TOP_PADDING = 6
GRID_BOTTOM_PADDING = 112  # keeps last row cleanly scrollable above raised floating player bar


def compute_harmonic_grid(avail_width: float, cover_size: int) -> tuple[int, int, int]:
    """Compute (cols, column_spacing, start_x) for fixed-size cards at exact avail_width.

    Cover sizes stay invariant at every window width; extra horizontal space before
    another column fits is distributed harmonically between columns and outer margins.
    When only 1 column fits, the column is centered horizontally.
    """
    card_w = cover_size + CARD_HORIZONTAL_PADDING
    usable = max(0.0, avail_width - 2.0 * GRID_BASE_MARGIN)
    cols = max(1, int((usable + GRID_MIN_GAP) // (card_w + GRID_MIN_GAP)))

    if cols == 1:
        start_x = max(GRID_BASE_MARGIN, int((avail_width - card_w) // 2))
        return 1, 0, start_x

    free = max(0.0, usable - cols * card_w)
    surplus = max(0.0, free - (cols - 1) * GRID_MIN_GAP)
    # Give each inner gap weight 1.0 and each outer margin weight 0.5 (total = cols)
    extra_side = int(round(0.5 * surplus / cols))
    start_x = GRID_BASE_MARGIN + extra_side
    remaining_for_gaps = max(0.0, surplus - 2.0 * extra_side)
    col_spacing = GRID_MIN_GAP + int(remaining_for_gaps // (cols - 1))
    return cols, col_spacing, start_x


class HarmonicGridLayout(Gtk.LayoutManager):
    """Single-pass synchronous Gtk.LayoutManager for flicker-free fixed-size grids."""

    def __init__(self, cover_size: int, row_spacing: int) -> None:
        super().__init__()
        self._cover_size = cover_size
        self._row_spacing = row_spacing
        self.last_cols: int = 1
        self.last_gap: int = 0
        self.last_start_x: int = GRID_BASE_MARGIN
        self.last_width: int = 0

    @property
    def cover_size(self) -> int:
        return self._cover_size

    @property
    def card_width(self) -> int:
        return self._cover_size + CARD_HORIZONTAL_PADDING

    def set_metrics(self, cover_size: int, row_spacing: int) -> None:
        if cover_size == self._cover_size and row_spacing == self._row_spacing:
            return
        self._cover_size = cover_size
        self._row_spacing = row_spacing
        self.layout_changed()

    def _visible_children(self, widget: Gtk.Widget) -> list[Gtk.Widget]:
        out: list[Gtk.Widget] = []
        child = widget.get_first_child()
        while child is not None:
            if child.should_layout():
                out.append(child)
            child = child.get_next_sibling()
        return out

    def do_get_request_mode(self, _widget: Gtk.Widget) -> Gtk.SizeRequestMode:
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(
        self, widget: Gtk.Widget, orientation: Gtk.Orientation, for_size: int
    ) -> tuple[int, int, int, int]:
        card_w = self.card_width
        if orientation == Gtk.Orientation.HORIZONTAL:
            min_w = card_w + 2 * GRID_BASE_MARGIN
            return (min_w, min_w, -1, -1)

        children = self._visible_children(widget)
        if not children:
            h = GRID_TOP_PADDING + GRID_BOTTOM_PADDING
            return (h, h, -1, -1)

        avail = for_size if for_size > 0 else (card_w + 2 * GRID_BASE_MARGIN)
        cols, _gap, _start_x = compute_harmonic_grid(avail, self._cover_size)

        # All grid cards share identical fixed geometry (square cover + 2 single-line labels);
        # measuring the first card avoids O(N) Python->GTK measure calls on every animation frame.
        _min_h, row_h, _, _ = children[0].measure(Gtk.Orientation.VERTICAL, card_w)

        rows = math.ceil(len(children) / cols)
        total_h = (
            GRID_TOP_PADDING
            + rows * row_h
            + max(0, rows - 1) * self._row_spacing
            + GRID_BOTTOM_PADDING
        )
        return (total_h, total_h, -1, -1)

    def do_allocate(self, widget: Gtk.Widget, width: int, _height: int, _baseline: int) -> None:
        children = self._visible_children(widget)
        card_w = self.card_width
        cols, col_spacing, start_x = compute_harmonic_grid(width, self._cover_size)

        self.last_width = width
        self.last_cols = cols
        self.last_gap = col_spacing
        self.last_start_x = start_x

        if not children:
            return

        _min_h, row_h, _, _ = children[0].measure(Gtk.Orientation.VERTICAL, card_w)

        rect = Gdk.Rectangle()
        rect.width = card_w
        rect.height = row_h

        for idx, child in enumerate(children):
            col = idx % cols
            row = idx // cols
            rect.x = start_x + col * (card_w + col_spacing)
            rect.y = GRID_TOP_PADDING + row * (row_h + self._row_spacing)
            child.size_allocate(rect, -1)


class HarmonicGrid(Gtk.Widget):
    """Zero-flicker fixed-card grid widget driven synchronously by HarmonicGridLayout."""

    def __init__(self, cover_size: int, row_spacing: int) -> None:
        super().__init__(
            hexpand=True,
            vexpand=False,
            valign=Gtk.Align.START,
        )
        self.add_css_class("harmonic-grid")
        self._layout = HarmonicGridLayout(cover_size=cover_size, row_spacing=row_spacing)
        self.set_layout_manager(self._layout)

    @property
    def grid_layout(self) -> HarmonicGridLayout:
        return self._layout

    def set_metrics(self, cover_size: int, row_spacing: int) -> None:
        self._layout.set_metrics(cover_size, row_spacing)

    def append(self, child: Gtk.Widget) -> None:
        child.set_parent(self)

    def remove(self, child: Gtk.Widget) -> None:
        if child.get_parent() is self:
            child.unparent()

    def reorder_children(self, ordered: list[Gtk.Widget]) -> None:
        prev: Gtk.Widget | None = None
        for child in ordered:
            if child.get_parent() is self:
                child.insert_after(self, prev)
                prev = child
        self.queue_resize()

    def do_dispose(self) -> None:
        child = self.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            child.unparent()
            child = nxt
        Gtk.Widget.do_dispose(self)
