"""Native Libadwaita Preferences Dialog (Configurações): Biblioteca & Áudio."""

from __future__ import annotations

from pathlib import Path

import unicodedata

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GObject", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GObject, Gtk

from rondino.audio_effects import (
    CROSSFADE_MAX_SECONDS,
    CROSSFADE_MIN_SECONDS,
    EQ_BAND_FREQUENCIES,
    EQ_BAND_SHORT_LABELS,
    EQ_MAX_DB,
    EQ_MIN_DB,
    EQ_PRESETS,
    REPLAYGAIN_MODES,
    SLEEP_TIMER_OPTIONS,
    detect_matching_preset,
    get_preset_bands,
)
from rondino.library import LibraryManager
from rondino.models import format_duration
from rondino.player import PlayerController
from rondino.preferences import DEFAULT_LIBRARY_ORDER, STARTUP_VIEW_OPTIONS, PreferencesStore
from rondino.scanner import get_music_directory, get_rondino_library_dir
from rondino.widgets.online_metadata_dialog import BatchOnlineMetadataDialog
from rondino.widgets.sidebar import LIBRARY_ITEMS_META


def _format_folder_subtitle(folder_path: str) -> str:
    """Shorten home directory prefix to '~' for clean GNOME HIG display."""
    home = str(Path.home())
    if folder_path == home:
        return "~"
    if folder_path.startswith(home + "/"):
        return "~" + folder_path[len(home) :]
    return folder_path


def _format_db(val: float) -> str:
    if abs(val) < 0.05:
        return "0"
    if abs(val - round(val)) < 0.05:
        return f"{int(round(val)):+d}"
    return f"{val:+.1f}"


def _normalize_search_text(text: str) -> str:
    return "".join(
        ch
        for ch in unicodedata.normalize("NFD", text.casefold())
        if not unicodedata.combining(ch)
    )


