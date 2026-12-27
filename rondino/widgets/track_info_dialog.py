"""iTunes 'Get Info' inspired Track Metadata, Cover History & Lyrics Editor (Libadwaita)."""

from __future__ import annotations

import threading

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("GObject", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from rondino.artwork import get_playlist_cover_texture, load_square_image_texture
from rondino.library import LibraryManager
from rondino.lrclib import fetch_lyrics_online
from rondino.models import Track, format_duration
from rondino.online_metadata import TrackMetadataCandidate
from rondino.scanner import cache_cover_file, format_lrc_rich, parse_lrc_rich
from rondino.smart_playlists import parse_duration_value
from rondino.widgets.context_menu import popup_context_menu
from rondino.widgets.online_metadata_dialog import OnlineCandidatePickerDialog


def format_lyrics_for_editor(track: Track) -> str:
    """Serialize synced / word-synced lyrics to (Enhanced) LRC format or return plain lyrics."""
    if track.synced_lyrics:
        return format_lrc_rich(track.synced_lyrics, track.word_synced_lyrics)
    return track.plain_lyrics.strip()


def parse_lyrics_from_editor(
    raw_text: str,
) -> tuple[list[tuple[float, str]], list[list[tuple[float, float, str]]], str]:
    """Parse editor text into (synced_lyrics, word_synced_lyrics, plain_lyrics)."""
    return parse_lrc_rich(raw_text)


def _format_play_count(count: int) -> str:
    if count <= 0:
        return "Nenhuma vez"
    if count == 1:
        return "1 vez"
    return f"{count} vezes"


class TrackInfoDialog(Adw.Dialog):
    """Editable track details, cover history, and lyrics dialog (iTunes Get Info in Libadwaita)."""

    def __init__(
        self,
        parent: Gtk.Window,
        track: Track,
        library: LibraryManager,
        on_saved=None,
        write_tags_default: bool = True,
    ) -> None:
        super().__init__(
            title="Informações da Faixa",
            content_width=580,
            content_height=660,
        )
        self._parent = parent
        self._prefs = getattr(parent, "_prefs", None)
        self._track = track
        self._library = library
        self._on_saved = on_saved
        self._write_tags_default = bool(write_tags_default)
        self._rating_value: int = max(0, min(5, int(track.rating)))
        self._star_buttons: list[Gtk.Button] = []
        self._reset_saved_pos: bool = False
        self._closed: bool = False
        self.connect("closed", lambda *_a: setattr(self, "_closed", True))

        self._cover_path: str = track.cover_path
        self._history_paths: list[str] = list(library.get_cover_history(track))
        self._history_buttons: dict[str, Gtk.Button] = {}
        self._context_history_path: str = ""

        # Right-click action for deleting an item from cover history
        self._hist_actions = Gio.SimpleActionGroup()
        del_hist_act = Gio.SimpleAction.new("delete", None)
        del_hist_act.connect("activate", self._on_delete_history_cover)
        self._hist_actions.add_action(del_hist_act)

        toolbar = Adw.ToolbarView()

        # HeaderBar with Cancel | GNOME pill ToggleGroup (Detalhes / Letra / Opções) | Salvar
        header = Adw.HeaderBar(
            show_start_title_buttons=False,
            show_end_title_buttons=False,
        )
        cancel_btn = Gtk.Button(label="Cancelar")
        cancel_btn.connect("clicked", lambda _b: self.close())
        header.pack_start(cancel_btn)

        self._view_stack = Adw.ViewStack()
        self._tab_toggle = Adw.ToggleGroup(homogeneous=True)
        self._tab_toggle.add_css_class("round")
        for name, lbl in (("details", "Detalhes"), ("lyrics", "Letra"), ("options", "Opções")):
            self._tab_toggle.add(Adw.Toggle(name=name, label=lbl))
        header.set_title_widget(self._tab_toggle)

        self._save_btn = Gtk.Button(label="Salvar")
        self._save_btn.add_css_class("suggested-action")
        self._save_btn.connect("clicked", self._on_save_clicked)
        header.pack_end(self._save_btn)

        toolbar.add_top_bar(header)

        # Page 1: Detalhes (Capa + Histórico + Metadados editáveis)
        self._view_stack.add_named(self._build_details_page(), "details")

        # Page 2: Letra (LRC sincronizada ou texto comum)
        self._view_stack.add_named(self._build_lyrics_page(), "lyrics")

        # Page 3: Opções de reprodução (estilo iTunes)
        self._view_stack.add_named(self._build_options_page(), "options")

        self._tab_toggle.bind_property(
            "active-name",
            self._view_stack,
            "visible-child-name",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )
        self._tab_toggle.set_active_name("details")

        toolbar.set_content(self._view_stack)
        self.set_child(toolbar)

        self._rebuild_history_strip()
        self._refresh_cover_preview()
        self._update_save_sensitivity()

    def _build_details_page(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
        )
        clamp = Adw.Clamp(
            maximum_size=440,
            margin_top=16,
            margin_bottom=20,
            margin_start=16,
            margin_end=16,
        )
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)

        # --- Cover art & Cover History section (no generic Rondino presets) ---
        cover_section = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            halign=Gtk.Align.CENTER,
        )
        cover_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, halign=Gtk.Align.CENTER)
        cover_frame.add_css_class("detail-cover-frame")
        cover_frame.set_size_request(112, 112)
        self._preview_img = Gtk.Image(pixel_size=112)
        cover_frame.append(self._preview_img)
        cover_section.append(cover_frame)

        btn_row = Adw.WrapBox(
            child_spacing=8,
            line_spacing=6,
            align=0.5,
            halign=Gtk.Align.CENTER,
        )
        pick_btn = Gtk.Button()
        pick_btn.add_css_class("pill")
        pick_btn.set_child(
            Adw.ButtonContent(icon_name="insert-image-symbolic", label="Alterar Capa…")
        )
        pick_btn.connect("clicked", self._on_choose_image)
        btn_row.append(pick_btn)

        self._remove_cover_btn = Gtk.Button(label="Remover Capa")
        self._remove_cover_btn.add_css_class("pill")
        self._remove_cover_btn.connect("clicked", self._on_remove_cover)
        btn_row.append(self._remove_cover_btn)

        has_meta_svc = bool(getattr(self._prefs, "has_any_metadata_service", True))
        self._search_online_btn = Gtk.Button(
            tooltip_text="Buscar capa e metadados nas fontes online ativas",
            visible=has_meta_svc,
        )
        self._search_online_btn.add_css_class("pill")
        self._search_online_btn.set_child(
            Adw.ButtonContent(icon_name="edit-find-symbolic", label="Buscar online")
        )
        self._search_online_btn.connect("clicked", self._on_search_metadata_online)
        btn_row.append(self._search_online_btn)
        cover_section.append(btn_row)

        # Cover history container (populated dynamically; right-click to delete)
        self._history_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            halign=Gtk.Align.CENTER,
            margin_top=4,
            visible=False,
        )
        hist_lbl = Gtk.Label(
            label="Histórico de Capas (clique direito para excluir)",
            xalign=0.5,
        )
        hist_lbl.add_css_class("caption")
        hist_lbl.add_css_class("dim-label")
        self._history_box.append(hist_lbl)

        self._history_flow = Gtk.FlowBox(
            homogeneous=True,
            min_children_per_line=1,
            max_children_per_line=6,
            column_spacing=6,
            row_spacing=6,
            selection_mode=Gtk.SelectionMode.NONE,
            halign=Gtk.Align.CENTER,
        )
        self._history_box.append(self._history_flow)
        cover_section.append(self._history_box)
        body.append(cover_section)

        # --- Editable Metadata PreferencesGroup ---
        meta_group = Adw.PreferencesGroup(title="Metadados")

        self._title_row = Adw.EntryRow(title="Título", text=self._track.title)
        self._title_row.connect("changed", lambda _r: self._update_save_sensitivity())
        meta_group.add(self._title_row)

        self._artist_row = Adw.EntryRow(title="Artista", text=self._track.artist)
        self._artist_row.connect("changed", lambda _r: self._update_save_sensitivity())
        meta_group.add(self._artist_row)

        self._album_artist_row = Adw.EntryRow(
            title="Artista do Álbum", text=self._track.album_artist
        )
        meta_group.add(self._album_artist_row)

        self._album_row = Adw.EntryRow(title="Álbum", text=self._track.album)
        meta_group.add(self._album_row)

        self._composer_row = Adw.EntryRow(title="Compositor", text=self._track.composer)
        meta_group.add(self._composer_row)

        self._genre_row = Adw.EntryRow(title="Gênero", text=self._track.genre)
        meta_group.add(self._genre_row)

        self._year_row = Adw.SpinRow.new_with_range(0, 2099, 1)
        self._year_row.set_title("Ano")
        self._year_row.set_value(float(max(0, self._track.year)))
        meta_group.add(self._year_row)

        self._track_num_row = Adw.SpinRow.new_with_range(1, 999, 1)
        self._track_num_row.set_title("Número da Faixa")
        self._track_num_row.set_value(float(max(1, self._track.track_number)))
        meta_group.add(self._track_num_row)

        self._disc_num_row = Adw.SpinRow.new_with_range(1, 99, 1)
        self._disc_num_row.set_title("Número do Disco")
        self._disc_num_row.set_value(float(max(1, self._track.disc_number)))
        meta_group.add(self._disc_num_row)

        self._compilation_row = Adw.SwitchRow(
            title="Coletânea",
            subtitle="Agrupa faixas de vários artistas sob o mesmo álbum",
            active=bool(self._track.is_compilation),
        )
        meta_group.add(self._compilation_row)

        rating_model = Gtk.StringList.new(["Nenhuma", "Explícito (E)", "Limpo (C)"])
        self._content_rating_row = Adw.ComboRow(
            title="Classificação de Conteúdo",
            model=rating_model,
        )
        rating_idx = (
            1
            if self._track.content_rating == "explicit"
            else (2 if self._track.content_rating == "clean" else 0)
        )
        self._content_rating_row.set_selected(rating_idx)
        meta_group.add(self._content_rating_row)

        # Star rating selector (0..5 stars)
        rating_row = Adw.ActionRow(title="Avaliação")
        stars_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=2,
            valign=Gtk.Align.CENTER,
        )
        self._star_buttons = []
        for idx in range(1, 6):
            sbtn = Gtk.Button(
                icon_name="non-starred-symbolic",
                tooltip_text=f"{idx} {'estrela' if idx == 1 else 'estrelas'}",
                valign=Gtk.Align.CENTER,
            )
            sbtn.add_css_class("flat")
            sbtn.add_css_class("circular")
            sbtn.add_css_class("rating-star-btn")
            sbtn.connect("clicked", self._on_star_clicked, idx)
            stars_box.append(sbtn)
            self._star_buttons.append(sbtn)
        self._sync_star_buttons()
        rating_row.add_suffix(stars_box)
        meta_group.add(rating_row)

        dur_row = Adw.ActionRow(title="Duração", subtitle=self._track.duration_str)
        dur_row.add_css_class("property")
        meta_group.add(dur_row)

        if self._track.quality_detail_str:
            qual_row = Adw.ActionRow(
                title="Qualidade do Áudio",
                subtitle=self._track.quality_detail_str,
            )
            qual_row.add_css_class("property")
            meta_group.add(qual_row)

        plays_row = Adw.ActionRow(
            title="Reproduções",
            subtitle=_format_play_count(self._track.play_count),
        )
        plays_row.add_css_class("property")
        meta_group.add(plays_row)

        skips_row = Adw.ActionRow(
            title="Pulos",
            subtitle=_format_play_count(self._track.skip_count),
        )
        skips_row.add_css_class("property")
        meta_group.add(skips_row)

        body.append(meta_group)

        # Cover & real file tag write options
        cover_opt_group = Adw.PreferencesGroup()
        self._apply_album_cover_row = Adw.SwitchRow(
            title="Aplicar capa a todo o álbum",
            subtitle="Atualiza a capa deste álbum e das demais faixas dele",
            active=True,
        )
        cover_opt_group.add(self._apply_album_cover_row)

        self._write_tags_row = Adw.SwitchRow(
            title="Gravar alterações no arquivo de áudio",
            subtitle="Atualiza as tags reais no disco (sem perda de qualidade)",
            active=self._write_tags_default and bool(self._track.uri),
            sensitive=bool(self._track.uri),
        )
        cover_opt_group.add(self._write_tags_row)
        body.append(cover_opt_group)

        clamp.set_child(body)
        scroll.set_child(clamp)
        return scroll

    def _build_lyrics_page(self) -> Gtk.Widget:
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            margin_top=14,
            margin_bottom=16,
            margin_start=16,
            margin_end=16,
            vexpand=True,
        )

        hint = Gtk.Label(
            label=(
                "Cole texto simples, LRC sincronizado ([00:12.50] verso), LRC palavra por palavra "
                "(<00:12.50>palavra) ou TTML."
            ),
            xalign=0.0,
            wrap=True,
        )
        hint.add_css_class("caption")
        hint.add_css_class("dim-label")
        box.append(hint)

        card_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, vexpand=True, hexpand=True)
        card_frame.add_css_class("card")

        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
        )
        self._lyrics_view = Gtk.TextView(
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            top_margin=12,
            bottom_margin=12,
            left_margin=14,
            right_margin=14,
            monospace=False,
        )
        self._lyrics_view.add_css_class("lyrics-editor-text")
        self._lyrics_buffer = self._lyrics_view.get_buffer()
        self._lyrics_buffer.set_text(format_lyrics_for_editor(self._track))

        scroll.set_child(self._lyrics_view)
        card_frame.append(scroll)
        box.append(card_frame)

        lyrics_actions = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            hexpand=True,
        )

        has_lyrics_svc = bool(getattr(self._prefs, "has_any_lyrics_service", True))
        self._fetch_lyrics_btn = Gtk.Button(
            tooltip_text="Buscar letra sincronizada ou palavra por palavra nas fontes online ativas",
            valign=Gtk.Align.CENTER,
            visible=has_lyrics_svc,
        )
        self._fetch_lyrics_btn.set_child(
            Adw.ButtonContent(icon_name="edit-find-symbolic", label="Buscar letra online")
        )
        self._fetch_lyrics_btn.connect("clicked", self._on_fetch_lyrics_online)
        lyrics_actions.append(self._fetch_lyrics_btn)

        self._lyrics_status_lbl = Gtk.Label(
            label="",
            xalign=0.0,
            hexpand=True,
            visible=False,
        )
        self._lyrics_status_lbl.add_css_class("caption")
        self._lyrics_status_lbl.add_css_class("dim-label")
        lyrics_actions.append(self._lyrics_status_lbl)

        clear_btn = Gtk.Button(label="Limpar Letra", halign=Gtk.Align.END)
        clear_btn.add_css_class("flat")
        clear_btn.connect("clicked", lambda _b: self._lyrics_buffer.set_text(""))
        lyrics_actions.append(clear_btn)
        box.append(lyrics_actions)

        return box

    def _on_search_metadata_online(self, _btn: Gtk.Button) -> None:
        if self._prefs is None:
            return
        dlg = OnlineCandidatePickerDialog(
            parent=self._parent,
            prefs=self._prefs,
            mode="track",
            initial_title=self._title_row.get_text().strip() or self._track.title,
            initial_artist=self._artist_row.get_text().strip() or self._track.artist,
            initial_album=self._album_row.get_text().strip() or self._track.album,
            on_apply=self._on_online_metadata_applied,
        )
        dlg.present(self)

    def _on_online_metadata_applied(
        self, cand: TrackMetadataCandidate, local_cover: str, fields: set[str]
    ) -> None:
        if "cover" in fields and local_cover:
            cached = cache_cover_file(local_cover)
            self._cover_path = cached or local_cover
            if self._cover_path and self._cover_path not in self._history_paths:
                self._history_paths.insert(0, self._cover_path)
            self._rebuild_history_strip()
            self._refresh_cover_preview()
        if "names" in fields:
            if cand.title:
                self._title_row.set_text(cand.title)
            if cand.artist:
                self._artist_row.set_text(cand.artist)
            if cand.album_artist:
                self._album_artist_row.set_text(cand.album_artist)
            if cand.album:
                self._album_row.set_text(cand.album)
            if cand.composer:
                self._composer_row.set_text(cand.composer)
        if "genre_year" in fields:
            if cand.genre:
                self._genre_row.set_text(cand.genre)
            if cand.year > 0:
                self._year_row.set_value(float(cand.year))
        if "track_num" in fields:
            if cand.track_number > 0:
                self._track_num_row.set_value(float(cand.track_number))
            if cand.disc_number > 0:
                self._disc_num_row.set_value(float(cand.disc_number))
        if "rating" in fields and cand.content_rating in ("explicit", "clean"):
            self._content_rating_row.set_selected(
                1 if cand.content_rating == "explicit" else 2
            )
        self._update_save_sensitivity()

    def _on_fetch_lyrics_online(self, _btn: Gtk.Button) -> None:
        self._fetch_lyrics_btn.set_sensitive(False)
        self._lyrics_status_lbl.set_label("Buscando letra nas fontes online…")
        self._lyrics_status_lbl.set_visible(True)

        use_bl = bool(getattr(self._prefs, "service_betterlyrics", True))
        use_unison = bool(getattr(self._prefs, "service_unison", True))
        use_lrcmux = bool(getattr(self._prefs, "service_lrcmux", True))
        use_lrclib = bool(getattr(self._prefs, "service_lrclib", True))

        query_track = Track(
            track_id=self._track.track_id,
            title=self._title_row.get_text().strip() or self._track.title,
            artist=self._artist_row.get_text().strip() or self._track.artist,
            album=self._album_row.get_text().strip() or self._track.album,
            album_id=self._track.album_id,
            duration=self._track.duration,
        )

        def _worker() -> None:
            synced, plain, status = fetch_lyrics_online(
                query_track,
                use_betterlyrics=use_bl,
                use_unison=use_unison,
                use_lrcmux=use_lrcmux,
                use_lrclib=use_lrclib,
            )
            GLib.idle_add(self._on_lyrics_fetched, synced, plain, status)

        threading.Thread(
            target=_worker,
            name="rondino-lrclib-fetch",
            daemon=True,
        ).start()

    def _on_lyrics_fetched(self, synced: str, plain: str, status: str) -> bool:
        if self._closed:
            return False
        self._fetch_lyrics_btn.set_sensitive(True)
        self._lyrics_status_lbl.set_label(status)
        self._lyrics_status_lbl.set_visible(True)
        if synced:
            self._lyrics_buffer.set_text(synced)
        elif plain:
            self._lyrics_buffer.set_text(plain)
        return False

    def _build_options_page(self) -> Gtk.Widget:
        """Build iTunes-style per-track playback options tab."""
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
        )
        clamp = Adw.Clamp(
            maximum_size=440,
            margin_top=16,
            margin_bottom=20,
            margin_start=16,
            margin_end=16,
        )
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)

        trim_group = Adw.PreferencesGroup(
            title="Trecho de Reprodução",
            description=(
                "Defina um horário de início e/ou fim (formato M:SS) para pular "
                "introduções longas ou silêncios finais."
            ),
        )

        self._start_enable_row = Adw.SwitchRow(
            title="Definir horário de início",
            active=self._track.start_time > 0.0,
        )
        self._start_entry_row = Adw.EntryRow(
            title="Iniciar em (M:SS)",
            text=format_duration(self._track.start_time) if self._track.start_time > 0 else "0:00",
            sensitive=self._track.start_time > 0.0,
        )
        self._start_enable_row.connect(
            "notify::active",
            lambda r, _p: self._start_entry_row.set_sensitive(bool(r.get_active())),
        )
        trim_group.add(self._start_enable_row)
        trim_group.add(self._start_entry_row)

        self._end_enable_row = Adw.SwitchRow(
            title="Definir horário de fim",
            active=self._track.end_time > 0.0,
        )
        default_end = (
            format_duration(self._track.end_time)
            if self._track.end_time > 0
            else self._track.duration_str
        )
        self._end_entry_row = Adw.EntryRow(
            title="Terminar em (M:SS)",
            text=default_end,
            sensitive=self._track.end_time > 0.0,
        )
        self._end_enable_row.connect(
            "notify::active",
            lambda r, _p: self._end_entry_row.set_sensitive(bool(r.get_active())),
        )
        trim_group.add(self._end_enable_row)
        trim_group.add(self._end_entry_row)
        body.append(trim_group)

        behavior_group = Adw.PreferencesGroup(title="Comportamento na Reprodução")

        self._remember_pos_row = Adw.SwitchRow(
            title="Lembrar posição de reprodução",
            subtitle="Retoma de onde você parou (ótimo para podcasts, shows e audiolivros)",
            active=bool(self._track.remember_position),
        )
        behavior_group.add(self._remember_pos_row)

        if self._track.saved_position > 1.0:
            self._saved_pos_row = Adw.ActionRow(
                title="Posição salva atualmente",
                subtitle=format_duration(self._track.saved_position),
            )
            reset_pos_btn = Gtk.Button(label="Zerar", valign=Gtk.Align.CENTER)
            reset_pos_btn.add_css_class("flat")
            reset_pos_btn.connect("clicked", self._on_reset_saved_pos_clicked)
            self._saved_pos_row.add_suffix(reset_pos_btn)
            behavior_group.add(self._saved_pos_row)

        self._skip_shuffle_row = Adw.SwitchRow(
            title="Pular ao reproduzir no aleatório",
            subtitle="Ignora esta faixa automaticamente quando o modo Aleatório estiver ativo",
            active=bool(self._track.skip_when_shuffling),
        )
        behavior_group.add(self._skip_shuffle_row)
        body.append(behavior_group)

        clamp.set_child(body)
        scroll.set_child(clamp)
        return scroll

    def _on_star_clicked(self, _btn: Gtk.Button, star_num: int) -> None:
        self._rating_value = 0 if self._rating_value == star_num else star_num
        self._sync_star_buttons()

    def _sync_star_buttons(self) -> None:
        for idx, btn in enumerate(self._star_buttons, start=1):
            filled = idx <= self._rating_value
            btn.set_icon_name("starred-symbolic" if filled else "non-starred-symbolic")
            if filled:
                btn.add_css_class("is-starred")
            else:
                btn.remove_css_class("is-starred")

    def _on_reset_saved_pos_clicked(self, btn: Gtk.Button) -> None:
        self._reset_saved_pos = True
        btn.set_sensitive(False)
        if hasattr(self, "_saved_pos_row"):
            self._saved_pos_row.set_subtitle("Será zerada ao salvar")

    # ------------------------------------------------------------------
    # Cover preview & Cover History strip
    # ------------------------------------------------------------------

    def _rebuild_history_strip(self) -> None:
        child = self._history_flow.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._history_flow.remove(child)
            child = nxt
        self._history_buttons.clear()

        valid_paths: list[str] = []
        for path in self._history_paths:
            tex = load_square_image_texture(path, size=88)
            if tex is None:
                continue
            valid_paths.append(path)

            btn = Gtk.Button(tooltip_text="Clique para usar • Botão direito para excluir")
            btn.add_css_class("flat")
            btn.add_css_class("cover-swatch-btn")

            frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN)
            frame.add_css_class("cover-swatch-frame")
            frame.set_size_request(44, 44)
            img = Gtk.Image(pixel_size=44)
            img.set_from_paintable(tex)
            frame.append(img)
            btn.set_child(frame)
            btn.connect("clicked", self._on_history_cover_clicked, path)

            rclick = Gtk.GestureClick.new()
            rclick.set_button(Gdk.BUTTON_SECONDARY)
            rclick.connect("pressed", self._on_history_right_click, btn, path)
            btn.add_controller(rclick)

            self._history_buttons[path] = btn
            self._history_flow.append(btn)

        self._history_paths = valid_paths
        self._history_box.set_visible(bool(valid_paths))
        self._sync_history_selection()

    def _sync_history_selection(self) -> None:
        for path, btn in self._history_buttons.items():
            if self._cover_path and path == self._cover_path:
                btn.add_css_class("selected-swatch")
            else:
                btn.remove_css_class("selected-swatch")

    def _refresh_cover_preview(self) -> None:
        fallback_id = "no-cover" if not self._cover_path else (self._track.album_id or "no-cover")
        tex = get_playlist_cover_texture(fallback_id, self._cover_path, size=224)
        self._preview_img.set_from_paintable(tex)
        self._remove_cover_btn.set_visible(bool(self._cover_path))
        self._sync_history_selection()

    def _on_history_cover_clicked(self, _btn: Gtk.Button, path: str) -> None:
        self._cover_path = path
        self._refresh_cover_preview()

    def _on_history_right_click(
        self,
        _gesture: Gtk.GestureClick,
        _n_press: int,
        x: float,
        y: float,
        btn: Gtk.Widget,
        path: str,
    ) -> None:
        self._context_history_path = path
        menu = Gio.Menu()
        menu.append("Excluir do Histórico", "cover-hist.delete")
        popup_context_menu(
            anchor_widget=btn,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={"cover-hist": self._hist_actions},
        )

    def _on_delete_history_cover(self, *_args: object) -> None:
        target = self._context_history_path
        if not target:
            return
        self._library.remove_cover_from_history(self._track, target)
        self._history_paths = [p for p in self._history_paths if p != target]
        if self._cover_path == target:
            self._cover_path = ""
        self._rebuild_history_strip()
        self._refresh_cover_preview()

    def _update_save_sensitivity(self) -> None:
        valid = bool(self._title_row.get_text().strip()) and bool(
            self._artist_row.get_text().strip()
        )
        self._save_btn.set_sensitive(valid)

    def _on_remove_cover(self, _btn: Gtk.Button) -> None:
        self._cover_path = ""
        self._refresh_cover_preview()

    def _on_choose_image(self, _btn: Gtk.Button) -> None:
        file_dialog = Gtk.FileDialog(title="Escolher Capa do Álbum")
        img_filter = Gtk.FileFilter()
        img_filter.set_name("Imagens (PNG, JPEG, WebP, SVG)")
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
            cached = cache_cover_file(path) or path
            self._cover_path = cached
            if cached not in self._history_paths:
                self._history_paths.insert(0, cached)
                self._rebuild_history_strip()
            self._refresh_cover_preview()

    def _on_save_clicked(self, _btn: Gtk.Button) -> None:
        title = self._title_row.get_text().strip()
        artist = self._artist_row.get_text().strip()
        if not title or not artist:
            return
        album_artist = self._album_artist_row.get_text().strip()
        album = self._album_row.get_text().strip() or self._track.album
        composer = self._composer_row.get_text().strip()
        genre = self._genre_row.get_text().strip()
        year = int(self._year_row.get_value())
        track_num = int(self._track_num_row.get_value())
        disc_num = int(self._disc_num_row.get_value())
        is_comp = bool(self._compilation_row.get_active())
        sel_rating = int(self._content_rating_row.get_selected())
        content_rating = (
            "explicit" if sel_rating == 1 else ("clean" if sel_rating == 2 else None)
        )

        start_it, end_it = self._lyrics_buffer.get_bounds()
        raw_lyrics = self._lyrics_buffer.get_text(start_it, end_it, False)
        synced, word_synced, plain = parse_lyrics_from_editor(raw_lyrics)

        start_time = 0.0
        if self._start_enable_row.get_active():
            parsed_start = parse_duration_value(self._start_entry_row.get_text())
            if parsed_start is not None:
                start_time = float(max(0, parsed_start))

        end_time = 0.0
        if self._end_enable_row.get_active():
            parsed_end = parse_duration_value(self._end_entry_row.get_text())
            if parsed_end is not None and parsed_end > start_time:
                end_time = float(parsed_end)

        remember_pos = bool(self._remember_pos_row.get_active())
        skip_shuf = bool(self._skip_shuffle_row.get_active())
        write_to_file = bool(self._write_tags_row.get_active())

        def _on_tags_written(ok: bool, msg: str) -> None:
            if not ok and hasattr(self._parent, "show_toast"):
                self._parent.show_toast(f"Aviso ao gravar tags: {msg}")  # type: ignore[attr-defined]

        self._library.update_track_metadata(
            track=self._track,
            title=title,
            artist=artist,
            album_artist=album_artist,
            album_title=album,
            composer=composer,
            genre=genre,
            year=year,
            track_number=track_num,
            disc_number=disc_num,
            is_compilation=is_comp,
            content_rating=content_rating,
            rating=self._rating_value,
            start_time=start_time,
            end_time=end_time,
            remember_position=remember_pos,
            skip_when_shuffling=skip_shuf,
            reset_saved_position=self._reset_saved_pos,
            cover_path=self._cover_path,
            synced_lyrics=synced,
            word_synced_lyrics=word_synced,
            plain_lyrics=plain,
            apply_cover_to_album=self._apply_album_cover_row.get_active(),
            write_to_file=write_to_file,
            on_tags_written=_on_tags_written,
        )
        if self._on_saved is not None:
            self._on_saved(self._track)
        self.close()
