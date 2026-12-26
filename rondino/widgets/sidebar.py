"""Navigation sidebar with reorderable 'Biblioteca', Playlist Folders, and context menus."""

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

from rondino.library import LibraryManager
from rondino.models import Playlist, PlaylistFolder
from rondino.preferences import DEFAULT_LIBRARY_ORDER
from rondino.widgets.context_menu import popup_context_menu

LIBRARY_ITEMS_META: dict[str, tuple[str, str]] = {
    "recent": ("Adicionadas Recentemente", "document-open-recent-symbolic"),
    "artists": ("Artistas", "avatar-default-symbolic"),
    "albums": ("Álbuns", "media-optical-symbolic"),
    "songs": ("Músicas", "audio-x-generic-symbolic"),
    "genres": ("Gêneros", "rondino-genre-symbolic"),
    "composers": ("Compositores", "document-edit-symbolic"),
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
        is_folder_child: bool = False,
        draggable_playlist_id: str = "",
        drop_folder_target: str | None = None,
        on_drop_reorder=None,
        on_drop_playlist_to_folder=None,
    ) -> None:
        super().__init__()
        self.view_id = view_id
        self.payload = payload
        self.is_library_item = is_library_item
        self.is_folder_child = is_folder_child

        if is_folder_child:
            self.add_css_class("sidebar-folder-child")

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
            drop_target.connect("drop", self._on_drop_lib, on_drop_reorder)
            self.add_controller(drop_target)

        if draggable_playlist_id:
            pl_drag = Gtk.DragSource.new()
            pl_drag.set_actions(Gdk.DragAction.MOVE)
            pl_drag.connect(
                "prepare",
                lambda _src, _x, _y, pid=draggable_playlist_id: Gdk.ContentProvider.new_for_value(
                    f"rondino-pl-folder:{pid}"
                ),
            )
            self.add_controller(pl_drag)

        if drop_folder_target is not None and on_drop_playlist_to_folder is not None:
            f_drop = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
            f_drop.connect("enter", self._on_drag_enter)
            f_drop.connect("leave", self._on_drag_leave)
            f_drop.connect(
                "drop",
                self._on_drop_pl_to_folder,
                drop_folder_target,
                on_drop_playlist_to_folder,
            )
            self.add_controller(f_drop)

        self.set_child(box)

    def _on_drag_enter(self, _target: Gtk.DropTarget, _x: float, _y: float) -> Gdk.DragAction:
        self.add_css_class("drop-highlight")
        return Gdk.DragAction.MOVE

    def _on_drag_leave(self, _target: Gtk.DropTarget) -> None:
        self.remove_css_class("drop-highlight")

    def _on_drop_lib(self, _target: Gtk.DropTarget, value: str, _x: float, _y: float, callback) -> bool:
        self.remove_css_class("drop-highlight")
        if isinstance(value, str) and value.startswith("rondino-lib:") and callback is not None:
            source_id = value.split(":", 1)[1]
            if source_id != self.view_id:
                callback(source_id, self.view_id)
                return True
        return False

    def _on_drop_pl_to_folder(
        self,
        _target: Gtk.DropTarget,
        value: str,
        _x: float,
        _y: float,
        target_folder_id: str,
        callback,
    ) -> bool:
        self.remove_css_class("drop-highlight")
        if isinstance(value, str) and value.startswith("rondino-pl-folder:"):
            pid = value.split(":", 1)[1]
            callback(pid, target_folder_id)
            return True
        return False

    def set_title(self, text: str) -> None:
        self._title_label.set_label(text)

    def set_count(self, count: int) -> None:
        self._count_label.set_label(str(count) if count > 0 else "")
        self._count_label.set_visible(count > 0)


