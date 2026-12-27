"""Shared GNOME/Apple Music track context menu controller (single & multi-selection)."""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Adw", "1")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gio, GLib, Gtk

from rondino.library import LibraryManager
from rondino.models import Playlist, Track
from rondino.player import PlayerController
from rondino.widgets.context_menu import popup_context_menu
from rondino.widgets.track_info_dialog import TrackInfoDialog


def confirm_remove_tracks_dialog(
    parent: Gtk.Window,
    library: LibraryManager,
    player: PlayerController,
    tracks: list[Track],
    *,
    subject_label: str = "",
    on_toast: Callable[[str], None] | None = None,
    on_removed: Callable[[int], None] | None = None,
) -> None:
    """Show a safe confirmation Adw.AlertDialog and remove one or more tracks/albums cleanly.

    - If every track lives inside Rondino's managed folder (`Rondino/Músicas/`), shows a single
      destructive confirmation moving those copies (+ .lrc) to the system Trash.
    - If any track is outside Rondino's folder, lets the user choose between keeping files on disk
      (hiding them from the library) or moving them to the Trash.
    """
    valid = [t for t in tracks if t.uri]
    if not valid:
        return

    count = len(valid)
    all_managed = all(library.is_track_managed_by_rondino(t) for t in valid)

    if subject_label:
        heading = f"Remover {subject_label} da biblioteca?"
    elif count == 1:
        heading = f'Remover "{valid[0].title}" da biblioteca?'
    else:
        heading = f"Remover {count} músicas da biblioteca?"

    if all_managed:
        if count == 1:
            body = (
                "O arquivo na pasta do Rondino (e a letra sincronizada, se houver) "
                "será movido para a Lixeira. Qualquer cópia original fora da pasta "
                "do Rondino não será afetada."
            )
        else:
            body = (
                f"Os {count} arquivos na pasta do Rondino (e letras sincronizadas, se houver) "
                "serão movidos para a Lixeira. Cópias originais fora da pasta do Rondino "
                "não serão afetadas."
            )
        alert = Adw.AlertDialog(heading=heading, body=body)
        alert.add_response("cancel", "Cancelar")
        alert.add_response("remove", "Remover da Biblioteca")
        alert.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        alert.set_default_response("cancel")
        alert.set_close_response("cancel")
    else:
        if count == 1:
            body = (
                "Esta música está fora da pasta do Rondino. Você pode removê-la "
                "apenas da biblioteca mantendo o arquivo no computador, ou mover "
                "o arquivo para a Lixeira."
            )
            keep_lbl = "Manter Arquivo"
        else:
            body = (
                f"Há músicas selecionadas fora da pasta do Rondino ({count} faixas no total). "
                "Você pode removê-las apenas da biblioteca mantendo os arquivos no computador, "
                "ou mover todos os arquivos selecionados para a Lixeira."
            )
            keep_lbl = "Manter Arquivos"
        alert = Adw.AlertDialog(heading=heading, body=body)
        alert.add_response("cancel", "Cancelar")
        alert.add_response("keep", keep_lbl)
        alert.add_response("trash", "Mover para a Lixeira")
        alert.set_response_appearance("trash", Adw.ResponseAppearance.DESTRUCTIVE)
        alert.set_default_response("cancel")
        alert.set_close_response("cancel")

    def _on_response(_dlg: Adw.AlertDialog, response: str) -> None:
        if response == "cancel":
            return
        trash = response in ("remove", "trash")
        player.remove_tracks_from_queue({t.track_id for t in valid})
        removed_count, msg = library.remove_tracks_from_library(valid, trash_file=trash)
        if msg and on_toast is not None:
            on_toast(msg)
        if removed_count > 0 and on_removed is not None:
            on_removed(removed_count)

    alert.connect("response", _on_response)
    alert.present(parent)


