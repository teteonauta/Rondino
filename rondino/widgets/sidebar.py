"""Navigation sidebar with reorderable 'Biblioteca' section and playlist context menus."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GObject", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, GObject, Gtk, Pango

from rondino.library import LibraryManager
from rondino.models import Playlist
from rondino.preferences import DEFAULT_LIBRARY_ORDER
from rondino.widgets.context_menu import popup_context_menu

LIBRARY_ITEMS_META: dict[str, tuple[str, str]] = {
    "recent": ("Adicionadas Recentemente", "document-open-recent-symbolic"),
    "artists": ("Artistas", "avatar-default-symbolic"),
    "albums": ("Álbuns", "media-optical-symbolic"),
    "songs": ("Músicas", "audio-x-generic-symbolic"),
    "genres": ("Gêneros", "rondino-genre-symbolic"),
}


class _SidebarRow(Gtk.ListBoxRow):
    """Selectable navigation item in the Rondino sidebar."""

    def __init__(
        self,
        view_id: str,
        label: str,
        icon_name: str,
        payload: str = "",
        count_text: str = "",
        is_library_item: bool = False,
        on_drop_reorder=None,
    ) -> None:
        super().__init__()
        self.view_id = view_id
        self.payload = payload
        self.is_library_item = is_library_item

        box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            margin_top=2,
            margin_bottom=2,
        )
        icon = Gtk.Image.new_from_icon_name(icon_name)
        icon.set_pixel_size(16)
        box.append(icon)

        self._title_label = Gtk.Label(
            label=label,
            xalign=0.0,
            hexpand=True,
            ellipsize=Pango.EllipsizeMode.END,
        )
        box.append(self._title_label)

        self._count_label = Gtk.Label(label=count_text, xalign=1.0)
        self._count_label.add_css_class("caption")
        self._count_label.add_css_class("dim-label")
        self._count_label.add_css_class("numeric")
        self._count_label.set_visible(bool(count_text))
        box.append(self._count_label)

        if is_library_item:
            # Direct Drag & Drop support for Biblioteca items
            drag_source = Gtk.DragSource.new()
            drag_source.set_actions(Gdk.DragAction.MOVE)
            drag_source.connect(
                "prepare",
                lambda _src, _x, _y: Gdk.ContentProvider.new_for_value(f"rondino-lib:{view_id}"),
            )
            self.add_controller(drag_source)

            drop_target = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
            drop_target.connect("enter", self._on_drag_enter)
            drop_target.connect("leave", self._on_drag_leave)
            drop_target.connect("drop", self._on_drop, on_drop_reorder)
            self.add_controller(drop_target)

        self.set_child(box)

    def _on_drag_enter(self, _target: Gtk.DropTarget, _x: float, _y: float) -> Gdk.DragAction:
        self.add_css_class("drop-highlight")
        return Gdk.DragAction.MOVE

    def _on_drag_leave(self, _target: Gtk.DropTarget) -> None:
        self.remove_css_class("drop-highlight")

    def _on_drop(self, _target: Gtk.DropTarget, value: str, _x: float, _y: float, callback) -> bool:
        self.remove_css_class("drop-highlight")
        if isinstance(value, str) and value.startswith("rondino-lib:") and callback is not None:
            source_id = value.split(":", 1)[1]
            if source_id != self.view_id:
                callback(source_id, self.view_id)
                return True
        return False

    def set_title(self, text: str) -> None:
        self._title_label.set_label(text)

    def set_count(self, count: int) -> None:
        self._count_label.set_label(str(count) if count > 0 else "")
        self._count_label.set_visible(count > 0)


class RondinoSidebar(Adw.Bin):
    """Sidebar split into reorderable 'Biblioteca' and 'Playlists' sections."""

    __gsignals__ = {
        "navigation-selected": (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
        "play-playlist-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "edit-playlist-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "delete-playlist-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "library-order-changed": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    def __init__(
        self,
        library: LibraryManager,
        library_order: list[str] | None = None,
    ) -> None:
        super().__init__(vexpand=True)
        self._library = library
        self._library_order: list[str] = (
            list(library_order)
            if library_order and set(library_order) == set(DEFAULT_LIBRARY_ORDER)
            else list(DEFAULT_LIBRARY_ORDER)
        )
        self._rows_by_key: dict[tuple[str, str], _SidebarRow] = {}
        self._context_playlist_id: str = ""
        self._context_library_id: str = ""

        # Actions for right-click menus (playlists + library reordering)
        self._pl_actions = Gio.SimpleActionGroup()
        play_act = Gio.SimpleAction.new("play", None)
        play_act.connect("activate", lambda *_a: self._emit_pl_context("play-playlist-requested"))
        self._pl_actions.add_action(play_act)

        edit_act = Gio.SimpleAction.new("edit", None)
        edit_act.connect("activate", lambda *_a: self._emit_pl_context("edit-playlist-requested"))
        self._pl_actions.add_action(edit_act)

        del_act = Gio.SimpleAction.new("delete", None)
        del_act.connect("activate", lambda *_a: self._emit_pl_context("delete-playlist-requested"))
        self._pl_actions.add_action(del_act)

        self._lib_actions = Gio.SimpleActionGroup()
        up_act = Gio.SimpleAction.new("move-up", None)
        up_act.connect("activate", lambda *_a: self.move_library_item(self._context_library_id, -1))
        self._lib_actions.add_action(up_act)

        down_act = Gio.SimpleAction.new("move-down", None)
        down_act.connect("activate", lambda *_a: self.move_library_item(self._context_library_id, 1))
        self._lib_actions.add_action(down_act)

        reset_act = Gio.SimpleAction.new("reset-order", None)
        reset_act.connect("activate", lambda *_a: self.set_library_order(list(DEFAULT_LIBRARY_ORDER)))
        self._lib_actions.add_action(reset_act)

        scrolled = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
        )
        scrolled.add_css_class("rondino-sidebar-scroll")
        self.set_child(scrolled)

        self._listbox = Gtk.ListBox(
            selection_mode=Gtk.SelectionMode.SINGLE,
            activate_on_single_click=True,
        )
        self._listbox.add_css_class("navigation-sidebar")
        self._listbox.connect("row-selected", self._on_row_selected)
        scrolled.set_child(self._listbox)

        right_click = Gtk.GestureClick.new()
        right_click.set_button(Gdk.BUTTON_SECONDARY)
        right_click.connect("pressed", self._on_right_click)
        self._listbox.add_controller(right_click)

        # --- Top primary tab: Início (Apple Music macOS–style) ---
        self._add_nav_row("home", "Início", "go-home-symbolic")

        # --- Section: Biblioteca (reorderable via drag-and-drop) ---
        self._lib_header_row = self._add_section_header("Biblioteca")
        for view_id in self._library_order:
            self._insert_library_row(view_id)

        # --- Section: Playlists ---
        self._pl_header_row = self._add_section_header("Playlists")
        self._add_nav_row("all-playlists", "Todas as Playlists", "view-list-symbolic")

        for playlist in library.playlists:
            self._append_playlist_row(playlist)

        library.connect("playlist-added", self._on_playlist_added)
        library.connect("playlist-updated", self._on_playlist_updated)
        library.connect("playlist-removed", self._on_playlist_removed)

    def _add_section_header(self, title: str) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow(selectable=False, activatable=False)
        row.add_css_class("sidebar-section-row")

        label = Gtk.Label(label=title, xalign=0.0, hexpand=True, valign=Gtk.Align.CENTER)
        label.add_css_class("caption-heading")
        label.add_css_class("dim-label")
        label.add_css_class("sidebar-section-label")
        row.set_child(label)

        self._listbox.append(row)
        return row

    def _insert_library_row(self, view_id: str, position: int = -1) -> _SidebarRow:
        label, icon_name = LIBRARY_ITEMS_META[view_id]
        row = _SidebarRow(
            view_id=view_id,
            label=label,
            icon_name=icon_name,
            is_library_item=True,
            on_drop_reorder=self._on_drop_library_item,
        )
        self._rows_by_key[(view_id, "")] = row
        if position < 0:
            self._listbox.append(row)
        else:
            self._listbox.insert(row, position)
        return row

    def _add_nav_row(
        self,
        view_id: str,
        label: str,
        icon_name: str,
        payload: str = "",
        count_text: str = "",
    ) -> _SidebarRow:
        row = _SidebarRow(
            view_id=view_id,
            label=label,
            icon_name=icon_name,
            payload=payload,
            count_text=count_text,
        )
        self._rows_by_key[(view_id, payload)] = row
        self._listbox.append(row)
        return row

    def _append_playlist_row(self, playlist: Playlist) -> _SidebarRow:
        if playlist.is_favorites:
            icon_name = "starred-symbolic"
        elif playlist.is_smart:
            icon_name = "emblem-system-symbolic"
        else:
            icon_name = "folder-music-symbolic"
        count_text = str(len(playlist.tracks)) if playlist.tracks else ""
        return self._add_nav_row(
            view_id="playlist",
            label=playlist.name,
            icon_name=icon_name,
            payload=playlist.playlist_id,
            count_text=count_text,
        )

    def select_item(self, view_id: str, payload: str = "") -> None:
        row = self._rows_by_key.get((view_id, payload))
        if row is not None:
            self._listbox.select_row(row)

    # ------------------------------------------------------------------
    # Biblioteca reordering
    # ------------------------------------------------------------------

    @property
    def library_order(self) -> list[str]:
        return list(self._library_order)

    def move_library_item(self, view_id: str, delta: int) -> None:
        if view_id not in self._library_order:
            return
        idx = self._library_order.index(view_id)
        new_idx = idx + delta
        if not (0 <= new_idx < len(self._library_order)):
            return
        new_order = list(self._library_order)
        new_order[idx], new_order[new_idx] = new_order[new_idx], new_order[idx]
        self.set_library_order(new_order)

    def _on_drop_library_item(self, source_id: str, target_id: str) -> None:
        if source_id not in self._library_order or target_id not in self._library_order:
            return
        new_order = list(self._library_order)
        new_order.remove(source_id)
        target_idx = new_order.index(target_id)
        new_order.insert(target_idx, source_id)
        self.set_library_order(new_order)

    def set_library_order(self, new_order: list[str]) -> None:
        if set(new_order) != set(DEFAULT_LIBRARY_ORDER) or new_order == self._library_order:
            return
        selected = self._listbox.get_selected_row()
        selected_key = (
            (selected.view_id, selected.payload) if isinstance(selected, _SidebarRow) else None
        )

        # Remove current library rows and re-insert right after the 'Biblioteca' header
        for view_id in self._library_order:
            row = self._rows_by_key.pop((view_id, ""), None)
            if row is not None:
                self._listbox.remove(row)

        self._library_order = list(new_order)
        base_pos = self._lib_header_row.get_index() + 1
        for offset, view_id in enumerate(self._library_order):
            self._insert_library_row(view_id, position=base_pos + offset)

        if selected_key is not None and selected_key in self._rows_by_key:
            self._listbox.select_row(self._rows_by_key[selected_key])

        self.emit("library-order-changed", list(self._library_order))

    # ------------------------------------------------------------------
    # LibraryManager signal handlers
    # ------------------------------------------------------------------

    def _on_playlist_added(self, _lib: LibraryManager, playlist: Playlist) -> None:
        row = self._append_playlist_row(playlist)
        self._listbox.select_row(row)

    def _on_playlist_updated(self, _lib: LibraryManager, playlist: Playlist) -> None:
        row = self._rows_by_key.get(("playlist", playlist.playlist_id))
        if row is not None:
            row.set_title(playlist.name)
            row.set_count(len(playlist.tracks))

    def _on_playlist_removed(self, _lib: LibraryManager, playlist_id: str) -> None:
        row = self._rows_by_key.pop(("playlist", playlist_id), None)
        if row is not None:
            was_selected = self._listbox.get_selected_row() is row
            self._listbox.remove(row)
            if was_selected:
                self.select_item("all-playlists")

    # ------------------------------------------------------------------
    # Right-click context menus (Playlists & Biblioteca)
    # ------------------------------------------------------------------

    def _on_right_click(
        self, _gesture: Gtk.GestureClick, _n_press: int, x: float, y: float
    ) -> None:
        row = self._listbox.get_row_at_y(int(y))
        if not isinstance(row, _SidebarRow):
            return

        if row.is_library_item:
            self._context_library_id = row.view_id
            idx = self._library_order.index(row.view_id)
            menu = Gio.Menu()
            move_sec = Gio.Menu()
            if idx > 0:
                move_sec.append("Mover para Cima", "sidebar-lib.move-up")
            if idx < len(self._library_order) - 1:
                move_sec.append("Mover para Baixo", "sidebar-lib.move-down")
            if move_sec.get_n_items() > 0:
                menu.append_section(None, move_sec)
            reset_sec = Gio.Menu()
            reset_sec.append("Restaurar Ordem Padrão", "sidebar-lib.reset-order")
            menu.append_section(None, reset_sec)
            self._popup_at(menu, x, y)
            return

        if row.view_id == "playlist":
            playlist = self._library.get_playlist(row.payload)
            if playlist is None:
                return
            self._context_playlist_id = playlist.playlist_id

            menu = Gio.Menu()
            main_section = Gio.Menu()
            if playlist.tracks:
                main_section.append("Reproduzir", "sidebar-pl.play")
            if not playlist.is_favorites:
                edit_label = "Editar Regras…" if playlist.is_smart else "Editar Playlist…"
                main_section.append(edit_label, "sidebar-pl.edit")
            if main_section.get_n_items() > 0:
                menu.append_section(None, main_section)

            if not playlist.is_favorites:
                danger_section = Gio.Menu()
                danger_section.append("Excluir Playlist", "sidebar-pl.delete")
                menu.append_section(None, danger_section)

            if menu.get_n_items() > 0:
                self._popup_at(menu, x, y)

    def _popup_at(self, menu: Gio.Menu, x: float, y: float) -> None:
        popup_context_menu(
            anchor_widget=self._listbox,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={
                "sidebar-pl": self._pl_actions,
                "sidebar-lib": self._lib_actions,
            },
        )

    def _emit_pl_context(self, signal_name: str) -> None:
        if self._context_playlist_id:
            self.emit(signal_name, self._context_playlist_id)

    def _on_row_selected(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if isinstance(row, _SidebarRow):
            self.emit("navigation-selected", row.view_id, row.payload)