class _FolderRow(Gtk.ListBoxRow):
    """Expandable/collapsible Playlist Folder row supporting drag-and-drop."""

    def __init__(
        self,
        folder: PlaylistFolder,
        playlist_count: int,
        on_toggle,
        on_drop_playlist,
    ) -> None:
        super().__init__(selectable=False, activatable=True)
        self.folder = folder
        self.folder_id = folder.folder_id

        box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            margin_top=2,
            margin_bottom=2,
        )

        self._chevron = Gtk.Image.new_from_icon_name(
            "pan-down-symbolic" if folder.expanded else "pan-end-symbolic"
        )
        self._chevron.set_pixel_size(12)
        self._chevron.add_css_class("dim-label")
        box.append(self._chevron)

        icon = Gtk.Image.new_from_icon_name("folder-symbolic")
        icon.set_pixel_size(16)
        box.append(icon)

        self._title_lbl = Gtk.Label(
            label=folder.name,
            xalign=0.0,
            hexpand=True,
            ellipsize=Pango.EllipsizeMode.END,
        )
        box.append(self._title_lbl)

        self._count_lbl = Gtk.Label(
            label=str(playlist_count) if playlist_count > 0 else "",
            xalign=1.0,
        )
        self._count_lbl.add_css_class("caption")
        self._count_lbl.add_css_class("dim-label")
        self._count_lbl.add_css_class("numeric")
        self._count_lbl.set_visible(playlist_count > 0)
        box.append(self._count_lbl)

        click = Gtk.GestureClick.new()
        click.set_button(Gdk.BUTTON_PRIMARY)
        click.connect("released", lambda _g, _n, _x, _y: on_toggle(self.folder))
        self.add_controller(click)

        drop_tgt = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
        drop_tgt.connect("enter", lambda _t, _x, _y: (self.add_css_class("drop-highlight"), Gdk.DragAction.MOVE)[1])
        drop_tgt.connect("leave", lambda _t: self.remove_css_class("drop-highlight"))
        drop_tgt.connect("drop", self._on_drop, on_drop_playlist)
        self.add_controller(drop_tgt)

        self.set_child(box)

    def _on_drop(
        self, _target: Gtk.DropTarget, value: str, _x: float, _y: float, callback
    ) -> bool:
        self.remove_css_class("drop-highlight")
        if isinstance(value, str) and value.startswith("rondino-pl-folder:"):
            pid = value.split(":", 1)[1]
            callback(pid, self.folder_id)
            return True
        return False


