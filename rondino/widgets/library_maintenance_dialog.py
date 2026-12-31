"""Library Maintenance dialog: find/clean duplicate tracks and missing audio files."""

from __future__ import annotations

from pathlib import Path
import threading

import gi

gi.require_version("Adw", "1")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gio, GLib, Gtk

from rondino.i18n import _, n_
from rondino.library import LibraryManager
from rondino.models import Track
from rondino.tag_writer import uri_to_local_path


def _make_loading_page(text: str) -> Gtk.Widget:
    box = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL,
        spacing=12,
        halign=Gtk.Align.CENTER,
        valign=Gtk.Align.CENTER,
        vexpand=True,
        hexpand=True,
    )
    spinner = Adw.Spinner(width_request=32, height_request=32)
    lbl = Gtk.Label(label=text)
    lbl.add_css_class("dim-label")
    box.append(spinner)
    box.append(lbl)
    return box


def _format_file_meta(track: Track) -> str:
    p = uri_to_local_path(track.uri)
    parts: list[str] = []
    if track.album:
        parts.append(track.album)
    parts.append(track.duration_str)
    if p is not None and p.is_file():
        ext = p.suffix.lstrip(".").upper()
        if ext:
            parts.append(ext)
        try:
            mb = p.stat().st_size / (1024 * 1024)
            parts.append(f"{mb:.1f} MB")
        except OSError:
            pass
        home = str(Path.home())
        parent_str = str(p.parent)
        if parent_str.startswith(home + "/"):
            parent_str = "~" + parent_str[len(home) :]
        parts.append(parent_str)
    return " • ".join(parts)


