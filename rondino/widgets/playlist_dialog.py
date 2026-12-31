"""Native Libadwaita dialog for creating and editing playlists with live Apple Music cover styles."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gio, GLib, Gtk

from rondino.artwork import load_square_image_texture
from rondino.cover_generator import (
    COVER_STYLE_IDS,
    COVER_STYLE_PRESETS,
    get_playlist_cover_manager,
    resolve_style_id,
)
from rondino.i18n import _
from rondino.models import Playlist


class PlaylistEditorDialog(Adw.Dialog):
    """GNOME HIG compliant dialog to edit a playlist's name, description, and dynamic cover style."""

    def __init__(
        self,
        parent: Gtk.Window,
        playlist: Playlist | None,
        on_save,
        on_delete=None,
        initial_tracks: list | None = None,
    ) -> None:
        is_edit = playlist is not None
        super().__init__(
            title=_("Edit Playlist") if is_edit else _("New Playlist"),
            content_width=450,
            content_height=560,
        )
        self._parent = parent
        self._playlist = playlist
        self._initial_tracks: list = list(initial_tracks) if initial_tracks else []
        self._on_save = on_save
        self._on_delete = on_delete
        self._cover_manager = get_playlist_cover_manager()
        self._preview_debounce_id: int = 0

        self._selected_style_id: str = (
            resolve_style_id(playlist) if playlist is not None else COVER_STYLE_IDS[0]
        )
        self._selected_cover_path: str = (
            playlist.cover_path if playlist is not None else ""
        )
        self._style_buttons: dict[str, tuple[Gtk.Button, Gtk.Image]] = {}

        toolbar_view = Adw.ToolbarView()

        # GNOME HIG Action Dialog HeaderBar: Cancel (start) + Title + Save/Create (end)
        header = Adw.HeaderBar(
            show_start_title_buttons=False,
            show_end_title_buttons=False,
        )
        cancel_btn = Gtk.Button(label=_("Cancel"))
        cancel_btn.connect("clicked", lambda _b: self.close())
        header.pack_start(cancel_btn)

        self._save_btn = Gtk.Button(label=_("Save") if is_edit else _("Create"))
        self._save_btn.add_css_class("suggested-action")
        self._save_btn.connect("clicked", self._on_save_clicked)
        header.pack_end(self._save_btn)

        toolbar_view.add_top_bar(header)

        # Scrollable content with native Adw.Clamp + Adw.PreferencesGroup
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
        )
        clamp = Adw.Clamp(
            maximum_size=410,
            margin_top=18,
            margin_bottom=20,
            margin_start=18,
            margin_end=18,
        )

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)

        # --- Cover preview, style presets & custom image picker ---
        cover_section = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            halign=Gtk.Align.CENTER,
        )
        preview_frame = Gtk.Box(
            overflow=Gtk.Overflow.HIDDEN,
            halign=Gtk.Align.CENTER,
        )
        preview_frame.add_css_class("detail-cover-frame")
        preview_frame.set_size_request(132, 132)

        self._preview_img = Gtk.Image(pixel_size=132)
        preview_frame.append(self._preview_img)
        cover_section.append(preview_frame)

        cover_actions = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            halign=Gtk.Align.CENTER,
        )
        pick_btn = Gtk.Button()
        pick_btn.add_css_class("pill")
        pick_btn.set_child(
            Adw.ButtonContent(icon_name="insert-image-symbolic", label=_("Choose Image…"))
        )
        pick_btn.connect("clicked", self._on_choose_image_clicked)
        cover_actions.append(pick_btn)

        self._reset_cover_btn = Gtk.Button(label=_("Remove Photo"))
        self._reset_cover_btn.add_css_class("pill")
        self._reset_cover_btn.connect("clicked", self._on_reset_custom_image)
        cover_actions.append(self._reset_cover_btn)
        cover_section.append(cover_actions)

        # 4 Apple Music-style dynamic cover presets
        styles_label = Gtk.Label(label=_("Automatic cover style:"), halign=Gtk.Align.CENTER)
        styles_label.add_css_class("caption")
        styles_label.add_css_class("dim-label")
        cover_section.append(styles_label)

        styles_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            halign=Gtk.Align.CENTER,
        )
        for style_id, style_name in COVER_STYLE_PRESETS:
            btn = Gtk.Button(tooltip_text=style_name)
            btn.add_css_class("flat")
            btn.add_css_class("cover-swatch-btn")
            swatch_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN)
            swatch_frame.add_css_class("cover-swatch-frame")
            swatch_frame.set_size_request(54, 54)
            img = Gtk.Image(pixel_size=54)
            swatch_frame.append(img)
            btn.set_child(swatch_frame)
            btn.connect("clicked", self._on_style_clicked, style_id)
            self._style_buttons[style_id] = (btn, img)
            styles_box.append(btn)

        cover_section.append(styles_box)
        body.append(cover_section)

        # --- Native Libadwaita PreferencesGroup (boxed-list) for Name & Description ---
        fields_group = Adw.PreferencesGroup()

        self._name_row = Adw.EntryRow(title=_("Name"))
        if playlist is not None:
            self._name_row.set_text(playlist.name)
        self._name_row.connect("changed", self._on_name_changed)
        self._name_row.connect("entry-activated", self._on_save_clicked)
        fields_group.add(self._name_row)

        self._desc_row = Adw.EntryRow(title=_("Description"))
        if playlist is not None:
            self._desc_row.set_text(playlist.description)
        self._desc_row.connect("entry-activated", self._on_save_clicked)
        fields_group.add(self._desc_row)

        body.append(fields_group)

        # Optional delete button for user playlists
        if playlist is not None and not playlist.is_favorites and on_delete is not None:
            delete_btn = Gtk.Button(label=_("Delete Playlist"), halign=Gtk.Align.CENTER)
            delete_btn.add_css_class("pill")
            delete_btn.add_css_class("destructive-action")
            delete_btn.connect("clicked", self._on_delete_clicked)
            body.append(delete_btn)

        clamp.set_child(body)
        scroll.set_child(clamp)
        toolbar_view.set_content(scroll)
        self.set_child(toolbar_view)

        self.connect("closed", lambda *_a: self._cancel_preview_debounce())
        self._refresh_style_swatches()
        self._refresh_cover_preview()
        self._update_save_sensitivity()

    def _current_title(self) -> str:
        text = self._name_row.get_text().strip()
        if text:
            return text
        if self._playlist is not None:
            return self._playlist.name
        return _("New Playlist")

    def _current_tracks(self) -> list:
        if self._playlist is not None:
            return list(self._playlist.tracks)
        return list(self._initial_tracks)

    def _refresh_style_swatches(self) -> None:
        title = self._current_title()
        tracks = self._current_tracks()
        for style_id, (_btn, img) in self._style_buttons.items():
            tex = self._cover_manager.render_style_preview_sync(
                title=title,
                style_id=style_id,
                tracks=tracks,
                size=108,
            )
            img.set_from_paintable(tex)

    def _refresh_cover_preview(self) -> None:
        if self._selected_cover_path:
            tex = load_square_image_texture(self._selected_cover_path, size=264)
        else:
            tex = None

        if tex is None:
            tex = self._cover_manager.render_style_preview_sync(
                title=self._current_title(),
                style_id=self._selected_style_id,
                tracks=self._current_tracks(),
                size=264,
            )

        self._preview_img.set_from_paintable(tex)
        self._reset_cover_btn.set_visible(bool(self._selected_cover_path))

        for style_id, (btn, _img) in self._style_buttons.items():
            if not self._selected_cover_path and style_id == self._selected_style_id:
                btn.add_css_class("selected-swatch")
            else:
                btn.remove_css_class("selected-swatch")

    def _update_save_sensitivity(self) -> None:
        has_name = bool(self._name_row.get_text().strip())
        self._save_btn.set_sensitive(has_name)

    def _on_name_changed(self, _row: Adw.EntryRow) -> None:
        self._update_save_sensitivity()
        if self._preview_debounce_id != 0:
            GLib.source_remove(self._preview_debounce_id)
        self._preview_debounce_id = GLib.timeout_add(160, self._on_debounced_preview_refresh)

    def _on_debounced_preview_refresh(self) -> bool:
        self._preview_debounce_id = 0
        self._refresh_style_swatches()
        if not self._selected_cover_path:
            self._refresh_cover_preview()
        return False

    def _on_style_clicked(self, _btn: Gtk.Button, style_id: str) -> None:
        self._selected_style_id = style_id
        self._selected_cover_path = ""
        self._refresh_cover_preview()

    def _on_reset_custom_image(self, _btn: Gtk.Button) -> None:
        self._selected_cover_path = ""
        self._refresh_cover_preview()

    def _on_choose_image_clicked(self, _btn: Gtk.Button) -> None:
        file_dialog = Gtk.FileDialog(title=_("Choose Playlist Cover"))
        img_filter = Gtk.FileFilter()
        img_filter.set_name(_("Images (PNG, JPEG, WebP, SVG)"))
        for mime in ("image/png", "image/jpeg", "image/webp", "image/svg+xml"):
            img_filter.add_mime_type(mime)

        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(img_filter)
        file_dialog.set_filters(filters)
        file_dialog.set_default_filter(img_filter)

        file_dialog.open(self._parent, None, self._on_file_chosen)

    def _on_file_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.open_finish(result)
        except Exception:
            return
        if gfile is None:
            return
        path = gfile.get_path()
        if path:
            self._selected_cover_path = path
            self._refresh_cover_preview()

    def _cancel_preview_debounce(self) -> None:
        if self._preview_debounce_id != 0:
            GLib.source_remove(self._preview_debounce_id)
            self._preview_debounce_id = 0

    def _on_save_clicked(self, *_args: object) -> None:
        name = self._name_row.get_text().strip()
        if not name:
            return
        self._cancel_preview_debounce()
        desc = self._desc_row.get_text().strip()
        self._on_save(name, desc, self._selected_style_id, self._selected_cover_path)
        self.close()

    def _on_delete_clicked(self, _btn: Gtk.Button) -> None:
        self._cancel_preview_debounce()
        if self._playlist is not None and self._on_delete is not None:
            pl = self._playlist
            self.close()
            self._on_delete(pl)
