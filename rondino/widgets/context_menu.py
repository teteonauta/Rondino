"""Window-rooted Gtk.PopoverMenu helper that always displays all items without scrollbars."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gtk


def _count_menu_rows(model: Gio.MenuModel) -> tuple[int, int]:
    """Return (total_items, total_sections) for estimating popup height before mapping."""
    items = 0
    sections = 0
    for idx in range(model.get_n_items()):
        section = model.get_item_link(idx, Gio.MENU_LINK_SECTION)
        if section is not None:
            sections += 1
            sub_items, sub_secs = _count_menu_rows(section)
            items += sub_items
            sections += sub_secs
        else:
            items += 1
    return items, sections


def _find_scrolled_window(widget: Gtk.Widget) -> Gtk.ScrolledWindow | None:
    if isinstance(widget, Gtk.ScrolledWindow):
        return widget
    child = widget.get_first_child()
    while child is not None:
        found = _find_scrolled_window(child)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


def _resolve_popover_host(anchor_widget: Gtk.Widget) -> Gtk.Widget | None:
    """Resolve a safe container host for window-level popovers (never an Adw.OverlaySplitView)."""
    root = anchor_widget.get_root()
    if not isinstance(root, Gtk.Widget):
        return None
    content = root.get_content() if hasattr(root, "get_content") else None
    if isinstance(content, Gtk.Widget) and not isinstance(content, Adw.OverlaySplitView):
        return content
    return anchor_widget


def dismiss_active_context_menu(root_or_host: Gtk.Widget | None) -> None:
    """Safely close and unparent any active context popover rooted under `root_or_host`."""
    if root_or_host is None:
        return
    host = (
        root_or_host.get_content()
        if hasattr(root_or_host, "get_content") and root_or_host.get_content() is not None
        else root_or_host
    )
    active: Gtk.Popover | None = getattr(host, "_rondino_active_popover", None)
    if active is None:
        return
    host._rondino_active_popover = None  # type: ignore[attr-defined]
    try:
        if active.get_visible():
            active.popdown()
    except Exception:
        pass
    try:
        if active.get_parent() is not None:
            active.unparent()
    except Exception:
        pass


def popup_context_menu(
    anchor_widget: Gtk.Widget,
    x: float,
    y: float,
    menu_model: Gio.MenuModel,
    action_groups: dict[str, Gio.ActionGroup] | None = None,
) -> Gtk.PopoverMenu | None:
    """Open an unclipped context menu rooted on the window overlay host with all items visible."""
    parent = _resolve_popover_host(anchor_widget)
    if parent is None:
        return None

    # Dismiss any prior context popover cleanly before opening a new one
    dismiss_active_context_menu(parent)

    pt = Graphene.Point()
    pt.x = float(x)
    pt.y = float(y)
    ok, mapped = anchor_widget.compute_point(parent, pt)
    mx = float(mapped.x) if ok else float(x)
    my = float(mapped.y) if ok else float(y)

    popover = Gtk.PopoverMenu.new_from_model(menu_model)
    popover.add_css_class("rondino-context-menu")
    popover.set_has_arrow(False)
    popover.set_autohide(True)
    popover.set_parent(parent)
    parent._rondino_active_popover = popover  # type: ignore[attr-defined]

    if action_groups:
        for prefix, group in action_groups.items():
            popover.insert_action_group(prefix, group)

    # Estimate true height before popup (unmapped GtkPopover.measure() returns 0)
    num_items, num_sections = _count_menu_rows(menu_model)
    est_h = (num_items * 32) + (max(0, num_sections - 1) * 14) + 32

    win_w = max(1, parent.get_width())
    win_h = max(1, parent.get_height())

    # Disable internal scrolling whenever the full menu fits comfortably inside the window
    sw = _find_scrolled_window(popover)
    if sw is not None and est_h < (win_h - 40):
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.NEVER)

    space_below = win_h - my - 12
    space_above = my - 12

    if space_below >= est_h:
        popover.set_position(Gtk.PositionType.BOTTOM)
        popover.set_halign(Gtk.Align.START if mx < win_w * 0.72 else Gtk.Align.END)
    elif space_above >= est_h:
        popover.set_position(Gtk.PositionType.TOP)
        popover.set_halign(Gtk.Align.START if mx < win_w * 0.72 else Gtk.Align.END)
    else:
        # Side placement can span the full window height without squishing
        popover.set_position(
            Gtk.PositionType.RIGHT if mx < win_w * 0.65 else Gtk.PositionType.LEFT
        )
        popover.set_valign(Gtk.Align.CENTER)

    rect = Gdk.Rectangle()
    rect.x = int(mx)
    rect.y = int(my)
    rect.width = 1
    rect.height = 1
    popover.set_pointing_to(rect)

    def _finish_unparent() -> bool:
        if getattr(parent, "_rondino_active_popover", None) is popover:
            parent._rondino_active_popover = None  # type: ignore[attr-defined]
        if popover.get_parent() is not None:
            popover.unparent()
        return GLib.SOURCE_REMOVE

    def _on_closed(_p: Gtk.Popover) -> None:
        GLib.idle_add(_finish_unparent)

    popover.connect("closed", _on_closed)
    popover.popup()
    return popover
