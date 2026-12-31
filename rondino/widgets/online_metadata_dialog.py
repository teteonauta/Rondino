"""Libadwaita dialogs for per-item and batch online metadata, artwork, artist & lyrics preview."""

from __future__ import annotations

from dataclasses import dataclass
import threading

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, GLib, Gtk, Pango

from rondino.artwork import load_square_image_texture
from rondino.i18n import _, n_
from rondino.library import LibraryManager
from rondino.lrclib import (
    LyricsCandidate,
    fetch_lyrics_online_detailed,
    search_lyrics_online_candidates,
)
from rondino.models import Album, Track
from rondino.online_metadata import (
    ArtistInfoCandidate,
    TrackMetadataCandidate,
    download_online_image,
    search_album_metadata,
    search_artist_info,
    search_track_metadata,
)
from rondino.preferences import PreferencesStore
from rondino.scanner import parse_lrc_rich


# ======================================================================
# 1. Per-Item Online Candidate Picker (Track / Album / Artist)
# ======================================================================


class OnlineCandidatePickerDialog(Adw.Dialog):
    """Search online APIs for one Track, Album, or Artist with live preview & field selection."""

    def __init__(
        self,
        parent: Gtk.Window,
        prefs: PreferencesStore,
        *,
        mode: str,  # "track" | "album" | "artist"
        initial_title: str = "",
        initial_artist: str = "",
        initial_album: str = "",
        on_apply,
    ) -> None:
        titles = {
            "track": _("Search Track Metadata"),
            "album": _("Search Album Metadata"),
            "artist": _("Search Photo & Biography"),
        }
        super().__init__(
            title=titles.get(mode, _("Search Online")),
            content_width=560,
            content_height=620,
        )
        self._parent = parent
        self._prefs = prefs
        self._mode = mode
        self._on_apply = on_apply
        self._search_token = 0
        self._candidates: list[object] = []
        self._downloaded_images: dict[str, str] = {}
        self._selected_index: int = -1
        self._closed = False

        self.connect("closed", lambda *_a: setattr(self, "_closed", True))

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)

        cancel_btn = Gtk.Button(label=_("Cancel"))
        cancel_btn.connect("clicked", lambda _b: self.close())
        header.pack_start(cancel_btn)

        header.set_title_widget(Adw.WindowTitle(title=titles.get(mode, _("Search Online"))))

        self._apply_btn = Gtk.Button(label=_("Apply"), sensitive=False)
        self._apply_btn.add_css_class("suggested-action")
        self._apply_btn.connect("clicked", self._on_apply_clicked)
        header.pack_end(self._apply_btn)
        toolbar.add_top_bar(header)

        root = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=12,
            margin_bottom=16,
            margin_start=16,
            margin_end=16,
            vexpand=True,
        )

        # Editable search query bar
        search_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        default_q = (
            initial_artist.strip()
            if mode == "artist"
            else " ".join(
                p
                for p in (
                    initial_artist.strip(),
                    initial_album.strip() if mode == "album" else initial_title.strip(),
                )
                if p
            )
        )
        self._query_entry = Gtk.SearchEntry(
            text=default_q,
            placeholder_text=_("Search…"),
            hexpand=True,
        )
        self._query_entry.connect("activate", lambda _e: self._start_search())
        search_row.append(self._query_entry)

        self._search_btn = Gtk.Button(label=_("Search"))
        self._search_btn.connect("clicked", lambda _b: self._start_search())
        search_row.append(self._search_btn)
        root.append(search_row)

        # Keep structured query hints for initial search
        self._init_title = initial_title
        self._init_artist = initial_artist
        self._init_album = initial_album
        self._initial_query_str = default_q

        # Main results stack (loading / empty / list)
        self._stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            transition_duration=140,
            vexpand=True,
            hexpand=True,
        )

        loading_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            vexpand=True,
        )
        spinner = Adw.Spinner()
        spinner.set_size_request(32, 32)
        loading_lbl = Gtk.Label(label=_("Searching online sources…"))
        loading_lbl.add_css_class("dim-label")
        loading_box.append(spinner)
        loading_box.append(loading_lbl)
        self._stack.add_named(loading_box, "loading")

        self._empty_status = Adw.StatusPage(
            icon_name="edit-find-symbolic",
            title=_("No Results Found"),
            description=_(
                "Try refining your search or check enabled sources in Preferences → Services."
            ),
            vexpand=True,
        )
        self._empty_status.add_css_class("compact")
        self._stack.add_named(self._empty_status, "empty")

        self._listbox = Gtk.ListBox(
            selection_mode=Gtk.SelectionMode.SINGLE,
            activate_on_single_click=True,
        )
        self._listbox.add_css_class("boxed-list")
        self._listbox.connect("row-selected", self._on_row_selected)

        list_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
            child=self._listbox,
        )
        self._stack.add_named(list_scroll, "results")
        root.append(self._stack)

        # Per-field checkboxes so the user picks exactly what to apply
        self._field_checks: dict[str, Gtk.CheckButton] = {}
        fields_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        flbl = Gtk.Label(label=_("Apply from selected result:"), xalign=0.0)
        flbl.add_css_class("caption")
        flbl.add_css_class("dim-label")
        fields_box.append(flbl)

        wrap = Adw.WrapBox(child_spacing=12, line_spacing=6)
        if mode == "artist":
            specs = (("photo", _("Official photo"), True), ("bio", _("Biography"), True))
        elif mode == "album":
            specs = (
                ("cover", _("Album cover"), True),
                ("genre_year", _("Genre & Year"), True),
                ("names", _("Album & Artist"), False),
                ("rating", _("Content rating (E/C)"), True),
            )
        else:
            specs = (
                ("cover", _("Album cover"), True),
                ("genre_year", _("Genre & Year"), True),
                ("names", _("Title, Artist & Album"), False),
                ("track_num", _("Track & Disc #"), True),
                ("rating", _("Content rating (E/C)"), True),
            )

        for key, label, default_on in specs:
            chk = Gtk.CheckButton(label=label, active=default_on)
            self._field_checks[key] = chk
            wrap.append(chk)
        fields_box.append(wrap)
        root.append(fields_box)

        toolbar.set_content(root)
        self.set_child(toolbar)

        GLib.idle_add(self._start_search)

    def _start_search(self) -> bool:
        self._search_token += 1
        tok = self._search_token
        query = self._query_entry.get_text().strip()
        if not query:
            return False

        self._stack.set_visible_child_name("loading")
        self._apply_btn.set_sensitive(False)
        self._search_btn.set_sensitive(False)

        use_structured = query == self._initial_query_str
        mode = self._mode
        use_itunes = self._prefs.service_itunes
        use_deezer = self._prefs.service_deezer
        use_mb = self._prefs.service_musicbrainz
        use_wiki = self._prefs.service_wikipedia

        def _worker() -> None:
            if mode == "artist":
                res: list[object] = list(
                    search_artist_info(
                        query,
                        use_deezer=use_deezer,
                        use_wikipedia=use_wiki,
                    )
                )
            elif mode == "album":
                alb_q = self._init_album if use_structured else query
                art_q = self._init_artist if use_structured else ""
                res = list(
                    search_album_metadata(
                        alb_q,
                        art_q,
                        use_itunes=use_itunes,
                        use_deezer=use_deezer,
                        use_musicbrainz=use_mb,
                    )
                )
            else:
                t_q = self._init_title if use_structured else query
                a_q = self._init_artist if use_structured else ""
                alb_q = self._init_album if use_structured else ""
                res = list(
                    search_track_metadata(
                        t_q,
                        a_q,
                        alb_q,
                        use_itunes=use_itunes,
                        use_deezer=use_deezer,
                        use_musicbrainz=use_mb,
                    )
                )

            # Pre-download thumbnails for the top 6 candidates so previews look crisp immediately!
            dl_map: dict[str, str] = {}
            for cand in res[:6]:
                url = getattr(cand, "photo_url", "") or getattr(cand, "cover_url", "")
                if url and url not in dl_map:
                    local = download_online_image(url)
                    if local:
                        dl_map[url] = local

            GLib.idle_add(self._on_search_finished, tok, res, dl_map)

        threading.Thread(
            target=_worker,
            name="rondino-online-picker",
            daemon=True,
        ).start()
        return False

    def _on_search_finished(
        self, token: int, results: list[object], dl_map: dict[str, str]
    ) -> bool:
        if self._closed or token != self._search_token:
            return False
        self._search_btn.set_sensitive(True)
        self._candidates = results
        self._downloaded_images.update(dl_map)
        self._selected_index = -1

        child = self._listbox.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._listbox.remove(child)
            child = nxt

        if not results:
            self._stack.set_visible_child_name("empty")
            self._apply_btn.set_sensitive(False)
            return False

        for idx, cand in enumerate(results):
            row = Gtk.ListBoxRow()
            row._cand_index = idx  # type: ignore[attr-defined]
            hbox = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=12,
                margin_top=8,
                margin_bottom=8,
                margin_start=10,
                margin_end=10,
                valign=Gtk.Align.CENTER,
            )

            # Thumbnail preview
            frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
            frame.add_css_class("artist-avatar" if self._mode == "artist" else "track-row-cover")
            frame.set_size_request(52, 52)
            img = Gtk.Image(pixel_size=52)
            url = getattr(cand, "photo_url", "") or getattr(cand, "cover_url", "")
            local = self._downloaded_images.get(url, "")
            tex = load_square_image_texture(local, size=104) if local else None
            if tex is not None:
                img.set_from_paintable(tex)
            else:
                img.set_from_icon_name(
                    "avatar-default-symbolic" if self._mode == "artist" else "folder-music-symbolic"
                )
            frame.append(img)
            hbox.append(frame)

            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True, valign=Gtk.Align.CENTER)

            if isinstance(cand, ArtistInfoCandidate):
                title_text = cand.name
                sub_parts: list[str] = []
                if cand.photo_url:
                    sub_parts.append(_("Official photo"))
                if cand.bio:
                    sub_parts.append(_("Biography"))
                sub_text = " • ".join(sub_parts) or _("No extra media")
                extra_text = cand.bio[:130].strip() + ("…" if len(cand.bio) > 130 else "") if cand.bio else ""
            elif isinstance(cand, TrackMetadataCandidate):
                title_text = (
                    cand.album if self._mode == "album" else (cand.title or cand.album)
                )
                meta_parts = [p for p in (cand.artist, cand.album if self._mode != "album" else "") if p]
                sub_text = " — ".join(meta_parts)
                det_parts: list[str] = []
                if cand.year:
                    det_parts.append(str(cand.year))
                if cand.genre:
                    det_parts.append(cand.genre)
                if cand.content_rating == "explicit":
                    det_parts.append(_("Explicit (E)"))
                elif cand.content_rating == "clean":
                    det_parts.append(_("Clean (C)"))
                if cand.cover_url:
                    det_parts.append(_("HD Cover"))
                extra_text = " • ".join(det_parts)
            else:
                title_text, sub_text, extra_text = "", "", ""

            t_lbl = Gtk.Label(
                label=title_text,
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                lines=1,
                width_chars=1,
            )
            t_lbl.add_css_class("heading")
            col.append(t_lbl)

            if sub_text:
                s_lbl = Gtk.Label(
                    label=sub_text,
                    xalign=0.0,
                    ellipsize=Pango.EllipsizeMode.END,
                    lines=1,
                    width_chars=1,
                )
                s_lbl.add_css_class("caption")
                col.append(s_lbl)

            if extra_text:
                e_lbl = Gtk.Label(
                    label=extra_text,
                    xalign=0.0,
                    ellipsize=Pango.EllipsizeMode.END,
                    lines=2 if self._mode == "artist" else 1,
                    wrap=self._mode == "artist",
                    width_chars=1,
                )
                e_lbl.add_css_class("caption")
                e_lbl.add_css_class("dim-label")
                col.append(e_lbl)

            hbox.append(col)

            src_lbl = Gtk.Label(
                label=getattr(cand, "source", ""),
                valign=Gtk.Align.CENTER,
            )
            src_lbl.add_css_class("caption")
            src_lbl.add_css_class("lyrics-mode-badge")
            hbox.append(src_lbl)

            row.set_child(hbox)
            self._listbox.append(row)

        first = self._listbox.get_row_at_index(0)
        if first is not None:
            self._listbox.select_row(first)
        self._stack.set_visible_child_name("results")
        return False

    def _on_row_selected(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is None:
            self._selected_index = -1
            self._apply_btn.set_sensitive(False)
            return
        self._selected_index = int(getattr(row, "_cand_index", -1))
        self._apply_btn.set_sensitive(0 <= self._selected_index < len(self._candidates))

    def _on_apply_clicked(self, _btn: Gtk.Button) -> None:
        if not (0 <= self._selected_index < len(self._candidates)):
            return
        cand = self._candidates[self._selected_index]
        selected_fields = {k for k, chk in self._field_checks.items() if chk.get_active()}
        url = getattr(cand, "photo_url", "") or getattr(cand, "cover_url", "")
        local_img = self._downloaded_images.get(url, "")

        if url and not local_img and (("photo" in selected_fields) or ("cover" in selected_fields)):
            self._apply_btn.set_sensitive(False)

            def _dl_and_finish() -> None:
                path = download_online_image(url)

                def _done() -> bool:
                    if not self._closed:
                        self._on_apply(cand, path, selected_fields)
                        self.close()
                    return False

                GLib.idle_add(_done)

            threading.Thread(target=_dl_and_finish, daemon=True).start()
            return

        self._on_apply(cand, local_img, selected_fields)
        self.close()


# ======================================================================
# 2. Batch Online Preview Dialog (launched from Configurações → Serviços)
# ======================================================================


@dataclass
class _BatchPreviewItem:
    key: str
    title: str
    summary: str
    source: str
    image_path: str
    payload: object
    check: Gtk.CheckButton | None = None


class BatchOnlineMetadataDialog(Adw.Dialog):
    """Automatic library-wide online lookup with visual preview & per-item approval."""

    def __init__(
        self,
        parent: Gtk.Window,
        library: LibraryManager,
        prefs: PreferencesStore,
        *,
        mode: str,  # "artists" | "albums" | "lyrics"
        on_toast=None,
    ) -> None:
        titles = {
            "artists": _("Fetch Artist Photos & Bios"),
            "albums": _("Fetch Covers & Metadata"),
            "lyrics": _("Fetch Missing Lyrics"),
        }
        super().__init__(
            title=titles.get(mode, _("Fetch Online Metadata")),
            content_width=620,
            content_height=650,
        )
        self._parent = parent
        self._library = library
        self._prefs = prefs
        self._mode = mode
        self._on_toast = on_toast
        self._cancel_event = threading.Event()
        self._closed = False
        self._items: list[_BatchPreviewItem] = []

        def _on_closed(*_a: object) -> None:
            self._closed = True
            self._cancel_event.set()

        self.connect("closed", _on_closed)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)

        close_btn = Gtk.Button(label=_("Close"))
        close_btn.connect("clicked", lambda _b: self.close())
        header.pack_start(close_btn)

        header.set_title_widget(Adw.WindowTitle(title=titles.get(mode, _("Search Online"))))

        self._apply_btn = Gtk.Button(label=_("Apply"), sensitive=False)
        self._apply_btn.add_css_class("suggested-action")
        self._apply_btn.connect("clicked", self._on_apply_selected)
        header.pack_end(self._apply_btn)
        toolbar.add_top_bar(header)

        root = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            margin_top=12,
            margin_bottom=14,
            margin_start=16,
            margin_end=16,
            vexpand=True,
        )

        # Progress header
        self._progress_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        prog_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._status_lbl = Gtk.Label(
            label=_("Preparing search…"),
            xalign=0.0,
            hexpand=True,
            ellipsize=Pango.EllipsizeMode.END,
        )
        self._status_lbl.add_css_class("caption")
        self._status_lbl.add_css_class("dim-label")
        prog_top.append(self._status_lbl)

        self._stop_btn = Gtk.Button(label=_("Stop"))
        self._stop_btn.add_css_class("flat")
        self._stop_btn.connect("clicked", self._on_stop_clicked)
        prog_top.append(self._stop_btn)
        self._progress_box.append(prog_top)

        self._progress_bar = Gtk.ProgressBar(fraction=0.0, hexpand=True)
        self._progress_box.append(self._progress_bar)
        root.append(self._progress_box)

        # Selection toolbar
        sel_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, visible=False)
        self._sel_bar = sel_bar
        sel_hint = Gtk.Label(
            label=_("Review matches below and choose what to apply:"),
            xalign=0.0,
            hexpand=True,
        )
        sel_hint.add_css_class("caption")
        sel_hint.add_css_class("dim-label")
        sel_bar.append(sel_hint)

        all_btn = Gtk.Button(label=_("All"))
        all_btn.add_css_class("flat")
        all_btn.connect("clicked", lambda _b: self._set_all_checked(True))
        sel_bar.append(all_btn)

        none_btn = Gtk.Button(label=_("None"))
        none_btn.add_css_class("flat")
        none_btn.connect("clicked", lambda _b: self._set_all_checked(False))
        sel_bar.append(none_btn)
        root.append(sel_bar)

        # Content stack: results list or empty state
        self._stack = Gtk.Stack(vexpand=True, hexpand=True)

        self._listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._listbox.add_css_class("boxed-list")
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
            child=self._listbox,
        )
        self._stack.add_named(scroll, "list")

        self._empty_page = Adw.StatusPage(
            icon_name="emblem-ok-symbolic",
            title=_("Everything Is Up to Date"),
            description=_("No missing items found for the enabled sources."),
            vexpand=True,
        )
        self._empty_page.add_css_class("compact")
        self._stack.add_named(self._empty_page, "empty")
        self._stack.set_visible_child_name("list")
        root.append(self._stack)

        toolbar.set_content(root)
        self.set_child(toolbar)

        GLib.idle_add(self._start_batch_worker)

    def _on_stop_clicked(self, _btn: Gtk.Button) -> None:
        self._cancel_event.set()
        self._stop_btn.set_sensitive(False)
        self._status_lbl.set_label(
            _("Search stopped — you can still apply items found so far.")
        )

    def _set_all_checked(self, state: bool) -> None:
        for item in self._items:
            if item.check is not None:
                item.check.set_active(state)
        self._sync_apply_btn()

    def _sync_apply_btn(self) -> None:
        count = sum(1 for it in self._items if it.check is not None and it.check.get_active())
        self._apply_btn.set_sensitive(count > 0)
        self._apply_btn.set_label(
            _("Apply ({count})").format(count=count) if count > 0 else _("Apply")
        )

    def _append_preview_item(self, item: _BatchPreviewItem) -> bool:
        if self._closed or (self._cancel_event.is_set() and not self._items):
            return False
        self._items.append(item)
        self._sel_bar.set_visible(True)

        row = Gtk.ListBoxRow(activatable=False, selectable=False)
        hbox = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=12,
            margin_top=8,
            margin_bottom=8,
            margin_start=10,
            margin_end=10,
            valign=Gtk.Align.CENTER,
        )

        chk = Gtk.CheckButton(active=True, valign=Gtk.Align.CENTER)
        chk.connect("toggled", lambda _c: self._sync_apply_btn())
        item.check = chk
        hbox.append(chk)

        if self._mode in ("artists", "albums"):
            frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
            frame.add_css_class("artist-avatar" if self._mode == "artists" else "track-row-cover")
            frame.set_size_request(46, 46)
            img = Gtk.Image(pixel_size=46)
            tex = load_square_image_texture(item.image_path, size=92) if item.image_path else None
            if tex is not None:
                img.set_from_paintable(tex)
            else:
                img.set_from_icon_name(
                    "avatar-default-symbolic" if self._mode == "artists" else "folder-music-symbolic"
                )
            frame.append(img)
            hbox.append(frame)

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True, valign=Gtk.Align.CENTER)
        t_lbl = Gtk.Label(
            label=item.title,
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
        )
        t_lbl.add_css_class("heading")
        s_lbl = Gtk.Label(
            label=item.summary,
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=2,
            wrap=True,
            width_chars=1,
        )
        s_lbl.add_css_class("caption")
        s_lbl.add_css_class("dim-label")
        col.append(t_lbl)
        col.append(s_lbl)
        hbox.append(col)

        badge = Gtk.Label(label=item.source, valign=Gtk.Align.CENTER)
        badge.add_css_class("caption")
        badge.add_css_class("lyrics-mode-badge")
        hbox.append(badge)

        row.set_child(hbox)
        self._listbox.append(row)
        self._sync_apply_btn()
        return False

    def _update_progress(self, fraction: float, text: str) -> bool:
        if self._closed:
            return False
        self._progress_bar.set_fraction(max(0.0, min(1.0, fraction)))
        self._status_lbl.set_label(text)
        return False

    def _finish_batch(self, total_scanned: int) -> bool:
        if self._closed:
            return False
        self._stop_btn.set_visible(False)
        self._progress_bar.set_fraction(1.0)
        found = len(self._items)
        if found == 0:
            self._progress_box.set_visible(False)
            if total_scanned == 0:
                self._empty_page.set_title(_("Everything Is Up to Date"))
                self._empty_page.set_description(
                    _("Your library already has all of these details.")
                )
            else:
                self._empty_page.set_title(_("No Matches Found"))
                self._empty_page.set_description(
                    n_(
                        "{count} item checked, no new suggestions.",
                        "{count} items checked, no new suggestions.",
                        total_scanned,
                    ).format(count=total_scanned)
                )
            self._stack.set_visible_child_name("empty")
        else:
            self._status_lbl.set_label(
                n_(
                    "Done — {count} match found. Review and click Apply.",
                    "Done — {count} matches found. Review and click Apply.",
                    found,
                ).format(count=found)
            )
        self._sync_apply_btn()
        return False

    def _start_batch_worker(self) -> bool:
        if self._closed:
            return False
        mode = self._mode
        use_deezer = self._prefs.service_deezer
        use_itunes = self._prefs.service_itunes
        use_mb = self._prefs.service_musicbrainz
        use_wiki = self._prefs.service_wikipedia
        use_bl = self._prefs.service_betterlyrics
        use_unison = self._prefs.service_unison
        use_lrcmux = self._prefs.service_lrcmux
        use_lrclib = self._prefs.service_lrclib
        want_word_upgrade = use_bl or use_unison or use_lrcmux

        # Snapshot library targets on the GTK main thread to avoid cross-thread races
        artist_targets: list[tuple[str, bool, bool]] = []
        album_targets: list[tuple[Album, bool, bool, bool]] = []
        track_targets: list[Track] = []

        if mode == "artists":
            placeholder_names = {
                "various artists",
                "vários artistas",
                "varios artistas",
                "unknown artist",
                "artista desconhecido",
            }
            seen: set[str] = set()
            candidate_artists: list[str] = []
            for alb in self._library.albums:
                art = alb.artist.strip()
                if art and art.casefold() not in placeholder_names and art.casefold() not in seen:
                    seen.add(art.casefold())
                    candidate_artists.append(art)
                for trk in alb.tracks:
                    tart = trk.artist.strip()
                    if tart and tart.casefold() not in placeholder_names and tart.casefold() not in seen:
                        seen.add(tart.casefold())
                        candidate_artists.append(tart)
            for art in candidate_artists:
                prof = self._library.get_artist_profile(art)
                need_photo = use_deezer and not prof["photo_path"]
                need_bio = use_wiki and not prof["description"]
                if need_photo or need_bio:
                    artist_targets.append((art, need_photo, need_bio))
        elif mode == "albums":
            for alb in self._library.albums:
                need_cov = not alb.cover_path
                need_year = alb.year <= 0
                need_genre = not alb.genre.strip()
                if need_cov or need_year or need_genre:
                    album_targets.append((alb, need_cov, need_year, need_genre))
        elif mode == "lyrics":
            track_targets = [
                t
                for t in self._library.tracks
                if (not t.synced_lyrics and not t.plain_lyrics.strip())
                or (want_word_upgrade and not t.has_word_synced_lyrics)
            ]

        def _worker() -> None:
            if mode == "artists":
                total = len(artist_targets)
                for idx, (art, need_photo, need_bio) in enumerate(artist_targets, start=1):
                    if self._cancel_event.is_set():
                        break
                    GLib.idle_add(
                        self._update_progress,
                        (idx - 1) / max(1, total),
                        _("Searching artist {index} of {total}: {name}…").format(
                            index=idx, total=total, name=art
                        ),
                    )
                    hits = search_artist_info(
                        art,
                        use_deezer=need_photo,
                        use_wikipedia=need_bio,
                    )
                    if not hits or hits[0].score < 0.65:
                        continue
                    best = hits[0]
                    photo_local = (
                        download_online_image(best.photo_url)
                        if (need_photo and best.photo_url)
                        else ""
                    )
                    bio_val = best.bio if need_bio else ""
                    if not photo_local and not bio_val:
                        continue
                    parts: list[str] = []
                    if photo_local:
                        parts.append(_("HD Photo"))
                    if bio_val:
                        parts.append(
                            _("Bio: {snippet}…").format(snippet=bio_val[:80].strip())
                        )
                    GLib.idle_add(
                        self._append_preview_item,
                        _BatchPreviewItem(
                            key=art,
                            title=art,
                            summary=" • ".join(parts),
                            source=best.source,
                            image_path=photo_local,
                            payload=(art, photo_local, bio_val),
                        ),
                    )
                GLib.idle_add(self._finish_batch, total)

            elif mode == "albums":
                total = len(album_targets)
                for idx, (alb, need_cov, need_year, need_genre) in enumerate(album_targets, start=1):
                    if self._cancel_event.is_set():
                        break
                    GLib.idle_add(
                        self._update_progress,
                        (idx - 1) / max(1, total),
                        _("Searching album {index} of {total}: {title}…").format(
                            index=idx, total=total, title=alb.title
                        ),
                    )
                    hits = search_album_metadata(
                        alb.title,
                        alb.artist,
                        use_itunes=use_itunes,
                        use_deezer=use_deezer,
                        use_musicbrainz=use_mb,
                    )
                    if not hits or hits[0].score < 0.58:
                        continue
                    best = hits[0]
                    cov_local = (
                        download_online_image(best.cover_url)
                        if (need_cov and best.cover_url)
                        else ""
                    )
                    changes: dict[str, object] = {}
                    parts = []
                    if cov_local:
                        changes["cover_path"] = cov_local
                        parts.append(_("HD Cover"))
                    if need_year and best.year > 0:
                        changes["year"] = best.year
                        parts.append(_("Year: {year}").format(year=best.year))
                    if need_genre and best.genre:
                        changes["genre"] = best.genre
                        parts.append(_("Genre: {genre}").format(genre=best.genre))
                    if best.content_rating and alb.content_rating is None:
                        changes["content_rating"] = best.content_rating
                        parts.append(
                            _("Explicit (E)")
                            if best.content_rating == "explicit"
                            else _("Clean (C)")
                        )
                    if not changes:
                        continue
                    GLib.idle_add(
                        self._append_preview_item,
                        _BatchPreviewItem(
                            key=alb.album_id,
                            title=f"{alb.title} — {alb.artist}",
                            summary=" • ".join(parts),
                            source=best.source,
                            image_path=cov_local or alb.cover_path,
                            payload=(alb, changes),
                        ),
                    )
                GLib.idle_add(self._finish_batch, total)

            elif mode == "lyrics":
                total = len(track_targets)
                for idx, trk in enumerate(track_targets, start=1):
                    if self._cancel_event.is_set():
                        break
                    GLib.idle_add(
                        self._update_progress,
                        (idx - 1) / max(1, total),
                        _("Searching lyrics {index} of {total}: {title}…").format(
                            index=idx, total=total, title=trk.title
                        ),
                    )
                    had_line_sync = bool(trk.synced_lyrics)
                    synced, plain, source_name, is_word, _status = fetch_lyrics_online_detailed(
                        trk,
                        use_betterlyrics=use_bl,
                        use_unison=use_unison,
                        use_lrcmux=use_lrcmux,
                        use_lrclib=use_lrclib and not had_line_sync,
                    )
                    # Never downgrade a track that already has line-synced lyrics
                    if had_line_sync and not is_word:
                        continue
                    raw_text = synced or plain
                    if not raw_text:
                        continue
                    if is_word:
                        kind_label = _("Word-synced")
                    elif synced:
                        kind_label = _("Synced lyrics")
                    else:
                        kind_label = _("Plain lyrics")
                    parsed_s, _parsed_w, parsed_p = parse_lrc_rich(raw_text)
                    first_line = (
                        parsed_s[0][1]
                        if parsed_s
                        else next((ln.strip() for ln in parsed_p.splitlines() if ln.strip()), "")
                    )
                    GLib.idle_add(
                        self._append_preview_item,
                        _BatchPreviewItem(
                            key=trk.track_id,
                            title=f"{trk.title} — {trk.artist}",
                            summary=f"{kind_label} • {first_line[:70]}",
                            source=source_name or _("Online"),
                            image_path="",
                            payload=(trk, raw_text),
                        ),
                    )
                GLib.idle_add(self._finish_batch, total)

        threading.Thread(
            target=_worker,
            name=f"rondino-batch-{mode}",
            daemon=True,
        ).start()
        return False

    def _on_apply_selected(self, _btn: Gtk.Button) -> None:
        self._cancel_event.set()
        chosen = [it for it in self._items if it.check is not None and it.check.get_active()]
        if not chosen:
            self.close()
            return

        write_tags = bool(self._prefs.write_tags_to_files)
        applied = 0

        if self._mode == "artists":
            for it in chosen:
                art, photo_local, bio_val = it.payload  # type: ignore[misc]
                prof = self._library.get_artist_profile(art)
                self._library.update_artist_profile(
                    old_name=art,
                    new_name=art,
                    photo_path=photo_local or prof["photo_path"],
                    description=bio_val or prof["description"],
                )
                applied += 1
            msg = n_("{count} artist updated", "{count} artists updated", applied).format(
                count=applied
            )

        elif self._mode == "albums":
            for it in chosen:
                alb, changes = it.payload  # type: ignore[misc]
                if alb.tracks:
                    self._library.update_tracks_metadata_batch(
                        list(alb.tracks),
                        write_to_file=write_tags,
                        **changes,
                    )
                    applied += 1
            msg = n_("{count} album updated", "{count} albums updated", applied).format(
                count=applied
            )

        else:
            lyrics_updates: list[
                tuple[
                    Track,
                    list[tuple[float, str]],
                    list[list[tuple[float, float, str]]],
                    str,
                ]
            ] = []
            for it in chosen:
                trk, raw_text = it.payload  # type: ignore[misc]
                synced, word_synced, plain = parse_lrc_rich(raw_text)
                lyrics_updates.append((trk, synced, word_synced, plain))
            applied = self._library.update_tracks_lyrics_batch(
                lyrics_updates,
                write_to_file=write_tags,
            )
            msg = n_(
                "Lyrics saved for {count} track",
                "Lyrics saved for {count} tracks",
                applied,
            ).format(count=applied)

        self.close()
        if self._on_toast is not None and applied > 0:
            self._on_toast(msg)