class TrackContextMenuController:
    """Manages right-click Gio.Menu + SimpleActionGroup for one or multiple tracks."""

    def __init__(
        self,
        owner: Gtk.Widget,
        library: LibraryManager,
        player: PlayerController,
        action_prefix: str = "track",
        show_album_nav: bool = True,
        show_artist_nav: bool = True,
        on_toast: Callable[[str], None] | None = None,
        on_create_playlist_with_track: Callable[[Track], None] | None = None,
        on_create_playlist_with_tracks: Callable[[list[Track]], None] | None = None,
        on_navigate_album: Callable[[str], None] | None = None,
        on_navigate_artist: Callable[[str], None] | None = None,
        get_context_playlist: Callable[[], Playlist | None] | None = None,
        on_tracks_removed: Callable[[int], None] | None = None,
    ) -> None:
        self._owner = owner
        self._library = library
        self._player = player
        self._prefix = action_prefix
        self._show_album_nav = show_album_nav
        self._show_artist_nav = show_artist_nav
        self._on_toast = on_toast
        self._on_create_playlist = on_create_playlist_with_track
        self._on_create_playlist_tracks = on_create_playlist_with_tracks
        self._on_navigate_album = on_navigate_album
        self._on_navigate_artist = on_navigate_artist
        self._get_context_playlist = get_context_playlist
        self._on_tracks_removed = on_tracks_removed
        self._track: Track | None = None
        self._tracks: list[Track] = []

        self._action_group = Gio.SimpleActionGroup()
        for name, cb in (
            ("play-selection", self._on_play_selection),
            ("play-next", self._on_play_next),
            ("play-later", self._on_play_later),
            ("toggle-favorite", self._on_toggle_favorite),
            ("new-playlist-with-track", self._on_new_playlist),
            ("remove-from-playlist", self._on_remove_from_playlist),
            ("go-album", self._on_go_album),
            ("go-artist", self._on_go_artist),
            ("show-info", self._on_show_info),
            ("batch-edit", self._on_batch_edit),
            ("remove-from-library", self._on_remove_from_library),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self._action_group.add_action(act)

        add_pl_act = Gio.SimpleAction.new("add-to-playlist", GLib.VariantType.new("s"))
        add_pl_act.connect("activate", self._on_add_to_playlist)
        self._action_group.add_action(add_pl_act)

        rate_act = Gio.SimpleAction.new("set-rating", GLib.VariantType.new("i"))
        rate_act.connect("activate", self._on_set_rating)
        self._action_group.add_action(rate_act)

    def _emit_toast(self, message: str) -> None:
        if self._on_toast is not None:
            self._on_toast(message)

    def popup(self, anchor_widget: Gtk.Widget, x: float, y: float, track: Track) -> None:
        """Open the context menu anchored at ``(x, y)`` of ``anchor_widget`` for one ``track``."""
        self.popup_tracks(anchor_widget, x, y, [track])

    def popup_tracks(
        self, anchor_widget: Gtk.Widget, x: float, y: float, tracks: list[Track]
    ) -> None:
        """Open the context menu for one or multiple selected tracks."""
        if not tracks:
            return
        self._tracks = list(tracks)
        self._track = self._tracks[0]
        multi = len(self._tracks) > 1
        n = len(self._tracks)
        p = self._prefix
        ctx_pl = self._get_context_playlist() if self._get_context_playlist is not None else None

        menu = Gio.Menu()

        play_sec = Gio.Menu()
        if multi:
            play_sec.append(f"Reproduzir {n} músicas", f"{p}.play-selection")
        play_sec.append("Reproduzir a Seguir", f"{p}.play-next")
        play_sec.append("Reproduzir por Último", f"{p}.play-later")
        menu.append_section(None, play_sec)

        lib_sec = Gio.Menu()
        all_fav = all(t.is_favorite for t in self._tracks)
        fav_label = "Remover dos Favoritos" if all_fav else "Adicionar aos Favoritos"
        lib_sec.append(fav_label, f"{p}.toggle-favorite")

        if not multi:
            track = self._track
            rating_sub = Gio.Menu()
            for stars in range(5, 0, -1):
                label = "★" * stars + "☆" * (5 - stars)
                if track.rating == stars:
                    label = f"{label}  ✓"
                r_item = Gio.MenuItem.new(label, f"{p}.set-rating")
                r_item.set_action_and_target_value(
                    f"{p}.set-rating", GLib.Variant.new_int32(stars)
                )
                rating_sub.append_item(r_item)
            clear_r = Gio.MenuItem.new("Sem avaliação", f"{p}.set-rating")
            clear_r.set_action_and_target_value(f"{p}.set-rating", GLib.Variant.new_int32(0))
            rating_sub.append_item(clear_r)
            lib_sec.append_submenu("Avaliação", rating_sub)

        pl_submenu = Gio.Menu()
        new_sec = Gio.Menu()
        new_sec.append("Nova Playlist…", f"{p}.new-playlist-with-track")
        pl_submenu.append_section(None, new_sec)

        user_pls = [
            pl
            for pl in self._library.get_user_playlists()
            if ctx_pl is None or pl.playlist_id != ctx_pl.playlist_id
        ]
        if user_pls:
            existing_sec = Gio.Menu()
            for pl in user_pls:
                item = Gio.MenuItem.new(pl.name, f"{p}.add-to-playlist")
                item.set_action_and_target_value(
                    f"{p}.add-to-playlist", GLib.Variant.new_string(pl.playlist_id)
                )
                existing_sec.append_item(item)
            pl_submenu.append_section(None, existing_sec)

        lib_sec.append_submenu("Adicionar à Playlist", pl_submenu)

        if ctx_pl is not None and not ctx_pl.is_favorites and not ctx_pl.is_smart:
            rm_pl_lbl = (
                f"Remover {n} músicas desta Playlist" if multi else "Remover desta Playlist"
            )
            lib_sec.append(rm_pl_lbl, f"{p}.remove-from-playlist")
        menu.append_section(None, lib_sec)

        nav_sec = Gio.Menu()
        if multi:
            nav_sec.append(f"Editar {n} músicas em Lote…", f"{p}.batch-edit")
        else:
            if self._show_album_nav and self._on_navigate_album is not None:
                nav_sec.append("Ir para o Álbum", f"{p}.go-album")
            if self._show_artist_nav and self._on_navigate_artist is not None:
                nav_sec.append("Ir para o Artista", f"{p}.go-artist")
            nav_sec.append("Informações da Faixa…", f"{p}.show-info")
        menu.append_section(None, nav_sec)

        if any(t.uri for t in self._tracks):
            danger_sec = Gio.Menu()
            rm_lbl = (
                f"Remover {n} músicas da Biblioteca…" if multi else "Remover da Biblioteca…"
            )
            danger_sec.append(rm_lbl, f"{p}.remove-from-library")
            menu.append_section(None, danger_sec)

        popup_context_menu(
            anchor_widget=anchor_widget,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={p: self._action_group},
        )

    def _on_play_selection(self, *_a: object) -> None:
        if self._tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(list(self._tracks), start_index=0, autoplay=True)

    def _on_play_next(self, *_a: object) -> None:
        if not self._tracks:
            return
        self._player.play_next(list(self._tracks))
        if len(self._tracks) == 1:
            self._emit_toast(f'"{self._tracks[0].title}" tocará a seguir')
        else:
            self._emit_toast(f"{len(self._tracks)} músicas tocarão a seguir")

    def _on_play_later(self, *_a: object) -> None:
        if not self._tracks:
            return
        self._player.play_later(list(self._tracks))
        if len(self._tracks) == 1:
            self._emit_toast(f'"{self._tracks[0].title}" adicionada ao final da fila')
        else:
            self._emit_toast(f"{len(self._tracks)} músicas adicionadas ao final da fila")

    def _on_toggle_favorite(self, *_a: object) -> None:
        if not self._tracks:
            return
        if len(self._tracks) == 1:
            now_fav = self._library.toggle_favorite(self._tracks[0])
            self._emit_toast(
                "Adicionada aos Favoritos" if now_fav else "Removida dos Favoritos"
            )
            return
        target_fav = not all(t.is_favorite for t in self._tracks)
        changed = self._library.set_tracks_favorite(self._tracks, target_fav)
        if changed > 0:
            self._emit_toast(
                f"{changed} músicas adicionadas aos Favoritos"
                if target_fav
                else f"{changed} músicas removidas dos Favoritos"
            )

    def _on_new_playlist(self, *_a: object) -> None:
        if not self._tracks:
            return
        if len(self._tracks) > 1 and self._on_create_playlist_tracks is not None:
            self._on_create_playlist_tracks(list(self._tracks))
        elif self._track is not None and self._on_create_playlist is not None:
            self._on_create_playlist(self._track)

    def _on_add_to_playlist(self, _act: Gio.SimpleAction, param: GLib.Variant) -> None:
        if not self._tracks:
            return
        pl = self._library.get_playlist(param.get_string())
        if pl is None:
            return
        if len(self._tracks) == 1:
            added = self._library.add_track_to_playlist(self._tracks[0], pl)
            self._emit_toast(
                f'Adicionada a "{pl.name}"' if added else f'Já está em "{pl.name}"'
            )
            return
        added_count = self._library.add_tracks_to_playlist(self._tracks, pl)
        if added_count > 0:
            word = "música adicionada" if added_count == 1 else "músicas adicionadas"
            self._emit_toast(f'{added_count} {word} a "{pl.name}"')
        else:
            self._emit_toast(f'Todas já estão em "{pl.name}"')

    def _on_remove_from_playlist(self, *_a: object) -> None:
        ctx_pl = self._get_context_playlist() if self._get_context_playlist is not None else None
        if not self._tracks or ctx_pl is None:
            return
        removed = 0
        for trk in list(self._tracks):
            if self._library.remove_track_from_playlist(trk, ctx_pl):
                removed += 1
        if removed == 1:
            self._emit_toast(f'Removida de "{ctx_pl.name}"')
        elif removed > 1:
            self._emit_toast(f'{removed} músicas removidas de "{ctx_pl.name}"')

    def _on_go_album(self, *_a: object) -> None:
        if self._track is not None and self._track.album_id and self._on_navigate_album is not None:
            self._on_navigate_album(self._track.album_id)

    def _on_go_artist(self, *_a: object) -> None:
        if self._track is not None and self._track.artist and self._on_navigate_artist is not None:
            self._on_navigate_artist(self._track.artist)

    def _on_set_rating(self, _act: Gio.SimpleAction, param: GLib.Variant) -> None:
        if self._track is None:
            return
        stars = int(param.get_int32())
        self._library.set_track_rating(self._track, stars)
        if stars > 0:
            self._emit_toast(f'"{self._track.title}" avaliada com {"★" * stars}')
        else:
            self._emit_toast(f'Avaliação removida de "{self._track.title}"')

    def _on_show_info(self, *_a: object) -> None:
        if self._track is None:
            return
        root = self._owner.get_root()
        if isinstance(root, Gtk.Window):
            prefs = getattr(root, "_prefs", None)
            write_default = (
                bool(getattr(prefs, "write_tags_to_files", True)) if prefs is not None else True
            )
            dlg = TrackInfoDialog(
                parent=root,
                track=self._track,
                library=self._library,
                on_saved=lambda t: self._emit_toast(f'"{t.title}" atualizada'),
                write_tags_default=write_default,
            )
            dlg.present(root)

    def _on_batch_edit(self, *_a: object) -> None:
        if not self._tracks:
            return
        root = self._owner.get_root()
        if not isinstance(root, Gtk.Window):
            return
        from rondino.widgets.batch_edit_dialog import BatchTrackEditDialog

        dlg = BatchTrackEditDialog(
            parent=root,
            library=self._library,
            tracks=list(self._tracks),
            title_hint=f"{len(self._tracks)} músicas selecionadas",
            on_toast=self._emit_toast,
        )
        dlg.present(root)

    def _on_remove_from_library(self, *_a: object) -> None:
        if not self._tracks:
            return
        root = self._owner.get_root()
        if not isinstance(root, Gtk.Window):
            return
        confirm_remove_tracks_dialog(
            parent=root,
            library=self._library,
            player=self._player,
            tracks=list(self._tracks),
            on_toast=self._emit_toast,
            on_removed=self._on_tracks_removed,
        )
