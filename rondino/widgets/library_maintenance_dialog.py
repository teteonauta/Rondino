"""Library Maintenance dialog: find/clean duplicate tracks and missing audio files."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Adw", "1")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gio, Gtk

from rondino.library import LibraryManager
from rondino.models import Track
from rondino.tag_writer import uri_to_local_path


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
            title="Manutenção da Biblioteca",
            content_width=620,
            content_height=600,
        )
        self._parent = parent
        self._library = library
        self._on_toast = on_toast

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()

        self._view_stack = Adw.ViewStack()
        switcher = Adw.ViewSwitcher(
            stack=self._view_stack,
            policy=Adw.ViewSwitcherPolicy.WIDE,
        )
        header.set_title_widget(switcher)

        refresh_btn = Gtk.Button(
            icon_name="view-refresh-symbolic",
            tooltip_text="Verificar novamente",
        )
        refresh_btn.connect("clicked", lambda _b: self._reload_all())
        header.pack_start(refresh_btn)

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
        self._dup_stack.add_named(dup_scroll, "list")
        self._dup_stack.add_named(
            Adw.StatusPage(
                icon_name="object-select-symbolic",
                title="Nenhuma música duplicada",
                description="Não foram encontradas faixas com mesmo título e artista na biblioteca.",
            ),
            "empty",
        )
        self._view_stack.add_titled_with_icon(
            self._dup_stack,
            "duplicates",
            "Duplicadas",
            "edit-copy-symbolic",
        )

        # Page 2: Arquivos Faltando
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
        self._miss_stack.add_named(miss_scroll, "list")
        self._miss_stack.add_named(
            Adw.StatusPage(
                icon_name="emblem-ok-symbolic",
                title="Nenhum arquivo faltando",
                description="Todas as referências de playlists, favoritas e metadados apontam para arquivos existentes.",
            ),
            "empty",
        )
        self._view_stack.add_titled_with_icon(
            self._miss_stack,
            "missing",
            "Arquivos Faltando",
            "dialog-warning-symbolic",
        )

        toolbar.set_content(self._view_stack)
        self.set_child(toolbar)

        self._reload_all()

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
        self._populate_duplicates()
        self._populate_missing()

    def _populate_duplicates(self) -> None:
        self._clear_box(self._dup_box)
        groups = self._library.find_duplicate_tracks()
        if not groups:
            self._dup_stack.set_visible_child_name("empty")
            return

        self._dup_stack.set_visible_child_name("list")
        summary = Gtk.Label(
            label=(
                f"{len(groups)} {'grupo encontrado' if len(groups) == 1 else 'grupos encontrados'}. "
                "Mover uma cópia para a Lixeira é seguro e pode ser desfeito pelo gerenciador de arquivos."
            ),
            xalign=0.0,
            wrap=True,
        )
        summary.add_css_class("caption")
        summary.add_css_class("dim-label")
        self._dup_box.append(summary)

        for grp in groups:
            first = grp[0]
            pref_grp = Adw.PreferencesGroup(
                title=f"{first.title} — {first.artist}",
                description=f"{len(grp)} cópias encontradas",
            )
            for trk in grp:
                p = uri_to_local_path(trk.uri)
                row_title = p.name if p is not None else trk.title
                row = Adw.ActionRow(
                    title=row_title,
                    subtitle=_format_file_meta(trk),
                    use_markup=False,
                )

                if p is not None and p.parent.is_dir():
                    open_btn = Gtk.Button(
                        icon_name="folder-open-symbolic",
                        tooltip_text="Abrir pasta do arquivo",
                        valign=Gtk.Align.CENTER,
                    )
                    open_btn.add_css_class("flat")
                    open_btn.add_css_class("circular")
                    open_btn.connect("clicked", lambda _b, d=p.parent: self._open_folder(d))
                    row.add_suffix(open_btn)

                trash_btn = Gtk.Button(
                    icon_name="user-trash-symbolic",
                    tooltip_text="Mover esta cópia para a Lixeira",
                    valign=Gtk.Align.CENTER,
                )
                trash_btn.add_css_class("flat")
                trash_btn.add_css_class("circular")
                trash_btn.connect("clicked", lambda _b, t=trk: self._confirm_trash_track(t))
                row.add_suffix(trash_btn)
                pref_grp.add(row)

            self._dup_box.append(pref_grp)

    def _populate_missing(self) -> None:
        self._clear_box(self._miss_box)
        missing = self._library.find_missing_entries()
        if not missing:
            self._miss_stack.set_visible_child_name("empty")
            return

        self._miss_stack.set_visible_child_name("list")
        group = Adw.PreferencesGroup(
            title=f"{len(missing)} {'arquivo não encontrado' if len(missing) == 1 else 'arquivos não encontrados'}",
            description="Referências antigas de músicas movidas ou apagadas do disco.",
        )

        clean_all_btn = Gtk.Button(label="Limpar Tudo", valign=Gtk.Align.CENTER)
        clean_all_btn.add_css_class("pill")
        clean_all_btn.add_css_class("destructive-action")
        clean_all_btn.connect("clicked", self._on_clean_all_missing)
        group.set_header_suffix(clean_all_btn)

        for entry in missing:
            uri = str(entry["uri"])
            label = str(entry["label"])
            path_str = str(entry["path"])
            sources = ", ".join(entry["sources"])  # type: ignore[arg-type]
            row = Adw.ActionRow(
                title=label,
                subtitle=f"{sources} • {path_str}",
                use_markup=False,
            )
            rm_btn = Gtk.Button(
                icon_name="user-trash-symbolic",
                tooltip_text="Limpar esta referência",
                valign=Gtk.Align.CENTER,
            )
            rm_btn.add_css_class("flat")
            rm_btn.add_css_class("circular")
            rm_btn.connect("clicked", lambda _b, u=uri: self._on_clean_single_missing(u))
            row.add_suffix(rm_btn)
            group.add(row)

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
            heading="Mover cópia para a Lixeira?",
            body=f'O arquivo "{fname}" será movido para a Lixeira do sistema e removido da biblioteca.',
        )
        alert.add_response("cancel", "Cancelar")
        alert.add_response("trash", "Mover para Lixeira")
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
            self._emit_toast("Referência órfã removida")
            self._reload_all()

    def _on_clean_all_missing(self, _btn: Gtk.Button) -> None:
        removed = self._library.clean_missing_entries()
        if removed:
            word = "referência limpa" if removed == 1 else "referências limpas"
            self._emit_toast(f"{removed} {word} da biblioteca")
            self._reload_all()