class PreferencesDialog(Adw.Dialog):
    """Libadwaita Preferences Dialog with Search + pill ToggleGroup (Biblioteca | Áudio)."""

    def __init__(
        self,
        parent: Gtk.Window,
        prefs: PreferencesStore,
        on_folders_changed,
        on_show_track_covers_changed=None,
        player: PlayerController | None = None,
        library: LibraryManager | None = None,
        on_open_maintenance=None,
        on_sidebar_changed=None,
        on_visual_prefs_changed=None,
        on_toast=None,
    ) -> None:
        super().__init__(
            title="Configurações",
            content_width=640,
            content_height=660,
        )
        self._parent = parent
        self._prefs = prefs
        self._player = player
        self._library = library
        self._on_folders_changed = on_folders_changed
        self._on_show_track_covers_changed = on_show_track_covers_changed
        self._on_open_maintenance = on_open_maintenance
        self._on_sidebar_changed = on_sidebar_changed
        self._on_visual_prefs_changed = on_visual_prefs_changed
        self._on_toast = on_toast
        self._rows: list[Gtk.Widget] = []
        self._sidebar_item_switches: dict[str, Adw.SwitchRow] = {}
        self._search_entries: list[tuple[Gtk.Widget, Adw.PreferencesGroup, str, str]] = []
        self._search_groups: list[tuple[Adw.PreferencesGroup, str]] = []
        self._syncing_sidebar_ui: bool = False
        self._syncing_eq_ui: bool = False
        self._syncing_sleep_ui: bool = False
        self._sleep_signal_id: int = 0
        self._built_pages: set[str] = {"library"}
        self._page_bins: dict[str, Adw.Bin] = {}
        self._sidebar_rows_built: bool = False
        self._sleep_status_row: Adw.ActionRow | None = None

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()

        self._search_toggle = Gtk.ToggleButton(
            icon_name="edit-find-symbolic",
            tooltip_text="Pesquisar configurações (Ctrl+F)",
        )
        header.pack_start(self._search_toggle)

        self._tab_toggle = Adw.ToggleGroup(homogeneous=False)
        self._tab_toggle.add_css_class("round")
        self._tab_toggle.add(Adw.Toggle(name="library", label="Biblioteca"))
        self._tab_toggle.add(Adw.Toggle(name="appearance", label="Aparência"))
        self._tab_toggle.add(Adw.Toggle(name="audio", label="Áudio"))
        self._tab_toggle.add(Adw.Toggle(name="services", label="Serviços"))
        header.set_title_widget(self._tab_toggle)
        toolbar.add_top_bar(header)

        self._search_entry = Gtk.SearchEntry(
            placeholder_text="Pesquisar nas configurações…",
            hexpand=True,
        )
        self._search_entry.connect("search-changed", self._on_search_changed)
        self._search_bar = Gtk.SearchBar(
            child=self._search_entry,
            show_close_button=True,
        )
        self._search_bar.connect_entry(self._search_entry)
        self._search_toggle.bind_property(
            "active",
            self._search_bar,
            "search-mode-enabled",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )
        toolbar.add_top_bar(self._search_bar)

        self._view_stack = Adw.ViewStack(vhomogeneous=False, hhomogeneous=False)
        self._view_stack.add_named(self._build_library_page(), "library")
        for lazy_name in ("appearance", "audio", "services"):
            placeholder = Adw.Bin(vexpand=True, hexpand=True)
            self._page_bins[lazy_name] = placeholder
            self._view_stack.add_named(placeholder, lazy_name)

        self._view_stack.connect("notify::visible-child-name", self._on_visible_page_changed)
        self._tab_toggle.bind_property(
            "active-name",
            self._view_stack,
            "visible-child-name",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )
        self._tab_toggle.set_active_name("library")

        self._content_stack = Gtk.Stack(
            vhomogeneous=False,
            hhomogeneous=False,
            vexpand=True,
            hexpand=True,
        )
        self._content_stack.add_named(self._view_stack, "pages")
        self._content_stack.add_named(
            Adw.StatusPage(
                icon_name="edit-find-symbolic",
                title="Nenhuma configuração encontrada",
                description="Tente buscar por outro termo, como equalizador, pastas, selos ou notificações.",
            ),
            "no-results",
        )
        self._content_stack.set_visible_child_name("pages")

        self._toast_overlay = Adw.ToastOverlay(child=self._content_stack)
        toolbar.set_content(self._toast_overlay)
        self.set_child(toolbar)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

        self._rebuild_folder_rows()
        if self._player is not None:
            self._sleep_signal_id = self._player.connect(
                "sleep-timer-changed", self._on_player_sleep_timer_changed
            )
        self.connect("closed", self._on_closed)

    def _ensure_page_built(self, page_name: str) -> None:
        if page_name in self._built_pages:
            return
        placeholder = self._page_bins.get(page_name)
        if placeholder is None:
            return
        self._built_pages.add(page_name)
        if page_name == "appearance":
            placeholder.set_child(self._build_appearance_page())
        elif page_name == "audio":
            placeholder.set_child(self._build_audio_page())
            if self._player is not None:
                self._sync_sleep_timer_ui(
                    self._player.sleep_timer_remaining,
                    self._player.sleep_timer_end_of_track,
                )
        elif page_name == "services":
            placeholder.set_child(self._build_services_page())

    def _ensure_all_pages_built(self) -> None:
        self._ensure_sidebar_rows_built()
        for name in ("appearance", "audio", "services"):
            self._ensure_page_built(name)

    def _on_visible_page_changed(self, stack: Adw.ViewStack, _pspec: object) -> None:
        name = stack.get_visible_child_name() or "library"
        self._ensure_page_built(name)

    def _register_searchable(
        self,
        row: Gtk.Widget,
        group: Adw.PreferencesGroup,
        page_name: str,
        keywords: str = "",
    ) -> None:
        parts = [
            group.get_title() or "",
            group.get_description() or "",
            getattr(row, "get_title", lambda: "")() or "",
            getattr(row, "get_subtitle", lambda: "")() or "",
            keywords,
        ]
        blob = _normalize_search_text(" ".join(parts))
        self._search_entries.append((row, group, page_name, blob))
        if (group, page_name) not in self._search_groups:
            self._search_groups.append((group, page_name))

    def _on_key_pressed(
        self,
        _ctrl: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if ctrl and keyval in (Gdk.KEY_f, Gdk.KEY_F):
            self._search_bar.set_search_mode(True)
            self._search_entry.grab_focus()
            return True
        if keyval == Gdk.KEY_Escape and self._search_bar.get_search_mode():
            self._search_entry.set_text("")
            self._search_bar.set_search_mode(False)
            return True
        return False

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        query = _normalize_search_text(entry.get_text().strip())
        if not query:
            for row, _grp, _page, _blob in self._search_entries:
                if self._sleep_status_row is not None and row is self._sleep_status_row:
                    continue
                row.set_visible(True)
            for grp, _page in self._search_groups:
                grp.set_visible(True)
            self._folders_group.set_visible(True)
            self._content_stack.set_visible_child_name("pages")
            return

        self._ensure_all_pages_built()

        group_has_match: dict[Adw.PreferencesGroup, bool] = {}
        page_has_match: dict[str, bool] = {
            "library": False,
            "appearance": False,
            "audio": False,
            "services": False,
        }

        # Check folder group text too
        folder_blob = _normalize_search_text(
            "Pastas de Música pasta diretorio adicionar remover biblioteca lrc"
        )
        folder_match = query in folder_blob
        self._folders_group.set_visible(folder_match)
        if folder_match:
            page_has_match["library"] = True

        for row, grp, page_name, blob in self._search_entries:
            if self._sleep_status_row is not None and row is self._sleep_status_row:
                continue
            matched = query in blob
            row.set_visible(matched)
            if matched:
                group_has_match[grp] = True
                page_has_match[page_name] = True

        for grp, _page in self._search_groups:
            grp.set_visible(bool(group_has_match.get(grp, False)))

        any_match = any(page_has_match.values())
        if not any_match:
            self._content_stack.set_visible_child_name("no-results")
            return

        self._content_stack.set_visible_child_name("pages")
        cur_page = self._view_stack.get_visible_child_name() or "library"
        if not page_has_match.get(cur_page, False):
            for candidate in ("library", "appearance", "audio", "services"):
                if page_has_match[candidate]:
                    self._tab_toggle.set_active_name(candidate)
                    break

    def add_toast(self, toast: Adw.Toast) -> None:
        self._toast_overlay.add_toast(toast)

    def set_visible_page_name(self, name: str) -> None:
        self._ensure_page_built(name)
        self._tab_toggle.set_active_name(name)

    def _on_closed(self, *_args: object) -> None:
        if self._player is not None and self._sleep_signal_id != 0:
            try:
                self._player.disconnect(self._sleep_signal_id)
            except Exception:
                pass
            self._sleep_signal_id = 0

    # ------------------------------------------------------------------
    # Page 1: Biblioteca (Pastas, Barra Lateral, Tags e Manutenção)
    # ------------------------------------------------------------------

    def _build_library_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(
            name="library",
            title="Biblioteca",
            icon_name="folder-music-symbolic",
        )

        self._folders_group = Adw.PreferencesGroup(
            title="Pastas de Música",
            description=(
                "O Rondino procura arquivos de áudio e letras sincronizadas (.lrc) "
                "nas pastas listadas abaixo."
            ),
        )

        add_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        add_btn.add_css_class("flat")
        add_btn.set_child(
            Adw.ButtonContent(icon_name="list-add-symbolic", label="Adicionar Pasta")
        )
        add_btn.set_tooltip_text("Selecionar uma ou mais pastas de música")
        add_btn.connect("clicked", self._on_add_folders_clicked)
        self._folders_group.set_header_suffix(add_btn)

        page.add(self._folders_group)

        # --- Sidebar customization & restore group ---
        sidebar_group = Adw.PreferencesGroup(
            title="Barra Lateral",
            description="Escolha quais seções da Biblioteca aparecem na barra lateral ou restaure a organização padrão.",
        )

        self._sidebar_expander = Adw.ExpanderRow(
            title="Itens da Biblioteca",
            subtitle="",
        )
        self._sidebar_item_switches = {}
        self._sidebar_expander.connect("notify::expanded", self._on_sidebar_expander_toggled)
        sidebar_group.add(self._sidebar_expander)
        self._register_searchable(
            self._sidebar_expander,
            sidebar_group,
            "library",
            "ocultar mostrar barra lateral artistas albuns musicas generos compositores",
        )

        restore_row = Adw.ActionRow(
            title="Restaurar biblioteca padrão",
            subtitle="Volta à ordem original e exibe todos os itens ocultos na barra lateral",
        )
        self._restore_sidebar_btn = Gtk.Button(label="Restaurar", valign=Gtk.Align.CENTER)
        self._restore_sidebar_btn.connect("clicked", self._on_restore_sidebar_clicked)
        restore_row.add_suffix(self._restore_sidebar_btn)
        sidebar_group.add(restore_row)
        self._register_searchable(restore_row, sidebar_group, "library", "restaurar ordem padrao ocultos")
        self._sync_sidebar_prefs_ui()
        page.add(sidebar_group)

        # --- Tags & Library Maintenance group ---
        tags_group = Adw.PreferencesGroup(title="Biblioteca, Tags e Manutenção")

        self._auto_scan_row = Adw.SwitchRow(
            title="Atualizar biblioteca automaticamente ao abrir",
            subtitle="Verifica novas músicas no disco em segundo plano ao iniciar (desative em acervos muito grandes)",
            active=self._prefs.auto_scan_on_startup,
        )
        self._auto_scan_row.connect(
            "notify::active",
            lambda r, _p: setattr(self._prefs, "auto_scan_on_startup", bool(r.get_active())),
        )
        tags_group.add(self._auto_scan_row)
        self._register_searchable(self._auto_scan_row, tags_group, "library", "escanear atualizar abrir desempenho grande")

        self._write_tags_row = Adw.SwitchRow(
            title="Gravar edições nos arquivos de áudio",
            subtitle="Salva título, capa, letra e tags diretamente no .mp3/.flac/.m4a ao editar",
            active=self._prefs.write_tags_to_files,
        )
        self._write_tags_row.connect(
            "notify::active",
            lambda r, _p: setattr(self._prefs, "write_tags_to_files", bool(r.get_active())),
        )
        tags_group.add(self._write_tags_row)
        self._register_searchable(self._write_tags_row, tags_group, "library", "tags metadados gravar arquivo mp3 flac")

        self._copy_on_drop_row = Adw.SwitchRow(
            title="Importar músicas ao arrastar para a janela",
            subtitle="Copia faixas e letras (.lrc) para Rondino/Músicas/Artista/Álbum na pasta de músicas",
            active=self._prefs.copy_on_drop,
        )
        self._copy_on_drop_row.connect(
            "notify::active",
            lambda r, _p: setattr(self._prefs, "copy_on_drop", bool(r.get_active())),
        )
        tags_group.add(self._copy_on_drop_row)
        self._register_searchable(
            self._copy_on_drop_row,
            tags_group,
            "library",
            "arrastar importar copiar pasta rondino musicas lrc biblioteca",
        )

        if self._on_open_maintenance is not None:
            maint_row = Adw.ActionRow(
                title="Manutenção da Biblioteca",
                subtitle="Encontrar músicas duplicadas e limpar arquivos faltando",
                activatable=True,
            )
            maint_row.add_prefix(Gtk.Image.new_from_icon_name("edit-find-replace-symbolic"))
            maint_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            maint_row.connect("activated", self._on_maintenance_clicked)
            tags_group.add(maint_row)
            self._register_searchable(maint_row, tags_group, "library", "manutencao duplicadas faltando limpar")
        page.add(tags_group)

        return page

    def _on_sidebar_expander_toggled(self, row: Adw.ExpanderRow, _pspec: object) -> None:
        if row.get_expanded():
            self._ensure_sidebar_rows_built()

    def _ensure_sidebar_rows_built(self) -> None:
        if self._sidebar_rows_built:
            return
        self._sidebar_rows_built = True
        hidden_set = set(self._prefs.hidden_library_items)
        for vid in DEFAULT_LIBRARY_ORDER:
            label, icon_name = LIBRARY_ITEMS_META[vid]
            sw = Adw.SwitchRow(
                title=label,
                active=vid not in hidden_set,
            )
            sw.add_prefix(Gtk.Image.new_from_icon_name(icon_name))
            sw.connect("notify::active", self._on_sidebar_item_toggled, vid)
            self._sidebar_expander.add_row(sw)
            self._sidebar_item_switches[vid] = sw

    # ------------------------------------------------------------------
    # Page 2: Aparência, Inicialização & Segundo Plano
    # ------------------------------------------------------------------

    def _build_appearance_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(
            name="appearance",
            title="Aparência",
            icon_name="preferences-desktop-appearance-symbolic",
        )

        appearance_group = Adw.PreferencesGroup(title="Aparência e Inicialização")

        self._startup_view_ids = [vid for vid, _lbl in STARTUP_VIEW_OPTIONS]
        self._startup_row = Adw.ComboRow(
            title="Abrir ao iniciar",
            subtitle="Seção da biblioteca exibida quando o Rondino é aberto",
            model=Gtk.StringList.new([lbl for _vid, lbl in STARTUP_VIEW_OPTIONS]),
        )
        cur_startup = self._prefs.startup_view
        self._startup_row.set_selected(
            self._startup_view_ids.index(cur_startup)
            if cur_startup in self._startup_view_ids
            else 0
        )
        self._startup_row.connect("notify::selected", self._on_startup_view_changed)
        appearance_group.add(self._startup_row)
        self._register_searchable(self._startup_row, appearance_group, "appearance", "inicio abrir startup")

        self._restore_session_row = Adw.SwitchRow(
            title="Lembrar última música e fila ao fechar",
            subtitle="Retoma a fila de reprodução e a faixa atual ao abrir o Rondino novamente",
            active=self._prefs.restore_session_on_startup,
        )
        self._restore_session_row.connect(
            "notify::active",
            lambda r, _p: setattr(self._prefs, "restore_session_on_startup", bool(r.get_active())),
        )
        appearance_group.add(self._restore_session_row)
        self._register_searchable(self._restore_session_row, appearance_group, "appearance", "sessao fila lembrar ultima")

        self._show_covers_row = Adw.SwitchRow(
            title="Mostrar capa do álbum na lista de músicas",
            subtitle="Quando desativado, exibe a numeração das faixas no lugar das miniaturas",
            active=self._prefs.show_track_covers,
        )
        self._show_covers_row.connect("notify::active", self._on_show_covers_toggled)
        appearance_group.add(self._show_covers_row)
        self._register_searchable(self._show_covers_row, appearance_group, "appearance", "capa miniatura lista")

        self._animated_stage_row = Adw.SwitchRow(
            title="Fundo animado em Tocando Agora",
            subtitle="Move suavemente as cores da capa no fundo (desative para economizar bateria)",
            active=self._prefs.animated_stage_backdrop,
        )
        self._animated_stage_row.connect("notify::active", self._on_visual_pref_toggled)
        appearance_group.add(self._animated_stage_row)
        self._register_searchable(self._animated_stage_row, appearance_group, "appearance", "animacao fundo tocando agora bateria")

        self._quality_badges_row = Adw.SwitchRow(
            title="Exibir selo de qualidade (Lossless / Hi-Res)",
            subtitle="Mostra a identificação de áudio sem perda em faixas e álbuns compatíveis",
            active=self._prefs.show_audio_quality_badges,
        )
        self._quality_badges_row.connect("notify::active", self._on_visual_pref_toggled)
        appearance_group.add(self._quality_badges_row)
        self._register_searchable(self._quality_badges_row, appearance_group, "appearance", "lossless hi-res flac selo qualidade")

        self._rating_badges_row = Adw.SwitchRow(
            title="Exibir selos de classificação (E / C)",
            subtitle="Mostra os indicadores de conteúdo Explícito (E) e Limpo (C) ao lado dos títulos",
            active=self._prefs.show_content_rating_badges,
        )
        self._rating_badges_row.connect("notify::active", self._on_visual_pref_toggled)
        appearance_group.add(self._rating_badges_row)
        self._register_searchable(self._rating_badges_row, appearance_group, "appearance", "explicito explicit clean selo classificacao")
        page.add(appearance_group)

        bg_group = Adw.PreferencesGroup(title="Segundo Plano e Notificações")
        self._bg_play_row = Adw.SwitchRow(
            title="Continuar tocando em segundo plano",
            subtitle=(
                "Ao fechar a janela, mantém a reprodução ativa e acessível "
                "pelo painel de notificações do GNOME"
            ),
            active=self._prefs.background_playback,
        )
        self._bg_play_row.connect("notify::active", self._on_background_playback_toggled)
        bg_group.add(self._bg_play_row)
        self._register_searchable(self._bg_play_row, bg_group, "appearance", "segundo plano fechar janela background")

        self._notif_row = Adw.SwitchRow(
            title="Notificar ao trocar de música em segundo plano",
            subtitle="Exibe uma notificação discreta do GNOME quando outra faixa começar fora da janela",
            active=self._prefs.desktop_notifications,
        )
        self._notif_row.connect(
            "notify::active",
            lambda r, _p: setattr(self._prefs, "desktop_notifications", bool(r.get_active())),
        )
        bg_group.add(self._notif_row)
        self._register_searchable(self._notif_row, bg_group, "appearance", "notificacao alerta desktop aviso musica")
        page.add(bg_group)

        return page

    # ------------------------------------------------------------------
    # Page 2: Áudio (Gapless, Crossfade, ReplayGain, Equalizer, Sleep Timer)
    # ------------------------------------------------------------------

    def _build_audio_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(
            name="audio",
            title="Áudio",
            icon_name="audio-volume-high-symbolic",
        )

        # --- Group 1: Transições (Gapless & Crossfade) ---
        transitions_group = Adw.PreferencesGroup(
            title="Transições entre Faixas",
            description="Controle como o Rondino passa de uma música para a próxima.",
        )

        self._gapless_row = Adw.SwitchRow(
            title="Reprodução sem pausa",
            subtitle="Emenda faixas consecutivas sem silêncio entre elas",
            active=self._prefs.gapless_playback,
        )
        self._gapless_row.connect("notify::active", self._on_gapless_toggled)
        transitions_group.add(self._gapless_row)
        self._register_searchable(self._gapless_row, transitions_group, "audio", "gapless sem pausa")

        self._crossfade_row = Adw.SwitchRow(
            title="Transição suave",
            subtitle="Mistura o final da faixa atual com o início da próxima",
            active=self._prefs.crossfade_enabled,
        )
        self._crossfade_row.connect("notify::active", self._on_crossfade_toggled)
        transitions_group.add(self._crossfade_row)
        self._register_searchable(self._crossfade_row, transitions_group, "audio", "crossfade transicao suave")

        self._crossfade_dur_row = Adw.ActionRow(
            title="Duração da transição",
            subtitle="Tempo de sobreposição entre as músicas",
        )
        cf_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=10,
            valign=Gtk.Align.CENTER,
        )
        self._cf_adj = Gtk.Adjustment(
            value=float(self._prefs.crossfade_seconds),
            lower=float(CROSSFADE_MIN_SECONDS),
            upper=float(CROSSFADE_MAX_SECONDS),
            step_increment=1.0,
            page_increment=2.0,
        )
        self._cf_scale = Gtk.Scale(
            orientation=Gtk.Orientation.HORIZONTAL,
            adjustment=self._cf_adj,
            draw_value=False,
            width_request=150,
            valign=Gtk.Align.CENTER,
        )
        self._cf_scale.add_css_class("crossfade-scale")
        self._cf_scale.set_round_digits(0)
        self._cf_scale.connect("value-changed", self._on_crossfade_seconds_changed)

        self._cf_value_lbl = Gtk.Label(
            label=f"{self._prefs.crossfade_seconds} s",
            width_chars=4,
            xalign=1.0,
            valign=Gtk.Align.CENTER,
        )
        self._cf_value_lbl.add_css_class("dim-label")
        self._cf_value_lbl.add_css_class("numeric")

        cf_box.append(self._cf_scale)
        cf_box.append(self._cf_value_lbl)
        self._crossfade_dur_row.add_suffix(cf_box)
        transitions_group.add(self._crossfade_dur_row)
        self._register_searchable(self._crossfade_dur_row, transitions_group, "audio", "crossfade segundos duracao")

        self._sync_transition_sensitivity()
        page.add(transitions_group)

        # --- Group 2: Nivelamento de Volume (Sound Check / ReplayGain) ---
        rg_group = Adw.PreferencesGroup(
            title="Nivelamento de Volume",
            description=(
                "Usa tags ReplayGain embutidas nos arquivos (MP3, FLAC, Opus, OGG, M4A) "
                "com limitador suave para manter o volume equilibrado sem distorção."
            ),
        )

        self._sound_check_row = Adw.SwitchRow(
            title="Normalização de volume (ReplayGain)",
            subtitle="Equilibra automaticamente músicas mais altas e mais baixas",
            active=self._prefs.sound_check,
        )
        self._sound_check_row.connect("notify::active", self._on_sound_check_toggled)
        rg_group.add(self._sound_check_row)
        self._register_searchable(self._sound_check_row, rg_group, "audio", "replaygain volume normalizacao sound check")

        self._rg_mode_ids = [mid for mid, _lbl in REPLAYGAIN_MODES]
        self._rg_mode_row = Adw.ComboRow(
            title="Modo ReplayGain",
            subtitle="Escolha entre nivelar cada música ou manter a dinâmica do álbum",
            model=Gtk.StringList.new([lbl for _mid, lbl in REPLAYGAIN_MODES]),
        )
        cur_rg = self._prefs.replaygain_mode
        self._rg_mode_row.set_selected(
            self._rg_mode_ids.index(cur_rg) if cur_rg in self._rg_mode_ids else 0
        )
        self._rg_mode_row.set_sensitive(self._prefs.sound_check)
        self._rg_mode_row.connect("notify::selected", self._on_rg_mode_changed)
        rg_group.add(self._rg_mode_row)
        self._register_searchable(self._rg_mode_row, rg_group, "audio", "replaygain faixa album")
        page.add(rg_group)

        # --- Group 3: Equalizador (10 bandas ao vivo) ---
        eq_group = Adw.PreferencesGroup(
            title="Equalizador",
            description="Ajuste em tempo real das 10 faixas de frequência (29 Hz a 15 kHz).",
        )

        self._eq_reset_btn = Gtk.Button(label="Redefinir", valign=Gtk.Align.CENTER)
        self._eq_reset_btn.add_css_class("flat")
        self._eq_reset_btn.set_tooltip_text("Voltar todas as bandas para 0 dB (Plano)")
        self._eq_reset_btn.connect("clicked", self._on_eq_reset_clicked)
        eq_group.set_header_suffix(self._eq_reset_btn)

        self._eq_enable_row = Adw.SwitchRow(
            title="Ativar Equalizador",
            subtitle="Aplica os ganhos das bandas ao áudio em reprodução",
            active=self._prefs.eq_enabled,
        )
        self._eq_enable_row.connect("notify::active", self._on_eq_enabled_toggled)
        eq_group.add(self._eq_enable_row)
        self._register_searchable(self._eq_enable_row, eq_group, "audio", "equalizador eq graves agudos bandas")

        self._eq_preset_ids = [pid for pid, _lbl, _vals in EQ_PRESETS]
        self._eq_preset_row = Adw.ComboRow(
            title="Predefinição",
            model=Gtk.StringList.new([lbl for _pid, lbl, _vals in EQ_PRESETS]),
        )
        cur_preset = self._prefs.eq_preset
        self._eq_preset_row.set_selected(
            self._eq_preset_ids.index(cur_preset) if cur_preset in self._eq_preset_ids else 0
        )
        self._eq_preset_row.connect("notify::selected", self._on_eq_preset_selected)
        eq_group.add(self._eq_preset_row)
        self._register_searchable(self._eq_preset_row, eq_group, "audio", "equalizador preset rock pop jazz grave voz")

        # 10-band vertical slider strip inside a clean PreferencesRow
        eq_sliders_row = Adw.PreferencesRow(activatable=False, selectable=False)
        self._eq_container = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            homogeneous=True,
            spacing=2,
            margin_top=14,
            margin_bottom=12,
            margin_start=10,
            margin_end=10,
        )
        self._eq_container.add_css_class("eq-container")

        saved_bands = self._prefs.eq_bands
        self._eq_adjs: list[Gtk.Adjustment] = []
        self._eq_db_labels: list[Gtk.Label] = []

        for idx in range(10):
            col = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL,
                spacing=4,
                halign=Gtk.Align.CENTER,
            )
            db_lbl = Gtk.Label(label=_format_db(saved_bands[idx]), xalign=0.5)
            db_lbl.add_css_class("eq-db-label")
            db_lbl.add_css_class("dim-label")
            db_lbl.add_css_class("numeric")

            adj = Gtk.Adjustment(
                value=saved_bands[idx],
                lower=EQ_MIN_DB,
                upper=EQ_MAX_DB,
                step_increment=0.5,
                page_increment=2.0,
            )
            scale = Gtk.Scale(
                orientation=Gtk.Orientation.VERTICAL,
                adjustment=adj,
                inverted=True,  # +12 dB at top, -12 dB at bottom
                draw_value=False,
                height_request=128,
                halign=Gtk.Align.CENTER,
                tooltip_text=f"{EQ_BAND_FREQUENCIES[idx]}",
            )
            scale.add_css_class("eq-band-scale")
            scale.add_mark(0.0, Gtk.PositionType.RIGHT, None)
            scale.set_round_digits(1)
            scale.connect("value-changed", self._on_eq_band_changed, idx)

            freq_lbl = Gtk.Label(label=EQ_BAND_SHORT_LABELS[idx], xalign=0.5)
            freq_lbl.add_css_class("eq-freq-label")
            freq_lbl.add_css_class("dim-label")
            freq_lbl.add_css_class("numeric")

            col.append(db_lbl)
            col.append(scale)
            col.append(freq_lbl)
            self._eq_container.append(col)
            self._eq_adjs.append(adj)
            self._eq_db_labels.append(db_lbl)

        eq_sliders_row.set_child(self._eq_container)
        eq_group.add(eq_sliders_row)
        self._register_searchable(eq_sliders_row, eq_group, "audio", "equalizador eq bandas frequencia hz db")
        self._sync_eq_sensitivity()
        page.add(eq_group)

        # --- Group 4: Temporizador ---
        sleep_group = Adw.PreferencesGroup(
            title="Temporizador",
            description="Pausa a reprodução automaticamente com redução suave de volume.",
        )

        self._sleep_option_ids = [oid for oid, _lbl, _mins in SLEEP_TIMER_OPTIONS]
        self._sleep_row = Adw.ComboRow(
            title="Pausar automaticamente",
            model=Gtk.StringList.new([lbl for _oid, lbl, _mins in SLEEP_TIMER_OPTIONS]),
        )
        self._sleep_row.set_sensitive(self._player is not None)
        self._sleep_row.connect("notify::selected", self._on_sleep_option_selected)
        sleep_group.add(self._sleep_row)
        self._register_searchable(self._sleep_row, sleep_group, "audio", "temporizador sleep timer dormir pausar")

        self._sleep_status_row = Adw.ActionRow(
            title="Temporizador ativo",
            visible=False,
        )
        self._sleep_status_row.add_prefix(
            Gtk.Image.new_from_icon_name("alarm-symbolic")
        )
        cancel_sleep_btn = Gtk.Button(label="Cancelar", valign=Gtk.Align.CENTER)
        cancel_sleep_btn.add_css_class("flat")
        cancel_sleep_btn.connect("clicked", self._on_cancel_sleep_clicked)
        self._sleep_status_row.add_suffix(cancel_sleep_btn)
        sleep_group.add(self._sleep_status_row)

        page.add(sleep_group)

        return page

    # ------------------------------------------------------------------
    # Page 3: Serviços (Fontes Online + Busca Automática com Prévia)
    # ------------------------------------------------------------------

    def _build_services_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(
            name="services",
            title="Serviços",
            icon_name="network-server-symbolic",
        )

        # --- Group 1: Fontes Online (efeito imediato, sem reiniciar) ---
        providers_group = Adw.PreferencesGroup(
            title="Fontes Online",
            description=(
                "Ative ou desative serviços gratuitos para buscar letras, capas, metadados "
                "e fotos de artistas. As alterações valem na hora, sem precisar reiniciar."
            ),
        )

        service_specs = (
            (
                "service_betterlyrics",
                "BetterLyrics",
                "Letras sincronizadas palavra por palavra e por sílaba (estilo Apple Music)",
                "betterlyrics letras palavra silaba karaoke sincronizadas",
            ),
            (
                "service_unison",
                "Unison (BetterLyrics)",
                "Letras palavra por palavra mantidas pela comunidade (unison.betterlyrics.org)",
                "unison betterlyrics comunidade letras palavra silaba karaoke",
            ),
            (
                "service_lrcmux",
                "LRCMUX",
                "Agregador aberto de letras palavra por palavra e sincronizadas (lrcmux.dev)",
                "lrcmux agregador letras palavra silaba karaoke sincronizadas",
            ),
            (
                "service_lrclib",
                "LRCLIB",
                "Letras sincronizadas por linha e em texto sob demanda",
                "lrclib letras sincronizadas texto",
            ),
            (
                "service_deezer",
                "Deezer",
                "Fotos oficiais de artistas em alta resolução, capas de álbuns e metadados",
                "deezer foto artista capa album metadados",
            ),
            (
                "service_itunes",
                "iTunes / Apple Music",
                "Capas em alta qualidade, ano, gênero e classificação (E / C)",
                "itunes apple music capa ano genero explicito",
            ),
            (
                "service_musicbrainz",
                "MusicBrainz e Cover Art Archive",
                "Enciclopédia aberta de metadados, lançamentos e capas oficiais",
                "musicbrainz cover art archive capa metadados enciclopedia",
            ),
            (
                "service_wikipedia",
                "Wikipédia",
                "Biografias de artistas em português",
                "wikipedia biografia descricao artista portugues",
            ),
        )

        for attr, title, subtitle, keywords in service_specs:
            sw = Adw.SwitchRow(
                title=title,
                subtitle=subtitle,
                active=bool(getattr(self._prefs, attr)),
            )
            sw.connect("notify::active", self._on_service_toggled, attr)
            providers_group.add(sw)
            self._register_searchable(sw, providers_group, "services", f"servicos extensoes apis {keywords}")

        page.add(providers_group)

        # --- Group 2: Busca Automática na Biblioteca (com prévia antes de aplicar) ---
        batch_group = Adw.PreferencesGroup(
            title="Busca Automática na Biblioteca",
            description=(
                "Procura informações faltando na sua biblioteca usando as fontes ativas acima "
                "e exibe uma prévia para você escolher o que aplicar."
            ),
        )

        self._batch_artists_row = Adw.ActionRow(
            title="Buscar fotos e biografias de artistas",
            subtitle="Preenche foto oficial e biografia em português para artistas sem perfil",
            activatable=True,
        )
        self._batch_artists_row.add_prefix(Gtk.Image.new_from_icon_name("avatar-default-symbolic"))
        self._batch_artists_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self._batch_artists_row.connect("activated", lambda _r: self._open_batch_online("artists"))
        batch_group.add(self._batch_artists_row)
        self._register_searchable(
            self._batch_artists_row,
            batch_group,
            "services",
            "buscar artistas foto biografia automatico previa",
        )

        self._batch_albums_row = Adw.ActionRow(
            title="Buscar capas e metadados de álbuns",
            subtitle="Procura capas faltando, ano, gênero e classificação para seus álbuns",
            activatable=True,
        )
        self._batch_albums_row.add_prefix(Gtk.Image.new_from_icon_name("media-optical-symbolic"))
        self._batch_albums_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self._batch_albums_row.connect("activated", lambda _r: self._open_batch_online("albums"))
        batch_group.add(self._batch_albums_row)
        self._register_searchable(
            self._batch_albums_row,
            batch_group,
            "services",
            "buscar albuns capas metadados ano genero automatico previa",
        )

        self._batch_lyrics_row = Adw.ActionRow(
            title="Buscar letras faltando e palavra por palavra",
            subtitle="Procura letras faltando e aprimora letras comuns com sincronização por palavra/sílaba",
            activatable=True,
        )
        self._batch_lyrics_row.add_prefix(Gtk.Image.new_from_icon_name("rondino-lyrics-symbolic"))
        self._batch_lyrics_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self._batch_lyrics_row.connect("activated", lambda _r: self._open_batch_online("lyrics"))
        batch_group.add(self._batch_lyrics_row)
        self._register_searchable(
            self._batch_lyrics_row,
            batch_group,
            "services",
            "buscar letras betterlyrics unison lrcmux lrclib palavra silaba karaoke sincronizadas automatico previa",
        )

        self._sync_services_batch_sensitivity()
        page.add(batch_group)
        return page

    def _on_service_toggled(self, row: Adw.SwitchRow, _pspec: object, attr: str) -> None:
        setattr(self._prefs, attr, bool(row.get_active()))
        self._sync_services_batch_sensitivity()

    def _sync_services_batch_sensitivity(self) -> None:
        has_lib = self._library is not None
        self._batch_artists_row.set_sensitive(has_lib and self._prefs.has_any_artist_service)
        self._batch_albums_row.set_sensitive(has_lib and self._prefs.has_any_metadata_service)
        self._batch_lyrics_row.set_sensitive(has_lib and self._prefs.has_any_lyrics_service)

    def _open_batch_online(self, mode: str) -> None:
        if self._library is None:
            return

        def _show_batch_toast(msg: str) -> None:
            self.add_toast(Adw.Toast(title=msg, use_markup=False, timeout=3))
            if self._on_toast is not None:
                self._on_toast(msg)

        dlg = BatchOnlineMetadataDialog(
            parent=self._parent,
            library=self._library,
            prefs=self._prefs,
            mode=mode,
            on_toast=_show_batch_toast,
        )
        dlg.present(self)

    # ------------------------------------------------------------------
    # Audio Settings Handlers
    # ------------------------------------------------------------------

    def _sync_sidebar_prefs_ui(self) -> None:
        total = len(DEFAULT_LIBRARY_ORDER)
        hidden = set(self._prefs.hidden_library_items)
        visible_count = total - len(hidden)
        if visible_count == total:
            self._sidebar_expander.set_subtitle(f"Todos os {total} itens visíveis")
        elif visible_count == 0:
            self._sidebar_expander.set_subtitle("Todos os itens ocultos")
        elif visible_count == 1:
            self._sidebar_expander.set_subtitle(f"1 de {total} itens visível")
        else:
            self._sidebar_expander.set_subtitle(f"{visible_count} de {total} itens visíveis")

        is_default = (
            self._prefs.library_order == list(DEFAULT_LIBRARY_ORDER) and not hidden
        )
        self._restore_sidebar_btn.set_sensitive(not is_default)

    def _on_sidebar_item_toggled(
        self, row: Adw.SwitchRow, _pspec: object, view_id: str
    ) -> None:
        if self._syncing_sidebar_ui:
            return
        hidden = set(self._prefs.hidden_library_items)
        if row.get_active():
            hidden.discard(view_id)
        else:
            hidden.add(view_id)
        ordered_hidden = [v for v in DEFAULT_LIBRARY_ORDER if v in hidden]
        self._prefs.hidden_library_items = ordered_hidden
        self._sync_sidebar_prefs_ui()
        if self._on_sidebar_changed is not None:
            self._on_sidebar_changed(self._prefs.library_order, ordered_hidden)

    def _on_restore_sidebar_clicked(self, _btn: Gtk.Button) -> None:
        default_order = list(DEFAULT_LIBRARY_ORDER)
        self._prefs.library_order = default_order
        self._prefs.hidden_library_items = []
        self._syncing_sidebar_ui = True
        try:
            for sw in self._sidebar_item_switches.values():
                sw.set_active(True)
        finally:
            self._syncing_sidebar_ui = False
        self._sync_sidebar_prefs_ui()
        if self._on_sidebar_changed is not None:
            self._on_sidebar_changed(default_order, [])

    def _sync_transition_sensitivity(self) -> None:
        cf_on = self._prefs.crossfade_enabled
        self._crossfade_dur_row.set_sensitive(cf_on)
        self._gapless_row.set_sensitive(not cf_on)
        if cf_on:
            self._gapless_row.set_subtitle(
                "Substituído temporariamente enquanto a transição suave estiver ligada"
            )
        else:
            self._gapless_row.set_subtitle(
                "Emenda faixas consecutivas sem silêncio entre elas"
            )

    def _on_gapless_toggled(self, row: Adw.SwitchRow, _pspec: object) -> None:
        enabled = bool(row.get_active())
        self._prefs.gapless_playback = enabled
        if self._player is not None:
            self._player.set_gapless_enabled(enabled)

    def _on_crossfade_toggled(self, row: Adw.SwitchRow, _pspec: object) -> None:
        enabled = bool(row.get_active())
        self._prefs.crossfade_enabled = enabled
        self._sync_transition_sensitivity()
        if self._player is not None:
            self._player.set_crossfade(enabled, self._prefs.crossfade_seconds)

    def _on_crossfade_seconds_changed(self, scale: Gtk.Scale) -> None:
        secs = int(round(scale.get_value()))
        self._cf_value_lbl.set_label(f"{secs} s")
        self._prefs.crossfade_seconds = secs
        if self._player is not None:
            self._player.set_crossfade(self._prefs.crossfade_enabled, secs)

    def _on_sound_check_toggled(self, row: Adw.SwitchRow, _pspec: object) -> None:
        enabled = bool(row.get_active())
        self._prefs.sound_check = enabled
        self._rg_mode_row.set_sensitive(enabled)
        if self._player is not None:
            self._player.set_sound_check(enabled, self._prefs.replaygain_mode)

    def _on_rg_mode_changed(self, row: Adw.ComboRow, _pspec: object) -> None:
        idx = row.get_selected()
        if 0 <= idx < len(self._rg_mode_ids):
            mode = self._rg_mode_ids[idx]
            self._prefs.replaygain_mode = mode
            if self._player is not None:
                self._player.set_sound_check(self._prefs.sound_check, mode)

    def _sync_eq_sensitivity(self) -> None:
        enabled = self._prefs.eq_enabled
        self._eq_preset_row.set_sensitive(enabled)
        self._eq_container.set_sensitive(enabled)
        is_flat = all(abs(v) < 0.05 for v in self._prefs.eq_bands)
        self._eq_reset_btn.set_sensitive(enabled and not is_flat)

    def _on_eq_enabled_toggled(self, row: Adw.SwitchRow, _pspec: object) -> None:
        enabled = bool(row.get_active())
        self._prefs.eq_enabled = enabled
        self._sync_eq_sensitivity()
        if self._player is not None:
            self._player.set_equalizer(enabled, self._prefs.eq_bands)

    def _on_eq_preset_selected(self, row: Adw.ComboRow, _pspec: object) -> None:
        if self._syncing_eq_ui:
            return
        idx = row.get_selected()
        if not (0 <= idx < len(self._eq_preset_ids)):
            return
        preset_id = self._eq_preset_ids[idx]
        self._prefs.eq_preset = preset_id
        if preset_id == "custom":
            return

        bands = get_preset_bands(preset_id)
        self._prefs.eq_bands = bands
        self._syncing_eq_ui = True
        try:
            for i, val in enumerate(bands):
                self._eq_adjs[i].set_value(val)
                self._eq_db_labels[i].set_label(_format_db(val))
        finally:
            self._syncing_eq_ui = False

        self._sync_eq_sensitivity()
        if self._player is not None:
            self._player.set_equalizer(self._prefs.eq_enabled, bands)

    def _on_eq_band_changed(self, scale: Gtk.Scale, band_idx: int) -> None:
        if self._syncing_eq_ui:
            return
        val = round(float(scale.get_value()), 1)
        self._eq_db_labels[band_idx].set_label(_format_db(val))
        bands = self._prefs.eq_bands
        bands[band_idx] = val
        self._prefs.eq_bands = bands

        matched = detect_matching_preset(bands)
        self._prefs.eq_preset = matched
        self._syncing_eq_ui = True
        try:
            if matched in self._eq_preset_ids:
                self._eq_preset_row.set_selected(self._eq_preset_ids.index(matched))
        finally:
            self._syncing_eq_ui = False

        self._sync_eq_sensitivity()
        if self._player is not None:
            self._player.set_eq_band(band_idx, val)

    def _on_eq_reset_clicked(self, _btn: Gtk.Button) -> None:
        flat_idx = self._eq_preset_ids.index("flat")
        if self._eq_preset_row.get_selected() != flat_idx:
            self._eq_preset_row.set_selected(flat_idx)
        else:
            bands = [0.0] * 10
            self._prefs.eq_preset = "flat"
            self._prefs.eq_bands = bands
            self._syncing_eq_ui = True
            try:
                for i in range(10):
                    self._eq_adjs[i].set_value(0.0)
                    self._eq_db_labels[i].set_label("0")
            finally:
                self._syncing_eq_ui = False
            self._sync_eq_sensitivity()
            if self._player is not None:
                self._player.set_equalizer(self._prefs.eq_enabled, bands)

    def _on_sleep_option_selected(self, row: Adw.ComboRow, _pspec: object) -> None:
        if self._syncing_sleep_ui or self._player is None:
            return
        idx = row.get_selected()
        if not (0 <= idx < len(SLEEP_TIMER_OPTIONS)):
            return
        oid, lbl, mins = SLEEP_TIMER_OPTIONS[idx]
        if oid == "off":
            self._player.cancel_sleep_timer()
        elif oid == "end-of-track":
            self._player.set_sleep_timer_end_of_track()
            self.add_toast(
                Adw.Toast(title="Temporizador: pausar ao fim da faixa atual", use_markup=False, timeout=2)
            )
        else:
            self._player.set_sleep_timer(mins)
            self.add_toast(
                Adw.Toast(title=f"Temporizador definido para {lbl}", use_markup=False, timeout=2)
            )

    def _on_cancel_sleep_clicked(self, _btn: Gtk.Button) -> None:
        if self._player is not None:
            self._player.cancel_sleep_timer()
            self.add_toast(
                Adw.Toast(title="Temporizador cancelado", use_markup=False, timeout=2)
            )

    def _on_player_sleep_timer_changed(
        self, _player: PlayerController, remaining_sec: int, end_of_track: bool
    ) -> None:
        if "audio" in self._built_pages:
            self._sync_sleep_timer_ui(remaining_sec, end_of_track)

    def _sync_sleep_timer_ui(self, remaining_sec: int, end_of_track: bool) -> None:
        if self._sleep_status_row is None:
            return
        self._syncing_sleep_ui = True
        try:
            if end_of_track:
                self._sleep_status_row.set_title("Pausará ao terminar a faixa atual")
                self._sleep_status_row.set_subtitle("")
                self._sleep_status_row.set_visible(True)
                if "end-of-track" in self._sleep_option_ids:
                    self._sleep_row.set_selected(self._sleep_option_ids.index("end-of-track"))
            elif remaining_sec > 0:
                self._sleep_status_row.set_title(
                    f"Pausando em {format_duration(remaining_sec)}"
                )
                self._sleep_status_row.set_subtitle(
                    "O volume diminuirá suavemente nos últimos segundos"
                )
                self._sleep_status_row.set_visible(True)
                if self._player is not None:
                    preset_id = str(self._player.sleep_timer_preset_minutes)
                    if preset_id in self._sleep_option_ids:
                        self._sleep_row.set_selected(self._sleep_option_ids.index(preset_id))
            else:
                self._sleep_status_row.set_visible(False)
                self._sleep_row.set_selected(0)
        finally:
            self._syncing_sleep_ui = False

    # ------------------------------------------------------------------
    # Library & Appearance Handlers
    # ------------------------------------------------------------------

    def _on_startup_view_changed(self, row: Adw.ComboRow, _pspec: object) -> None:
        idx = row.get_selected()
        if 0 <= idx < len(self._startup_view_ids):
            self._prefs.startup_view = self._startup_view_ids[idx]

    def _on_show_covers_toggled(self, row: Adw.SwitchRow, _pspec: object) -> None:
        enabled = bool(row.get_active())
        self._prefs.show_track_covers = enabled
        if self._on_show_track_covers_changed is not None:
            self._on_show_track_covers_changed(enabled)

    def _on_background_playback_toggled(self, row: Adw.SwitchRow, _pspec: object) -> None:
        self._prefs.background_playback = bool(row.get_active())

    def _on_visual_pref_toggled(self, *_args: object) -> None:
        self._prefs.animated_stage_backdrop = bool(self._animated_stage_row.get_active())
        self._prefs.show_audio_quality_badges = bool(self._quality_badges_row.get_active())
        self._prefs.show_content_rating_badges = bool(self._rating_badges_row.get_active())
        if self._on_visual_prefs_changed is not None:
            self._on_visual_prefs_changed()

    def _on_maintenance_clicked(self, _row: Adw.ActionRow) -> None:
        cb = self._on_open_maintenance
        self.close()
        if cb is not None:
            cb()

    def _rebuild_folder_rows(self) -> None:
        for row in self._rows:
            self._folders_group.remove(row)
        self._rows.clear()

        # Always show Rondino's own permanent managed library folder
        managed_dir = get_rondino_library_dir()
        managed_row = Adw.ActionRow(use_markup=False)
        managed_row.set_title("Biblioteca do Rondino")
        managed_row.set_subtitle(f"{_format_folder_subtitle(str(managed_dir))} • Sempre ativa")
        managed_row.add_prefix(Gtk.Image.new_from_icon_name("io.github.teteonauta.Rondino-symbolic"))
        self._folders_group.add(managed_row)
        self._rows.append(managed_row)

        folders = self._prefs.music_folders
        if not folders:
            empty_row = Adw.ActionRow(
                title="Nenhuma pasta extra adicionada",
                subtitle="O Rondino monitora apenas sua própria pasta acima. Adicione outras pastas se desejar.",
            )
            empty_row.add_prefix(Gtk.Image.new_from_icon_name("folder-symbolic"))

            default_dir = get_music_directory()
            restore_btn = Gtk.Button(
                label=f"Usar {default_dir.name}",
                valign=Gtk.Align.CENTER,
                tooltip_text=f"Adicionar pasta padrão ({_format_folder_subtitle(str(default_dir))})",
            )
            restore_btn.add_css_class("flat")
            restore_btn.connect("clicked", lambda _b: self._add_paths([str(default_dir)]))
            empty_row.add_suffix(restore_btn)

            self._folders_group.add(empty_row)
            self._rows.append(empty_row)
            return

        for folder_str in folders:
            path = Path(folder_str)
            title = path.name or folder_str
            subtitle = _format_folder_subtitle(folder_str)
            if not path.is_dir():
                subtitle = f"{subtitle} • Pasta não encontrada"

            row = Adw.ActionRow(use_markup=False)
            row.set_title(title)
            row.set_subtitle(subtitle)
            row.add_prefix(Gtk.Image.new_from_icon_name("folder-music-symbolic"))

            remove_btn = Gtk.Button(
                icon_name="user-trash-symbolic",
                tooltip_text=f"Remover {title} da biblioteca",
                valign=Gtk.Align.CENTER,
            )
            remove_btn.add_css_class("flat")
            remove_btn.add_css_class("circular")
            remove_btn.connect("clicked", lambda _b, p=folder_str: self._remove_path(p))
            row.add_suffix(remove_btn)

            self._folders_group.add(row)
            self._rows.append(row)

    def _on_add_folders_clicked(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(
            title="Selecionar Pastas de Música",
            modal=True,
        )
        default_dir = get_music_directory()
        if default_dir.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(default_dir)))
        dialog.select_multiple_folders(self._parent, None, self._on_folders_picked)

    def _on_folders_picked(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            files = dialog.select_multiple_folders_finish(result)
        except Exception:
            return
        if files is None:
            return
        picked: list[str] = []
        for idx in range(files.get_n_items()):
            gfile = files.get_item(idx)
            if gfile is not None:
                p = gfile.get_path()
                if p:
                    picked.append(p)
        if picked:
            self._add_paths(picked)

    def _add_paths(self, paths: list[str]) -> None:
        added = self._prefs.add_music_folders(paths)
        if not added:
            self.add_toast(Adw.Toast(title="Pasta já está na biblioteca", use_markup=False, timeout=2))
            return
        self._rebuild_folder_rows()

        def _on_scanned(count: int) -> None:
            word = "faixa" if count == 1 else "faixas"
            if len(added) == 1:
                msg = f'Pasta "{Path(added[0]).name}" adicionada — {count} {word}'
            else:
                msg = f"{len(added)} pastas adicionadas — {count} {word}"
            self.add_toast(Adw.Toast(title=msg, use_markup=False, timeout=2))

        self._on_folders_changed(self._prefs.music_folders, _on_scanned)

    def _remove_path(self, path_str: str) -> None:
        if not self._prefs.remove_music_folder(path_str):
            return
        self._rebuild_folder_rows()

        def _on_scanned(count: int) -> None:
            word = "faixa" if count == 1 else "faixas"
            msg = f'Pasta "{Path(path_str).name}" removida — {count} {word}'
            self.add_toast(Adw.Toast(title=msg, use_markup=False, timeout=2))

        self._on_folders_changed(self._prefs.music_folders, _on_scanned)