# ======================================================================
# 3. Per-Track Online Lyrics Source Picker (with live multi-line preview)
# ======================================================================


class OnlineLyricsPickerDialog(Adw.Dialog):
    """Query all enabled lyrics sources and let the user preview and pick which one to apply."""

    def __init__(
        self,
        parent: Gtk.Window,
        prefs: PreferencesStore,
        *,
        initial_title: str,
        initial_artist: str,
        initial_album: str = "",
        duration: int = 0,
        on_apply,
    ) -> None:
        super().__init__(
            title=_("Search Lyrics Online"),
            content_width=580,
            content_height=640,
        )
        self._parent = parent
        self._prefs = prefs
        self._initial_album = initial_album
        self._duration = duration
        self._on_apply = on_apply
        self._search_token = 0
        self._candidates: list[LyricsCandidate] = []
        self._selected_index = -1
        self._closed = False

        self.connect("closed", lambda *_a: setattr(self, "_closed", True))

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)

        cancel_btn = Gtk.Button(label=_("Cancel"))
        cancel_btn.connect("clicked", lambda _b: self.close())
        header.pack_start(cancel_btn)

        header.set_title_widget(Adw.WindowTitle(title=_("Search Lyrics Online")))

        self._apply_btn = Gtk.Button(label=_("Apply"), sensitive=False)
        self._apply_btn.add_css_class("suggested-action")
        self._apply_btn.connect("clicked", self._on_apply_clicked)
        header.pack_end(self._apply_btn)
        toolbar.add_top_bar(header)

        root = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=12,
            margin_bottom=16,
            margin_start=16,
            margin_end=16,
            vexpand=True,
        )

        # Editable Title + Artist fields so user can refine remastered/feat queries easily
        query_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._title_entry = Gtk.Entry(
            text=initial_title.strip(),
            placeholder_text=_("Track title"),
            hexpand=True,
        )
        self._title_entry.connect("activate", lambda _e: self._start_search())
        self._artist_entry = Gtk.Entry(
            text=initial_artist.strip(),
            placeholder_text=_("Artist"),
            hexpand=True,
        )
        self._artist_entry.connect("activate", lambda _e: self._start_search())
        self._search_btn = Gtk.Button(label=_("Search"))
        self._search_btn.connect("clicked", lambda _b: self._start_search())

        query_row.append(self._title_entry)
        query_row.append(self._artist_entry)
        query_row.append(self._search_btn)
        root.append(query_row)

        self._stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.CROSSFADE,
            transition_duration=140,
            hhomogeneous=False,
            vhomogeneous=False,
            vexpand=True,
            hexpand=True,
        )

        loading_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            vexpand=True,
        )
        spinner = Adw.Spinner()
        spinner.set_size_request(32, 32)
        loading_lbl = Gtk.Label(label=_("Searching enabled lyrics sources…"))
        loading_lbl.add_css_class("dim-label")
        loading_box.append(spinner)
        loading_box.append(loading_lbl)
        self._stack.add_named(loading_box, "loading")

        self._empty_status = Adw.StatusPage(
            icon_name="rondino-lyrics-symbolic",
            title=_("No Lyrics Found"),
            description=_(
                "Adjust the title or artist above, or check enabled sources in Preferences → Services."
            ),
            vexpand=True,
        )
        self._stack.add_named(self._empty_status, "empty")

        results_pane = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            vexpand=True,
            hexpand=True,
        )

        self._summary_lbl = Gtk.Label(xalign=0.0)
        self._summary_lbl.add_css_class("caption")
        self._summary_lbl.add_css_class("dim-label")
        results_pane.append(self._summary_lbl)

        self._listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self._listbox.add_css_class("boxed-list")
        self._listbox.connect("row-selected", self._on_row_selected)

        list_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            min_content_height=165,
            max_content_height=225,
            propagate_natural_height=True,
            hexpand=True,
        )
        list_scroll.set_child(self._listbox)
        results_pane.append(list_scroll)

        # Live multi-line lyrics preview card
        preview_hdr = Gtk.Label(label=_("Lyrics Preview"), xalign=0.0)
        preview_hdr.add_css_class("caption")
        preview_hdr.add_css_class("dim-label")
        results_pane.append(preview_hdr)

        self._preview_buffer = Gtk.TextBuffer()
        preview_tv = Gtk.TextView(
            buffer=self._preview_buffer,
            editable=False,
            cursor_visible=False,
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            left_margin=14,
            right_margin=14,
            top_margin=12,
            bottom_margin=12,
        )
        preview_tv.add_css_class("lyrics-preview-text")
        preview_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
        )
        preview_scroll.add_css_class("card")
        preview_scroll.add_css_class("lyrics-preview-card")
        preview_scroll.set_child(preview_tv)
        results_pane.append(preview_scroll)

        self._stack.add_named(results_pane, "results")
        root.append(self._stack)

        toolbar.set_content(root)
        self.set_child(toolbar)
        self._start_search()

    def _start_search(self) -> None:
        title = self._title_entry.get_text().strip()
        artist = self._artist_entry.get_text().strip()
        if not title:
            return

        if not self._prefs.has_any_lyrics_service:
            self._empty_status.set_title(_("No Lyrics Sources Enabled"))
            self._empty_status.set_description(
                _("Enable BetterLyrics, Unison, LRCMUX, or LRCLIB in Preferences → Services.")
            )
            self._stack.set_visible_child_name("empty")
            self._apply_btn.set_sensitive(False)
            return

        self._search_token += 1
        token = self._search_token
        self._candidates = []
        self._selected_index = -1
        self._apply_btn.set_sensitive(False)
        self._search_btn.set_sensitive(False)
        self._stack.set_visible_child_name("loading")

        use_bl = self._prefs.service_betterlyrics
        use_unison = self._prefs.service_unison
        use_lrcmux = self._prefs.service_lrcmux
        use_lrclib = self._prefs.service_lrclib
        query_trk = Track(
            track_id="lyrics-query",
            title=title,
            artist=artist,
            album=self._initial_album,
            album_id="",
            duration=self._duration,
        )

        def _worker() -> None:
            results = search_lyrics_online_candidates(
                query_trk,
                use_betterlyrics=use_bl,
                use_unison=use_unison,
                use_lrcmux=use_lrcmux,
                use_lrclib=use_lrclib,
            )
            GLib.idle_add(self._on_results_ready, token, results)

        threading.Thread(
            target=_worker,
            name="rondino-lyrics-picker",
            daemon=True,
        ).start()

    def _on_results_ready(self, token: int, results: list[LyricsCandidate]) -> bool:
        if self._closed or token != self._search_token:
            return False
        self._search_btn.set_sensitive(True)
        self._candidates = results

        child = self._listbox.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._listbox.remove(child)
            child = nxt

        if not results:
            self._empty_status.set_title(_("No Lyrics Found"))
            self._empty_status.set_description(
                _("Try removing tags like “(Remastered)” or “(feat. …)” and search again.")
            )
            self._stack.set_visible_child_name("empty")
            return False

        n = len(results)
        self._summary_lbl.set_label(
            n_(
                "{count} option found — select a source below:",
                "{count} options found — select a source below:",
                n,
            ).format(count=n)
        )

        for idx, cand in enumerate(results):
            row = Gtk.ListBoxRow()
            row._cand_index = idx  # type: ignore[attr-defined]

            box = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=10,
                margin_top=9,
                margin_bottom=9,
                margin_start=12,
                margin_end=12,
            )

            text_col = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL,
                spacing=2,
                hexpand=True,
                valign=Gtk.Align.CENTER,
            )
            title_lbl = Gtk.Label(
                label=cand.title,
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                lines=1,
                width_chars=1,
            )
            title_lbl.add_css_class("heading")
            sub_parts = [p for p in (cand.artist, cand.album) if p]
            sub_parts.append(
                n_("{count} line", "{count} lines", cand.line_count).format(
                    count=cand.line_count
                )
            )
            sub_lbl = Gtk.Label(
                label=" • ".join(sub_parts),
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                lines=1,
                width_chars=1,
            )
            sub_lbl.add_css_class("caption")
            sub_lbl.add_css_class("dim-label")
            text_col.append(title_lbl)
            text_col.append(sub_lbl)
            box.append(text_col)

            badges = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=6,
                valign=Gtk.Align.CENTER,
            )
            type_lbl = Gtk.Label(label=cand.sync_label)
            type_lbl.add_css_class("lyrics-type-pill")
            if cand.is_word_synced:
                type_lbl.add_css_class("is-word-synced")
            badges.append(type_lbl)

            src_lbl = Gtk.Label(label=cand.source)
            src_lbl.add_css_class("online-source-pill")
            badges.append(src_lbl)
            box.append(badges)

            row.set_child(box)
            self._listbox.append(row)

        first = self._listbox.get_row_at_index(0)
        if first is not None:
            self._listbox.select_row(first)
        self._stack.set_visible_child_name("results")
        return False

    def _on_row_selected(
        self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow | None
    ) -> None:
        if row is None:
            self._selected_index = -1
            self._apply_btn.set_sensitive(False)
            self._preview_buffer.set_text("")
            return
        idx = getattr(row, "_cand_index", -1)
        if 0 <= idx < len(self._candidates):
            self._selected_index = idx
            self._apply_btn.set_sensitive(True)
            cand = self._candidates[idx]
            self._preview_buffer.set_text(cand.preview_text)

    def _on_apply_clicked(self, _btn: Gtk.Button) -> None:
        if not (0 <= self._selected_index < len(self._candidates)):
            return
        cand = self._candidates[self._selected_index]
        self.close()
        self._on_apply(cand)
