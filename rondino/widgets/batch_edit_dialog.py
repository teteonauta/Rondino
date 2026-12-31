"""Batch metadata editor dialog for editing an entire album or multiple tracks at once."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gio, GLib, Gtk

from rondino.artwork import load_square_image_texture
from rondino.i18n import _, n_
from rondino.library import LibraryManager
from rondino.models import Track
from rondino.online_metadata import TrackMetadataCandidate
from rondino.widgets.online_metadata_dialog import OnlineCandidatePickerDialog

_RATING_OPTIONS: tuple[tuple[str | None, str], ...] = (
    (None, _("Unrated")),
    ("explicit", _("Explicit (E)")),
    ("clean", _("Clean (C)")),
)


def _common_str(values: list[str]) -> str:
    clean = [v.strip() for v in values]
    if not clean:
        return ""
    first = clean[0]
    return first if all(v == first for v in clean) else ""


def _common_int(values: list[int]) -> int | None:
    if not values:
        return None
    first = values[0]
    return first if all(v == first for v in values) else None


class BatchTrackEditDialog(Adw.Dialog):
    """Edit shared metadata across multiple tracks (e.g., an entire album) safely."""

    def __init__(
        self,
        parent: Gtk.Window,
        library: LibraryManager,
        tracks: list[Track],
        title_hint: str = "",
        on_toast=None,
    ) -> None:
        super().__init__(
            title=_("Batch Edit"),
            content_width=520,
            content_height=610,
        )
        self._parent = parent
        self._prefs = getattr(parent, "_prefs", None)
        self._library = library
        self._tracks = list(tracks)
        self._on_toast = on_toast
        self._chosen_cover_path: str | None = None

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)

        cancel_btn = Gtk.Button(label=_("Cancel"))
        cancel_btn.connect("clicked", lambda _b: self.close())
        header.pack_start(cancel_btn)

        save_btn = Gtk.Button(label=_("Apply"))
        save_btn.add_css_class("suggested-action")
        save_btn.connect("clicked", self._on_save)
        header.pack_end(save_btn)
        toolbar.add_top_bar(header)

        body = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=18,
            margin_top=14,
            margin_bottom=20,
            margin_start=16,
            margin_end=16,
        )

        n = len(self._tracks)
        sel_text = n_("{count} track selected", "{count} tracks selected", n).format(count=n)
        subtitle_text = f"{title_hint} • {sel_text}" if title_hint else sel_text

        # Cover selector row
        cover_group = Adw.PreferencesGroup(
            title=_("Shared Metadata"),
            description=GLib.markup_escape_text(
                _("{summary}. Only checked fields will be updated.").format(
                    summary=subtitle_text
                )
            ),
        )

        if self._prefs is not None and self._prefs.has_any_metadata_service:
            online_btn = Gtk.Button(
                valign=Gtk.Align.CENTER,
                tooltip_text=_("Search album cover and metadata online"),
            )
            online_btn.add_css_class("flat")
            online_btn.set_child(
                Adw.ButtonContent(icon_name="edit-find-symbolic", label=_("Search Online"))
            )
            online_btn.connect("clicked", self._on_search_album_online)
            cover_group.set_header_suffix(online_btn)

        self._cover_check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
        self._cover_row = Adw.ActionRow(
            title=_("Album Cover"),
            subtitle=_("Apply a new cover image to all selected tracks"),
        )
        self._cover_row.add_prefix(self._cover_check)

        self._cover_preview = Gtk.Image(pixel_size=40)
        first_cov = next((t.cover_path for t in self._tracks if t.cover_path), "")
        if first_cov:
            tex = load_square_image_texture(first_cov, size=80)
            if tex is not None:
                self._cover_preview.set_from_paintable(tex)
        else:
            self._cover_preview.set_from_icon_name("folder-music-symbolic")
        self._cover_row.add_suffix(self._cover_preview)

        pick_cover_btn = Gtk.Button(label=_("Choose…"), valign=Gtk.Align.CENTER)
        pick_cover_btn.connect("clicked", self._on_pick_cover)
        self._cover_row.add_suffix(pick_cover_btn)
        cover_group.add(self._cover_row)
        body.append(cover_group)

        # Text & numeric fields with explicit per-field checkboxes
        fields_group = Adw.PreferencesGroup()

        self._checks: dict[str, Gtk.CheckButton] = {}
        self._entries: dict[str, Adw.EntryRow] = {}

        field_specs: tuple[tuple[str, str, str], ...] = (
            ("album", _("Album"), _common_str([t.album for t in self._tracks])),
            ("artist", _("Artist"), _common_str([t.artist for t in self._tracks])),
            ("album_artist", _("Album Artist"), _common_str([t.album_artist for t in self._tracks])),
            ("composer", _("Composer"), _common_str([t.composer for t in self._tracks])),
            ("genre", _("Genre"), _common_str([t.genre for t in self._tracks])),
        )

        for key, label, initial in field_specs:
            chk = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            row = Adw.EntryRow(title=label, text=initial)
            row.add_prefix(chk)
            row.connect("changed", lambda _r, c=chk: c.set_active(True))
            self._checks[key] = chk
            self._entries[key] = row
            fields_group.add(row)

        # Year field
        common_year = _common_int([t.year for t in self._tracks])
        self._year_check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
        self._year_row = Adw.SpinRow.new_with_range(0, 2100, 1)
        self._year_row.set_title(_("Year"))
        self._year_row.set_value(float(common_year if common_year is not None else 0))
        self._year_row.add_prefix(self._year_check)
        self._year_row.connect("notify::value", lambda *_a: self._year_check.set_active(True))
        fields_group.add(self._year_row)

        # Content rating field (pre-select the album's existing common rating!)
        ratings_set = {t.content_rating for t in self._tracks}
        common_rating = next(iter(ratings_set)) if len(ratings_set) == 1 else None
        init_rating_idx = (
            1 if common_rating == "explicit" else (2 if common_rating == "clean" else 0)
        )
        self._rating_check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
        self._rating_row = Adw.ComboRow(
            title=_("Content Rating"),
            model=Gtk.StringList.new([lbl for _val, lbl in _RATING_OPTIONS]),
        )
        self._rating_row.set_selected(init_rating_idx)
        self._rating_row.add_prefix(self._rating_check)
        self._rating_row.connect("notify::selected", lambda *_a: self._rating_check.set_active(True))
        fields_group.add(self._rating_row)

        body.append(fields_group)

        clamp = Adw.Clamp(maximum_size=480, child=body)
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            child=clamp,
        )
        toolbar.set_content(scroll)
        self.set_child(toolbar)

    def _on_pick_cover(self, _btn: Gtk.Button) -> None:
        dlg = Gtk.FileDialog(title=_("Choose Album Cover"))
        filt = Gtk.FileFilter()
        filt.set_name(_("Images"))
        for pat in ("*.png", "*.jpg", "*.jpeg", "*.webp"):
            filt.add_pattern(pat)
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(filt)
        dlg.set_filters(store)

        def _done(source: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                gfile = source.open_finish(res)
            except Exception:
                return
            if gfile is None:
                return
            path = gfile.get_path()
            if path:
                self._chosen_cover_path = path
                self._cover_check.set_active(True)
                tex = load_square_image_texture(path, size=80)
                if tex is not None:
                    self._cover_preview.set_from_paintable(tex)

        dlg.open(self._parent, None, _done)

    def _on_search_album_online(self, _btn: Gtk.Button) -> None:
        if self._prefs is None:
            return
        alb_q = self._entries["album"].get_text().strip() or _common_str([t.album for t in self._tracks])
        art_q = (
            self._entries["album_artist"].get_text().strip()
            or self._entries["artist"].get_text().strip()
            or _common_str([t.artist for t in self._tracks])
        )
        dlg = OnlineCandidatePickerDialog(
            parent=self._parent,
            prefs=self._prefs,
            mode="album",
            initial_album=alb_q,
            initial_artist=art_q,
            on_apply=self._on_online_album_applied,
        )
        dlg.present(self)

    def _on_online_album_applied(
        self, cand: TrackMetadataCandidate, local_cover: str, fields: set[str]
    ) -> None:
        if "cover" in fields and local_cover:
            self._chosen_cover_path = local_cover
            self._cover_check.set_active(True)
            tex = load_square_image_texture(local_cover, size=80)
            if tex is not None:
                self._cover_preview.set_from_paintable(tex)
        if "names" in fields:
            if cand.album:
                self._entries["album"].set_text(cand.album)
                self._checks["album"].set_active(True)
            if cand.artist:
                self._entries["artist"].set_text(cand.artist)
                self._checks["artist"].set_active(True)
            if cand.album_artist:
                self._entries["album_artist"].set_text(cand.album_artist)
                self._checks["album_artist"].set_active(True)
        if "genre_year" in fields:
            if cand.genre:
                self._entries["genre"].set_text(cand.genre)
                self._checks["genre"].set_active(True)
            if cand.year > 0:
                self._year_row.set_value(float(cand.year))
                self._year_check.set_active(True)
        if "rating" in fields and cand.content_rating in ("explicit", "clean"):
            self._rating_row.set_selected(
                1 if cand.content_rating == "explicit" else 2
            )
            self._rating_check.set_active(True)

    def _on_save(self, _btn: Gtk.Button) -> None:
        changes: dict[str, object] = {}
        for key, chk in self._checks.items():
            if chk.get_active():
                changes[key] = self._entries[key].get_text().strip()
        if self._year_check.get_active():
            changes["year"] = int(self._year_row.get_value())
        if self._rating_check.get_active():
            idx = self._rating_row.get_selected()
            if 0 <= idx < len(_RATING_OPTIONS):
                changes["content_rating"] = _RATING_OPTIONS[idx][0]
        if self._cover_check.get_active() and self._chosen_cover_path:
            changes["cover_path"] = self._chosen_cover_path

        if not changes:
            self.close()
            return

        write_tags = bool(getattr(self._prefs, "write_tags_to_files", True))
        updated = self._library.update_tracks_metadata_batch(
            self._tracks,
            write_to_file=write_tags,
            **changes,
        )
        self.close()
        if self._on_toast is not None and updated > 0:
            self._on_toast(
                n_("{count} track updated", "{count} tracks updated", updated).format(
                    count=updated
                )
            )
