"""Native Libadwaita Preferences Dialog (Configurações) for managing music folders."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Adw", "1")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gio, Gtk

from rondino.preferences import STARTUP_VIEW_OPTIONS, PreferencesStore
from rondino.scanner import get_music_directory


def _format_folder_subtitle(folder_path: str) -> str:
    """Shorten home directory prefix to '~' for clean GNOME HIG display."""
    home = str(Path.home())
    if folder_path == home:
        return "~"
    if folder_path.startswith(home + "/"):
        return "~" + folder_path[len(home) :]
    return folder_path


class PreferencesDialog(Adw.PreferencesDialog):
    """Libadwaita PreferencesDialog allowing users to manage library music folders."""

    def __init__(
        self,
        parent: Gtk.Window,
        prefs: PreferencesStore,
        on_folders_changed,
        on_show_track_covers_changed=None,
    ) -> None:
        super().__init__(
            title="Configurações",
            content_width=520,
            content_height=480,
        )
        self._parent = parent
        self._prefs = prefs
        self._on_folders_changed = on_folders_changed
        self._on_show_track_covers_changed = on_show_track_covers_changed
        self._rows: list[Gtk.Widget] = []

        page = Adw.PreferencesPage(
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

        # --- Appearance & Startup group ---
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

        self._show_covers_row = Adw.SwitchRow(
            title="Mostrar capa do álbum na lista de músicas",
            subtitle="Quando desativado, exibe a numeração das faixas no lugar das miniaturas",
            active=self._prefs.show_track_covers,
        )
        self._show_covers_row.connect("notify::active", self._on_show_covers_toggled)
        appearance_group.add(self._show_covers_row)
        page.add(appearance_group)

        # --- Playback / Background group ---
        playback_group = Adw.PreferencesGroup(title="Reprodução")
        self._bg_play_row = Adw.SwitchRow(
            title="Continuar tocando em segundo plano",
            subtitle=(
                "Ao fechar a janela, mantém a reprodução ativa e acessível "
                "pelo painel de notificações do GNOME"
            ),
            active=self._prefs.background_playback,
        )
        self._bg_play_row.connect("notify::active", self._on_background_playback_toggled)
        playback_group.add(self._bg_play_row)
        page.add(playback_group)

        self.add(page)

        self._rebuild_folder_rows()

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

    def _rebuild_folder_rows(self) -> None:
        for row in self._rows:
            self._folders_group.remove(row)
        self._rows.clear()

        folders = self._prefs.music_folders
        if not folders:
            empty_row = Adw.ActionRow(
                title="Nenhuma pasta configurada",
                subtitle="Adicione uma ou mais pastas para exibir suas músicas na biblioteca.",
            )
            empty_row.add_prefix(Gtk.Image.new_from_icon_name("folder-symbolic"))

            default_dir = get_music_directory()
            restore_btn = Gtk.Button(
                label=f"Usar {default_dir.name}",
                valign=Gtk.Align.CENTER,
                tooltip_text=f"Restaurar pasta padrão ({_format_folder_subtitle(str(default_dir))})",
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

            row = Adw.ActionRow(
                title=title,
                subtitle=subtitle,
                use_markup=False,
            )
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
