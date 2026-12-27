"""Shared track context menu builder and action controller across all Rondino views."""

from __future__ import annotations

from typing import Callable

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


class TrackContextMenuController:
    """Builds and handles Rondino's standard track right-click context menu.

    Centralizes queue actions (Play Next / Play Later), Favorites, Add-to-Playlist
    submenu, optional Remove-from-Playlist, album/artist navigation, and Track Info
    so every view (Songs, Albums, Artists, Genres, Playlists) stays consistent.
    """

    def __init__(
        self,
        *,
        owner: Gtk.Widget,
        library: LibraryManager,
        player: PlayerController,
        action_prefix: str = "track",
        show_album_nav: bool = True,
        show_artist_nav: bool = True,
        on_toast: Callable[[str], None] | None = None,
        on_create_playlist_with_track: Callable[[Track], None] | None = None,
        on_navigate_album: Callable[[str], None] | None = None,
        on_navigate_artist: Callable[[str], None] | None = None,
        get_context_playlist: Callable[[], Playlist | None] | None = None,
    ) -> None:
        self._owner = owner
        self._library = library
        self._player = player
        self._prefix = action_prefix
        self._show_album_nav = show_album_nav
        self._show_artist_nav = show_artist_nav
        self._on_toast = on_toast
        self._on_create_playlist = on_create_playlist_with_track
        self._on_navigate_album = on_navigate_album
        self._on_navigate_artist = on_navigate_artist
        self._get_context_playlist = get_context_playlist
        self._track: Track | None = None

        self._action_group = Gio.SimpleActionGroup()
        for name, cb in (
            ("play-next", self._on_play_next),
            ("play-later", self._on_play_later),
            ("toggle-favorite", self._on_toggle_favorite),
            ("new-playlist-with-track", self._on_new_playlist),
            ("remove-from-playlist", self._on_remove_from_playlist),
            ("go-album", self._on_go_album),
            ("go-artist", self._on_go_artist),
            ("show-info", self._on_show_info),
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
        """Open the context menu anchored at ``(x, y)`` of ``anchor_widget`` for ``track``."""
        self._track = track
        p = self._prefix
        ctx_pl = self._get_context_playlist() if self._get_context_playlist is not None else None

        menu = Gio.Menu()

        play_sec = Gio.Menu()
        play_sec.append("Reproduzir a Seguir", f"{p}.play-next")
        play_sec.append("Reproduzir por Último", f"{p}.play-later")
        menu.append_section(None, play_sec)

        lib_sec = Gio.Menu()
        fav_label = "Remover dos Favoritos" if track.is_favorite else "Adicionar aos Favoritos"
        lib_sec.append(fav_label, f"{p}.toggle-favorite")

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
            lib_sec.append("Remover desta Playlist", f"{p}.remove-from-playlist")
        menu.append_section(None, lib_sec)

        nav_sec = Gio.Menu()
        if self._show_album_nav and self._on_navigate_album is not None:
            nav_sec.append("Ir para o Álbum", f"{p}.go-album")
        if self._show_artist_nav and self._on_navigate_artist is not None:
            nav_sec.append("Ir para o Artista", f"{p}.go-artist")
        nav_sec.append("Informações da Faixa…", f"{p}.show-info")
        menu.append_section(None, nav_sec)

        if track.uri:
            danger_sec = Gio.Menu()
            danger_sec.append("Remover da Biblioteca…", f"{p}.remove-from-library")
            menu.append_section(None, danger_sec)

        popup_context_menu(
            anchor_widget=anchor_widget,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={p: self._action_group},
        )

    def _on_play_next(self, *_a: object) -> None:
        if self._track is not None:
            self._player.play_next([self._track])
            self._emit_toast(f'"{self._track.title}" tocará a seguir')

    def _on_play_later(self, *_a: object) -> None:
        if self._track is not None:
            self._player.play_later([self._track])
            self._emit_toast(f'"{self._track.title}" adicionada ao final da fila')

    def _on_toggle_favorite(self, *_a: object) -> None:
        if self._track is not None:
            now_fav = self._library.toggle_favorite(self._track)
            self._emit_toast(
                "Adicionada aos Favoritos" if now_fav else "Removida dos Favoritos"
            )

    def _on_new_playlist(self, *_a: object) -> None:
        if self._track is not None and self._on_create_playlist is not None:
            self._on_create_playlist(self._track)

    def _on_add_to_playlist(self, _act: Gio.SimpleAction, param: GLib.Variant) -> None:
        if self._track is None:
            return
        pl = self._library.get_playlist(param.get_string())
        if pl is not None:
            added = self._library.add_track_to_playlist(self._track, pl)
            self._emit_toast(
                f'Adicionada a "{pl.name}"' if added else f'Já está em "{pl.name}"'
            )

    def _on_remove_from_playlist(self, *_a: object) -> None:
        ctx_pl = self._get_context_playlist() if self._get_context_playlist is not None else None
        if self._track is not None and ctx_pl is not None:
            self._library.remove_track_from_playlist(self._track, ctx_pl)
            self._emit_toast(f'Removida de "{ctx_pl.name}"')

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
            write_default = bool(getattr(prefs, "write_tags_to_files", True)) if prefs is not None else True
            dlg = TrackInfoDialog(
                parent=root,
                track=self._track,
                library=self._library,
                on_saved=lambda t: self._emit_toast(f'"{t.title}" atualizada'),
                write_tags_default=write_default,
            )
            dlg.present(root)

    def _on_remove_from_library(self, *_a: object) -> None:
        track = self._track
        if track is None or not track.uri:
            return
        root = self._owner.get_root()
        if not isinstance(root, Gtk.Window):
            return

        managed = self._library.is_track_managed_by_rondino(track)
        if managed:
            alert = Adw.AlertDialog(
                heading=f'Remover "{track.title}" da biblioteca?',
                body=(
                    "O arquivo na pasta do Rondino (e a letra sincronizada, se houver) "
                    "será movido para a Lixeira. Qualquer cópia original fora da pasta "
                    "do Rondino não será afetada."
                ),
            )
            alert.add_response("cancel", "Cancelar")
            alert.add_response("remove", "Remover da Biblioteca")
            alert.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
            alert.set_default_response("cancel")
            alert.set_close_response("cancel")
        else:
            alert = Adw.AlertDialog(
                heading=f'Remover "{track.title}" da biblioteca?',
                body=(
                    "Esta música está fora da pasta do Rondino. Você pode removê-la "
                    "apenas da biblioteca mantendo o arquivo no computador, ou mover "
                    "o arquivo para a Lixeira."
                ),
            )
            alert.add_response("cancel", "Cancelar")
            alert.add_response("keep", "Manter Arquivo")
            alert.add_response("trash", "Mover para a Lixeira")
            alert.set_response_appearance("trash", Adw.ResponseAppearance.DESTRUCTIVE)
            alert.set_default_response("cancel")
            alert.set_close_response("cancel")

        def _on_response(_dlg: Adw.AlertDialog, response: str) -> None:
            if response == "cancel":
                return
            trash = response in ("remove", "trash")
            self._player.remove_track_from_queue(track.track_id)
            ok, msg = self._library.remove_track_from_library(track, trash_file=trash)
            if msg:
                self._emit_toast(msg)

        alert.connect("response", _on_response)
        alert.present(root)