class LibraryMaintenanceDialog(Adw.Dialog):
    """Dialog to inspect and clean duplicate tracks and missing file references."""

    def __init__(
        self,
        parent: Gtk.Window,
        library: LibraryManager,
        on_toast=None,
    ) -> None:
        super().__init__(
            title=_("Library Maintenance"),
            content_width=620,
            content_height=600,
        )
        self._parent = parent
        self._library = library
        self._on_toast = on_toast
        self._scan_token: int = 0

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()

        self._view_stack = Adw.ViewStack()

        self._tab_group = Adw.ToggleGroup(homogeneous=True)
        self._tab_group.add_css_class("round")
        self._tab_group.add(Adw.Toggle(name="duplicates", label=_("Duplicates")))
        self._tab_group.add(Adw.Toggle(name="missing", label=_("Missing Files")))
        self._tab_group.set_active_name("duplicates")
        self._tab_group.connect(
            "notify::active-name",
            lambda grp, _p: self._view_stack.set_visible_child_name(
                grp.get_active_name() or "duplicates"
            ),
        )
        header.set_title_widget(self._tab_group)

        self._refresh_btn = Gtk.Button(
            icon_name="view-refresh-symbolic",
            tooltip_text=_("Check again"),
        )
        self._refresh_btn.connect("clicked", lambda _b: self._reload_all())
        header.pack_start(self._refresh_btn)

        toolbar.add_top_bar(header)

        # Page 1: Duplicadas
        self._dup_stack = Gtk.Stack(vexpand=True, hexpand=True)
        self._dup_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=18,
            margin_top=16,
            margin_bottom=20,
            margin_start=16,
            margin_end=16,
        )
        dup_clamp = Adw.Clamp(maximum_size=560, child=self._dup_box)
        dup_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            child=dup_clamp,
        )
        self._dup_stack.add_named(
            _make_loading_page(_("Scanning for duplicate tracks…")),
            "loading",
        )
        self._dup_stack.add_named(dup_scroll, "list")
        self._dup_stack.add_named(
            Adw.StatusPage(
                icon_name="object-select-symbolic",
                title=_("No Duplicate Tracks"),
                description=_("No tracks with matching titles and artists were found."),
            ),
            "empty",
        )
        self._view_stack.add_named(self._dup_stack, "duplicates")

        # Page 2: Missing Files
        self._miss_stack = Gtk.Stack(vexpand=True, hexpand=True)
        self._miss_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=16,
            margin_top=16,
            margin_bottom=20,
            margin_start=16,
            margin_end=16,
        )
        miss_clamp = Adw.Clamp(maximum_size=560, child=self._miss_box)
        miss_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            child=miss_clamp,
        )
        self._miss_stack.add_named(
            _make_loading_page(_("Checking files on disk…")),
            "loading",
        )
        self._miss_stack.add_named(miss_scroll, "list")
        self._miss_stack.add_named(
            Adw.StatusPage(
                icon_name="emblem-ok-symbolic",
                title=_("No Missing Files"),
                description=_("All playlists, favorites, and metadata point to existing files."),
            ),
            "empty",
        )
        self._view_stack.add_named(self._miss_stack, "missing")

        toolbar.set_content(self._view_stack)
        self.set_child(toolbar)

        self.connect("closed", self._on_closed)
        self._reload_all()

    def _on_closed(self, _dlg: Adw.Dialog) -> None:
        self._scan_token += 1

    def _emit_toast(self, msg: str) -> None:
        if self._on_toast is not None:
            self._on_toast(msg)

    @staticmethod
    def _clear_box(box: Gtk.Box) -> None:
        child = box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            box.remove(child)
            child = nxt

    def _reload_all(self) -> None:
        self._scan_token += 1
        token = self._scan_token
        self._refresh_btn.set_sensitive(False)
        self._dup_stack.set_visible_child_name("loading")
        self._miss_stack.set_visible_child_name("loading")

        def _worker() -> None:
            try:
                dup_groups = self._library.find_duplicate_tracks()
            except Exception:
                dup_groups = []
            try:
                missing_entries = self._library.find_missing_entries()
            except Exception:
                missing_entries = []
            GLib.idle_add(self._apply_scan_results, token, dup_groups, missing_entries)

        threading.Thread(
            target=_worker,
            name="rondino-maintenance-scan",
            daemon=True,
        ).start()

    def _apply_scan_results(
        self,
        token: int,
        dup_groups: list[list[Track]],
        missing_entries: list[dict[str, object]],
    ) -> bool:
        if token != self._scan_token:
            return False
        self._refresh_btn.set_sensitive(True)
        self._populate_duplicates(dup_groups)
        self._populate_missing(missing_entries)
        return False

    def _populate_duplicates(self, groups: list[list[Track]]) -> None:
        self._clear_box(self._dup_box)
        if not groups:
            self._dup_stack.set_visible_child_name("empty")
            return

        self._dup_stack.set_visible_child_name("list")
        grp_text = n_("{count} group found", "{count} groups found", len(groups)).format(
            count=len(groups)
        )
        summary = Gtk.Label(
            label=_(
                "{summary}. Moving a copy to Trash can be undone in your file manager."
            ).format(summary=grp_text),
            xalign=0.0,
            wrap=True,
        )
        summary.add_css_class("caption")
        summary.add_css_class("dim-label")
        self._dup_box.append(summary)

        for grp in groups[:200]:
            first = grp[0]
            pref_grp = Adw.PreferencesGroup(
                title=GLib.markup_escape_text(f"{first.title} — {first.artist}"),
                description=n_("{count} copy found", "{count} copies found", len(grp)).format(
                    count=len(grp)
                ),
            )
            for trk in grp:
                p = uri_to_local_path(trk.uri)
                row_title = p.name if p is not None else trk.title
                row = Adw.ActionRow(use_markup=False)
                row.set_title(row_title)
                row.set_subtitle(_format_file_meta(trk))

                if p is not None and p.parent.is_dir():
                    open_btn = Gtk.Button(
                        icon_name="folder-open-symbolic",
                        tooltip_text=_("Open containing folder"),
                        valign=Gtk.Align.CENTER,
                    )
                    open_btn.add_css_class("flat")
                    open_btn.add_css_class("circular")
                    open_btn.connect("clicked", lambda _b, d=p.parent: self._open_folder(d))
                    row.add_suffix(open_btn)

                trash_btn = Gtk.Button(
                    icon_name="user-trash-symbolic",
                    tooltip_text=_("Move copy to Trash"),
                    valign=Gtk.Align.CENTER,
                )
                trash_btn.add_css_class("flat")
                trash_btn.add_css_class("circular")
                trash_btn.connect("clicked", lambda _b, t=trk: self._confirm_trash_track(t))
                row.add_suffix(trash_btn)
                pref_grp.add(row)

            self._dup_box.append(pref_grp)

    def _populate_missing(self, missing: list[dict[str, object]]) -> None:
        self._clear_box(self._miss_box)
        if not missing:
            self._miss_stack.set_visible_child_name("empty")
            return

        self._miss_stack.set_visible_child_name("list")
        group = Adw.PreferencesGroup(
            title=n_(
                "{count} missing file", "{count} missing files", len(missing)
            ).format(count=len(missing)),
            description=_("Outdated references to files that were moved or deleted."),
        )

        clean_all_btn = Gtk.Button(label=_("Clean All"), valign=Gtk.Align.CENTER)
        clean_all_btn.add_css_class("pill")
        clean_all_btn.add_css_class("destructive-action")
        clean_all_btn.connect("clicked", self._on_clean_all_missing)
        group.set_header_suffix(clean_all_btn)

        for entry in missing[:300]:
            uri = str(entry["uri"])
            label = str(entry["label"])
            path_str = str(entry["path"])
            sources = ", ".join(entry["sources"])  # type: ignore[arg-type]
            row = Adw.ActionRow(use_markup=False)
            row.set_title(label)
            row.set_subtitle(f"{sources} • {path_str}")
            rm_btn = Gtk.Button(
                icon_name="user-trash-symbolic",
                tooltip_text=_("Remove this reference"),
                valign=Gtk.Align.CENTER,
            )
            rm_btn.add_css_class("flat")
            rm_btn.add_css_class("circular")
            rm_btn.connect("clicked", lambda _b, u=uri: self._on_clean_single_missing(u))
            row.add_suffix(rm_btn)
            group.add(row)

        if len(missing) > 300:
            more_lbl = Gtk.Label(
                label=_(
                    "Showing the first 300 of {total} items. Click “Clean All” to remove all at once."
                ).format(total=len(missing)),
                xalign=0.0,
                wrap=True,
            )
            more_lbl.add_css_class("caption")
            more_lbl.add_css_class("dim-label")
            self._miss_box.append(more_lbl)

        self._miss_box.append(group)

    @staticmethod
    def _open_folder(folder: Path) -> None:
        try:
            Gio.AppInfo.launch_default_for_uri(folder.as_uri(), None)
        except Exception:
            pass

    def _confirm_trash_track(self, track: Track) -> None:
        p = uri_to_local_path(track.uri)
        fname = p.name if p is not None else track.title
        alert = Adw.AlertDialog(
            heading=_("Move Copy to Trash?"),
            body=_(
                '"{filename}" will be moved to the Trash and removed from your library.'
            ).format(filename=fname),
        )
        alert.add_response("cancel", _("Cancel"))
        alert.add_response("trash", _("Move to Trash"))
        alert.set_response_appearance("trash", Adw.ResponseAppearance.DESTRUCTIVE)
        alert.set_default_response("cancel")
        alert.set_close_response("cancel")

        def _on_resp(_dlg: Adw.AlertDialog, resp: str) -> None:
            if resp == "trash":
                ok, msg = self._library.trash_track_file(track)
                self._emit_toast(msg)
                if ok:
                    self._reload_all()

        alert.connect("response", _on_resp)
        alert.present(self._parent)

    def _on_clean_single_missing(self, uri: str) -> None:
        removed = self._library.clean_missing_entries([uri])
        if removed:
            self._emit_toast(_("Missing reference removed"))
            self._reload_all()

    def _on_clean_all_missing(self, _btn: Gtk.Button) -> None:
        removed = self._library.clean_missing_entries()
        if removed:
            self._emit_toast(
                n_(
                    "{count} reference cleaned from library",
                    "{count} references cleaned from library",
                    removed,
                ).format(count=removed)
            )
            self._reload_all()
