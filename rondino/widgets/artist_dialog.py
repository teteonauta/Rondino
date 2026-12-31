"""Native Libadwaita Dialog for editing an Artist's name, photo, and description."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gio, Gtk

from rondino.artwork import get_item_cover_texture, load_square_image_texture
from rondino.i18n import _
from rondino.library import LibraryManager
from rondino.models import Album
from rondino.online_metadata import ArtistInfoCandidate
from rondino.widgets.online_metadata_dialog import OnlineCandidatePickerDialog


class ArtistEditorDialog(Adw.Dialog):
    """Edit artist name, circular photo, and biography/description."""

    def __init__(
        self,
        parent: Gtk.Window,
        artist_name: str,
        fallback_album: Album | None,
        library: LibraryManager,
        on_saved=None,
    ) -> None:
        super().__init__(
            title=_("Edit Artist"),
            content_width=460,
            content_height=520,
        )
        self._parent = parent
        self._prefs = getattr(parent, "_prefs", None)
        self._artist_name = artist_name
        self._fallback_album = fallback_album
        self._library = library
        self._on_saved = on_saved

        profile = library.get_artist_profile(artist_name)
        self._photo_path: str = profile["photo_path"]
        initial_desc: str = profile["description"]

        toolbar = Adw.ToolbarView()

        header = Adw.HeaderBar(
            show_start_title_buttons=False,
            show_end_title_buttons=False,
        )
        cancel_btn = Gtk.Button(label=_("Cancel"))
        cancel_btn.connect("clicked", lambda _b: self.close())
        header.pack_start(cancel_btn)

        header.set_title_widget(Adw.WindowTitle(title=_("Edit Artist")))

        self._save_btn = Gtk.Button(label=_("Save"))
        self._save_btn.add_css_class("suggested-action")
        self._save_btn.connect("clicked", self._on_save_clicked)
        header.pack_end(self._save_btn)

        toolbar.add_top_bar(header)

        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
        )
        clamp = Adw.Clamp(
            maximum_size=420,
            margin_top=16,
            margin_bottom=20,
            margin_start=16,
            margin_end=16,
        )
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)

        # --- Circular photo preview + Choose / Remove buttons ---
        photo_sec = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            halign=Gtk.Align.CENTER,
        )
        avatar_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, halign=Gtk.Align.CENTER)
        avatar_frame.add_css_class("artist-avatar")
        avatar_frame.set_size_request(104, 104)
        self._preview_img = Gtk.Image(pixel_size=104)
        avatar_frame.append(self._preview_img)
        photo_sec.append(avatar_frame)

        btn_row = Adw.WrapBox(
            child_spacing=8,
            line_spacing=6,
            align=0.5,
            halign=Gtk.Align.CENTER,
        )
        pick_btn = Gtk.Button()
        pick_btn.add_css_class("pill")
        pick_btn.set_child(
            Adw.ButtonContent(icon_name="insert-image-symbolic", label=_("Change Photo…"))
        )
        pick_btn.connect("clicked", self._on_choose_photo)
        btn_row.append(pick_btn)

        self._remove_photo_btn = Gtk.Button(label=_("Remove Photo"))
        self._remove_photo_btn.add_css_class("pill")
        self._remove_photo_btn.connect("clicked", self._on_remove_photo)
        btn_row.append(self._remove_photo_btn)

        has_artist_svc = bool(getattr(self._prefs, "has_any_artist_service", True))
        self._search_online_btn = Gtk.Button(
            tooltip_text=_("Search official photo and biography online"),
            visible=has_artist_svc,
        )
        self._search_online_btn.add_css_class("pill")
        self._search_online_btn.set_child(
            Adw.ButtonContent(icon_name="edit-find-symbolic", label=_("Search Online"))
        )
        self._search_online_btn.connect("clicked", self._on_search_artist_online)
        btn_row.append(self._search_online_btn)
        photo_sec.append(btn_row)
        body.append(photo_sec)

        # --- Artist Name ---
        name_group = Adw.PreferencesGroup(title=_("Details"))
        self._name_row = Adw.EntryRow(title=_("Artist Name"), text=artist_name)
        self._name_row.connect("changed", lambda _r: self._update_save_sensitivity())
        name_group.add(self._name_row)
        body.append(name_group)

        # --- Description / Biography ---
        desc_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        desc_title = Gtk.Label(label=_("Description"), xalign=0.0)
        desc_title.add_css_class("heading")
        desc_col.append(desc_title)

        desc_card = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, hexpand=True)
        desc_card.add_css_class("card")
        desc_card.set_size_request(-1, 130)

        desc_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
        )
        self._desc_view = Gtk.TextView(
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            top_margin=10,
            bottom_margin=10,
            left_margin=12,
            right_margin=12,
        )
        self._desc_view.add_css_class("lyrics-editor-text")
        self._desc_buffer = self._desc_view.get_buffer()
        self._desc_buffer.set_text(initial_desc)
        desc_scroll.set_child(self._desc_view)
        desc_card.append(desc_scroll)
        desc_col.append(desc_card)
        body.append(desc_col)

        clamp.set_child(body)
        scroll.set_child(clamp)
        toolbar.set_content(scroll)
        self.set_child(toolbar)

        self._refresh_photo_preview()
        self._update_save_sensitivity()

    def _refresh_photo_preview(self) -> None:
        tex = load_square_image_texture(self._photo_path, size=208) if self._photo_path else None
        if tex is None and self._fallback_album is not None:
            tex = get_item_cover_texture(self._fallback_album, size=208)
        if tex is not None:
            self._preview_img.set_from_paintable(tex)
        else:
            self._preview_img.set_from_icon_name("avatar-default-symbolic")
        self._remove_photo_btn.set_visible(bool(self._photo_path))

    def _update_save_sensitivity(self) -> None:
        self._save_btn.set_sensitive(bool(self._name_row.get_text().strip()))

    def _on_remove_photo(self, _btn: Gtk.Button) -> None:
        self._photo_path = ""
        self._refresh_photo_preview()

    def _on_choose_photo(self, _btn: Gtk.Button) -> None:
        file_dialog = Gtk.FileDialog(title=_("Choose Artist Photo"))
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
            self._photo_path = path
            self._refresh_photo_preview()

    def _on_search_artist_online(self, _btn: Gtk.Button) -> None:
        if self._prefs is None:
            return
        query_name = self._name_row.get_text().strip() or self._artist_name
        dlg = OnlineCandidatePickerDialog(
            parent=self._parent,
            prefs=self._prefs,
            mode="artist",
            initial_artist=query_name,
            on_apply=self._on_online_artist_applied,
        )
        dlg.present(self)

    def _on_online_artist_applied(
        self, cand: ArtistInfoCandidate, local_photo: str, fields: set[str]
    ) -> None:
        if "photo" in fields and local_photo:
            self._photo_path = local_photo
            self._refresh_photo_preview()
        if "bio" in fields and cand.bio:
            self._desc_buffer.set_text(cand.bio)

    def _on_save_clicked(self, _btn: Gtk.Button) -> None:
        new_name = self._name_row.get_text().strip()
        if not new_name:
            return
        start_it, end_it = self._desc_buffer.get_bounds()
        description = self._desc_buffer.get_text(start_it, end_it, False).strip()

        final_name = self._library.update_artist_profile(
            old_name=self._artist_name,
            new_name=new_name,
            photo_path=self._photo_path,
            description=description,
        )
        if self._on_saved is not None:
            self._on_saved(final_name)
        self.close()