class RondinoSidebar(Adw.Bin):
    """Sidebar split into reorderable 'Biblioteca' and 'Playlists' (with Folders)."""

    __gsignals__ = {
        "navigation-selected": (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
        "play-playlist-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "edit-playlist-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "delete-playlist-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "library-order-changed": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "hidden-library-items-changed": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "create-folder-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "rename-folder-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "delete-folder-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(
        self,
        library: LibraryManager,
        library_order: list[str] | None = None,
        hidden_library_items: list[str] | None = None,
    ) -> None:
        super().__init__(vexpand=True)
        self._library = library
        self._library_order: list[str] = (
            list(library_order)
            if library_order and set(library_order) == set(DEFAULT_LIBRARY_ORDER)
            else list(DEFAULT_LIBRARY_ORDER)
        )
        self._hidden_library_items: set[str] = {
            item for item in (hidden_library_items or []) if item in DEFAULT_LIBRARY_ORDER
        }
        self._rows_by_key: dict[tuple[str, str], _SidebarRow] = {}
        self._playlist_section_rows: list[Gtk.ListBoxRow] = []
        self._context_playlist_id: str = ""
        self._context_library_id: str = ""
        self._context_folder_id: str = ""
        self._rebuilding_playlists: bool = False

        # Actions for right-click menus (playlists, folders, library reordering)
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

        move_folder_act = Gio.SimpleAction.new("move-to-folder", GLib.VariantType.new("s"))
        move_folder_act.connect("activate", self._on_ctx_move_playlist_to_folder)
        self._pl_actions.add_action(move_folder_act)

        new_folder_for_pl = Gio.SimpleAction.new("new-folder-for-playlist", None)
        new_folder_for_pl.connect(
            "activate",
            lambda *_a: self.emit("create-folder-requested", self._context_playlist_id),
        )
        self._pl_actions.add_action(new_folder_for_pl)

        self._folder_actions = Gio.SimpleActionGroup()
        ren_f_act = Gio.SimpleAction.new("rename", None)
        ren_f_act.connect(
            "activate",
            lambda *_a: self._context_folder_id
            and self.emit("rename-folder-requested", self._context_folder_id),
        )
        self._folder_actions.add_action(ren_f_act)

        del_f_act = Gio.SimpleAction.new("delete", None)
        del_f_act.connect(
            "activate",
            lambda *_a: self._context_folder_id
            and self.emit("delete-folder-requested", self._context_folder_id),
        )
        self._folder_actions.add_action(del_f_act)

        new_f_act = Gio.SimpleAction.new("create", None)
        new_f_act.connect("activate", lambda *_a: self.emit("create-folder-requested", ""))
        self._folder_actions.add_action(new_f_act)

        self._lib_actions = Gio.SimpleActionGroup()
        up_act = Gio.SimpleAction.new("move-up", None)
        up_act.connect("activate", lambda *_a: self.move_library_item(self._context_library_id, -1))
        self._lib_actions.add_action(up_act)

        down_act = Gio.SimpleAction.new("move-down", None)
        down_act.connect("activate", lambda *_a: self.move_library_item(self._context_library_id, 1))
        self._lib_actions.add_action(down_act)

        hide_act = Gio.SimpleAction.new("hide", None)
        hide_act.connect("activate", lambda *_a: self.hide_library_item(self._context_library_id))
        self._lib_actions.add_action(hide_act)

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

        # --- Top primary tabs: Início & Retrospectiva ---
        self._add_nav_row("home", "Início", "go-home-symbolic")
        self._add_nav_row("retrospectiva", "Retrospectiva", "rondino-retrospectiva-symbolic")

        # --- Section: Biblioteca (reorderable via drag-and-drop, hideable) ---
        self._lib_header_row = self._add_section_header("Biblioteca")
        for view_id in self._library_order:
            self._insert_library_row(view_id)
        self._sync_library_visibility()

        # --- Section: Playlists (with Folders) ---
        self._pl_header_row = self._add_section_header("Playlists")
        self._add_nav_row(
            "all-playlists",
            "Todas as Playlists",
            "view-list-symbolic",
            drop_folder_target="",
        )

        self._rebuild_playlist_rows()

        library.connect("playlist-added", self._on_playlist_added)
        library.connect("playlist-updated", self._on_playlist_updated)
        library.connect("playlist-removed", self._on_playlist_removed)
        library.connect("folders-changed", lambda *_a: self._rebuild_playlist_rows())

    def _add_section_header(self, title: str, with_add_folder: bool = False) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow(selectable=False, activatable=False)
        row.add_css_class("sidebar-section-row")

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        label = Gtk.Label(label=title, xalign=0.0, hexpand=True, valign=Gtk.Align.CENTER)
        label.add_css_class("caption-heading")
        label.add_css_class("dim-label")
        label.add_css_class("sidebar-section-label")
        box.append(label)

        if with_add_folder:
            add_btn = Gtk.Button(
                icon_name="folder-new-symbolic",
                tooltip_text="Nova Pasta de Playlists",
                valign=Gtk.Align.CENTER,
            )
            add_btn.add_css_class("flat")
            add_btn.add_css_class("circular")
            add_btn.add_css_class("sidebar-section-action")
            add_btn.connect("clicked", lambda _b: self.emit("create-folder-requested", ""))
            box.append(add_btn)

        row.set_child(box)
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
        is_folder_child: bool = False,
        draggable_playlist_id: str = "",
        drop_folder_target: str | None = None,
    ) -> _SidebarRow:
        row = _SidebarRow(
            view_id=view_id,
            label=label,
            icon_name=icon_name,
            payload=payload,
            count_text=count_text,
            is_folder_child=is_folder_child,
            draggable_playlist_id=draggable_playlist_id,
            drop_folder_target=drop_folder_target,
            on_drop_playlist_to_folder=self._on_drop_playlist_to_folder,
        )
        self._rows_by_key[(view_id, payload)] = row
        self._listbox.append(row)
        return row

    def _create_playlist_row(self, playlist: Playlist, *, is_folder_child: bool = False) -> _SidebarRow:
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
            is_folder_child=is_folder_child,
            draggable_playlist_id="" if playlist.is_favorites else playlist.playlist_id,
            drop_folder_target=None if is_folder_child else "",
        )

    def _rebuild_playlist_rows(self, select_playlist_id: str = "") -> None:
        """Render Favorites, expandable Playlist Folders with nested children, and root playlists."""
        selected = self._listbox.get_selected_row()
        selected_key = (
            (selected.view_id, selected.payload) if isinstance(selected, _SidebarRow) else None
        )
        if select_playlist_id:
            selected_key = ("playlist", select_playlist_id)

        self._rebuilding_playlists = True
        try:
            for row in self._playlist_section_rows:
                if isinstance(row, _SidebarRow):
                    self._rows_by_key.pop((row.view_id, row.payload), None)
                self._listbox.remove(row)
            self._playlist_section_rows.clear()

            # 1. Favoritas always pinned first
            fav = self._library.favorites_playlist
            if fav is not None:
                self._playlist_section_rows.append(self._create_playlist_row(fav))

            # 2. Playlist Folders and their member playlists
            by_folder: dict[str, list[Playlist]] = {}
            root_playlists: list[Playlist] = []
            for pl in self._library.playlists:
                if pl.is_favorites:
                    continue
                if pl.folder_id and self._library.get_folder(pl.folder_id) is not None:
                    by_folder.setdefault(pl.folder_id, []).append(pl)
                else:
                    root_playlists.append(pl)

            for folder in self._library.folders:
                members = by_folder.get(folder.folder_id, [])
                frow = _FolderRow(
                    folder=folder,
                    playlist_count=len(members),
                    on_toggle=self._on_toggle_folder,
                    on_drop_playlist=self._on_drop_playlist_to_folder,
                )
                self._listbox.append(frow)
                self._playlist_section_rows.append(frow)

                if folder.expanded:
                    for pl in members:
                        prow = self._create_playlist_row(pl, is_folder_child=True)
                        self._playlist_section_rows.append(prow)

            # 3. Root (ungrouped) playlists
            for pl in root_playlists:
                prow = self._create_playlist_row(pl, is_folder_child=False)
                self._playlist_section_rows.append(prow)

            if selected_key is not None and selected_key in self._rows_by_key:
                self._listbox.select_row(self._rows_by_key[selected_key])
        finally:
            self._rebuilding_playlists = False

    def _on_toggle_folder(self, folder: PlaylistFolder) -> None:
        self._library.set_folder_expanded(folder, not folder.expanded)
        self._rebuild_playlist_rows()

    def _on_drop_playlist_to_folder(self, playlist_id: str, target_folder_id: str) -> None:
        pl = self._library.get_playlist(playlist_id)
        if pl is not None and not pl.is_favorites:
            if target_folder_id:
                folder = self._library.get_folder(target_folder_id)
                if folder is not None and not folder.expanded:
                    self._library.set_folder_expanded(folder, True)
            self._library.move_playlist_to_folder(pl, target_folder_id)

    def select_item(self, view_id: str, payload: str = "") -> None:
        if view_id == "playlist" and payload:
            pl = self._library.get_playlist(payload)
            if pl is not None and pl.folder_id:
                folder = self._library.get_folder(pl.folder_id)
                if folder is not None and not folder.expanded:
                    self._library.set_folder_expanded(folder, True)
                    self._rebuild_playlist_rows()
        row = self._rows_by_key.get((view_id, payload))
        if row is not None and row.get_visible():
            self._listbox.select_row(row)
        elif view_id in DEFAULT_LIBRARY_ORDER:
            # Allow programmatic navigation to hidden library views (e.g. 'Go to Artist/Album')
            self._listbox.unselect_all()
            self.emit("navigation-selected", view_id, payload)

    # ------------------------------------------------------------------
    # Biblioteca reordering & visibility
    # ------------------------------------------------------------------

    @property
    def library_order(self) -> list[str]:
        return list(self._library_order)

    @property
    def hidden_library_items(self) -> list[str]:
        return [vid for vid in self._library_order if vid in self._hidden_library_items]

    def _visible_library_order(self) -> list[str]:
        return [vid for vid in self._library_order if vid not in self._hidden_library_items]

    def _sync_library_visibility(self) -> None:
        any_visible = False
        selected = self._listbox.get_selected_row()
        selected_hidden = False
        for vid in self._library_order:
            row = self._rows_by_key.get((vid, ""))
            if row is None:
                continue
            visible = vid not in self._hidden_library_items
            row.set_visible(visible)
            row.set_selectable(visible)
            if visible:
                any_visible = True
            elif row is selected:
                selected_hidden = True
        self._lib_header_row.set_visible(any_visible)
        if selected_hidden:
            self.select_item("home")

    def hide_library_item(self, view_id: str) -> None:
        if view_id not in DEFAULT_LIBRARY_ORDER or view_id in self._hidden_library_items:
            return
        self._hidden_library_items.add(view_id)
        self._sync_library_visibility()
        self.emit("hidden-library-items-changed", self.hidden_library_items)

    def set_hidden_library_items(self, hidden: list[str], *, emit_signal: bool = True) -> None:
        new_set = {vid for vid in hidden if vid in DEFAULT_LIBRARY_ORDER}
        if new_set == self._hidden_library_items:
            return
        self._hidden_library_items = new_set
        self._sync_library_visibility()
        if emit_signal:
            self.emit("hidden-library-items-changed", self.hidden_library_items)

    def move_library_item(self, view_id: str, delta: int) -> None:
        visible = self._visible_library_order()
        if view_id not in visible:
            return
        v_idx = visible.index(view_id)
        target_v_idx = v_idx + delta
        if not (0 <= target_v_idx < len(visible)):
            return
        neighbor_id = visible[target_v_idx]
        idx = self._library_order.index(view_id)
        n_idx = self._library_order.index(neighbor_id)
        new_order = list(self._library_order)
        new_order[idx], new_order[n_idx] = new_order[n_idx], new_order[idx]
        self.set_library_order(new_order)

    def _on_drop_library_item(self, source_id: str, target_id: str) -> None:
        if source_id not in self._library_order or target_id not in self._library_order:
            return
        new_order = list(self._library_order)
        new_order.remove(source_id)
        target_idx = new_order.index(target_id)
        new_order.insert(target_idx, source_id)
        self.set_library_order(new_order)

    def set_library_order(self, new_order: list[str], *, emit_signal: bool = True) -> None:
        if set(new_order) != set(DEFAULT_LIBRARY_ORDER) or new_order == self._library_order:
            return
        selected = self._listbox.get_selected_row()
        selected_key = (
            (selected.view_id, selected.payload) if isinstance(selected, _SidebarRow) else None
        )

        for view_id in self._library_order:
            row = self._rows_by_key.pop((view_id, ""), None)
            if row is not None:
                self._listbox.remove(row)

        self._library_order = list(new_order)
        base_pos = self._lib_header_row.get_index() + 1
        for offset, view_id in enumerate(self._library_order):
            self._insert_library_row(view_id, position=base_pos + offset)
        self._sync_library_visibility()

        if selected_key is not None and selected_key in self._rows_by_key:
            sel_row = self._rows_by_key[selected_key]
            if sel_row.get_visible():
                self._listbox.select_row(sel_row)

        if emit_signal:
            self.emit("library-order-changed", list(self._library_order))

    # ------------------------------------------------------------------
    # LibraryManager signal handlers
    # ------------------------------------------------------------------

    def _on_playlist_added(self, _lib: LibraryManager, playlist: Playlist) -> None:
        self._rebuild_playlist_rows(select_playlist_id=playlist.playlist_id)
        row = self._rows_by_key.get(("playlist", playlist.playlist_id))
        if row is not None:
            self.emit("navigation-selected", "playlist", playlist.playlist_id)

    def _on_playlist_updated(self, _lib: LibraryManager, playlist: Playlist) -> None:
        row = self._rows_by_key.get(("playlist", playlist.playlist_id))
        if row is not None:
            row.set_title(playlist.name)
            row.set_count(len(playlist.tracks))

    def _on_playlist_removed(self, _lib: LibraryManager, playlist_id: str) -> None:
        selected = self._listbox.get_selected_row()
        was_selected = (
            isinstance(selected, _SidebarRow)
            and selected.view_id == "playlist"
            and selected.payload == playlist_id
        )
        self._rebuild_playlist_rows()
        if was_selected:
            self.select_item("all-playlists")

    # ------------------------------------------------------------------
    # Right-click context menus (Playlists, Folders & Biblioteca)
    # ------------------------------------------------------------------

    def _on_ctx_move_playlist_to_folder(
        self, _act: Gio.SimpleAction, param: GLib.Variant
    ) -> None:
        if not self._context_playlist_id:
            return
        self._on_drop_playlist_to_folder(self._context_playlist_id, param.get_string())

    def _on_right_click(
        self, _gesture: Gtk.GestureClick, _n_press: int, x: float, y: float
    ) -> None:
        row = self._listbox.get_row_at_y(int(y))
        if isinstance(row, _FolderRow):
            self._context_folder_id = row.folder_id
            menu = Gio.Menu()
            sec = Gio.Menu()
            sec.append("Renomear Pasta…", "sidebar-folder.rename")
            menu.append_section(None, sec)
            danger = Gio.Menu()
            danger.append("Excluir Pasta", "sidebar-folder.delete")
            menu.append_section(None, danger)
            self._popup_at(menu, x, y)
            return

        if row is self._pl_header_row:
            menu = Gio.Menu()
            menu.append("Nova Pasta de Playlists…", "sidebar-folder.create")
            self._popup_at(menu, x, y)
            return

        if not isinstance(row, _SidebarRow):
            return

        if row.is_library_item:
            self._context_library_id = row.view_id
            visible = self._visible_library_order()
            v_idx = visible.index(row.view_id) if row.view_id in visible else -1
            menu = Gio.Menu()
            move_sec = Gio.Menu()
            if v_idx > 0:
                move_sec.append("Mover para Cima", "sidebar-lib.move-up")
            if 0 <= v_idx < len(visible) - 1:
                move_sec.append("Mover para Baixo", "sidebar-lib.move-down")
            if move_sec.get_n_items() > 0:
                menu.append_section(None, move_sec)
            vis_sec = Gio.Menu()
            vis_sec.append("Ocultar da Barra Lateral", "sidebar-lib.hide")
            menu.append_section(None, vis_sec)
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
                folder_sub = Gio.Menu()
                new_f_sec = Gio.Menu()
                new_f_sec.append("Nova Pasta…", "sidebar-pl.new-folder-for-playlist")
                folder_sub.append_section(None, new_f_sec)

                targets_sec = Gio.Menu()
                if playlist.folder_id:
                    root_item = Gio.MenuItem.new("Sem pasta (Raiz)", "sidebar-pl.move-to-folder")
                    root_item.set_action_and_target_value(
                        "sidebar-pl.move-to-folder", GLib.Variant.new_string("")
                    )
                    targets_sec.append_item(root_item)
                for folder in self._library.folders:
                    if folder.folder_id == playlist.folder_id:
                        continue
                    f_item = Gio.MenuItem.new(folder.name, "sidebar-pl.move-to-folder")
                    f_item.set_action_and_target_value(
                        "sidebar-pl.move-to-folder", GLib.Variant.new_string(folder.folder_id)
                    )
                    targets_sec.append_item(f_item)
                if targets_sec.get_n_items() > 0:
                    folder_sub.append_section(None, targets_sec)

                org_sec = Gio.Menu()
                org_sec.append_submenu("Mover para Pasta", folder_sub)
                menu.append_section(None, org_sec)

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
                "sidebar-folder": self._folder_actions,
                "sidebar-lib": self._lib_actions,
            },
        )

    def _emit_pl_context(self, signal_name: str) -> None:
        if self._context_playlist_id:
            self.emit(signal_name, self._context_playlist_id)

    def _on_row_selected(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if self._rebuilding_playlists:
            return
        if isinstance(row, _SidebarRow):
            self.emit("navigation-selected", row.view_id, row.payload)
