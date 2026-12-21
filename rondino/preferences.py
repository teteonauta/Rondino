"""Lightweight JSON persistence for Rondino UI preferences (sidebar order & zoom level)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import threading

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib

from rondino.scanner import get_music_directory

logger = logging.getLogger(__name__)

DEFAULT_LIBRARY_ORDER: list[str] = ["recent", "artists", "albums", "songs", "genres"]
ZOOM_LEVELS: tuple[str, ...] = ("small", "medium", "large")
ZOOM_LABELS: dict[str, str] = {
    "small": "Pequeno",
    "medium": "Médio",
    "large": "Grande",
}
ALBUMS_SORT_MODES: tuple[str, ...] = ("title", "artist", "genre", "year")
ARTISTS_SORT_MODES: tuple[str, ...] = ("name-asc", "name-desc", "albums-desc", "tracks-desc")
SONGS_SORT_MODES: tuple[str, ...] = (
    "title-asc",
    "title-desc",
    "artist",
    "album",
    "duration",
    "recent",
)
PLAYLIST_SORT_MODES: tuple[str, ...] = (
    "playlist-order",
    "title-asc",
    "title-desc",
    "artist",
    "album",
    "duration",
    "recent",
)
GENRES_SORT_MODES: tuple[str, ...] = ("name-asc", "name-desc", "albums-desc", "tracks-desc")
STARTUP_VIEW_OPTIONS: tuple[tuple[str, str], ...] = (
    ("home", "Início"),
    ("recent", "Adicionadas Recentemente"),
    ("albums", "Álbuns"),
    ("songs", "Músicas"),
    ("artists", "Artistas"),
    ("genres", "Gêneros"),
    ("all-playlists", "Todas as Playlists"),
)
STARTUP_VIEW_IDS: tuple[str, ...] = tuple(vid for vid, _lbl in STARTUP_VIEW_OPTIONS)


class PreferencesStore:
    """Persists sidebar item order, icon zoom level, and view sort modes."""

    def __init__(self) -> None:
        config_dir = Path(GLib.get_user_config_dir()) / "rondino"
        self._path = config_dir / "preferences.json"
        self._data: dict[str, object] = {
            "library_order": list(DEFAULT_LIBRARY_ORDER),
            "zoom_level": "medium",
            "view_zoom_levels": {},
            "albums_sort": "title",
            "artists_sort": "name-asc",
            "songs_sort": "title-asc",
            "playlist_sort": "playlist-order",
            "genres_sort": "name-asc",
            "music_folders": [str(get_music_directory())],
            "show_track_covers": True,
            "startup_view": "recent",
            "background_playback": False,
        }
        self._load()

    def _load(self) -> None:
        if not self._path.is_file():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                order = raw.get("library_order")
                if isinstance(order, list):
                    valid_seen = [x for x in order if x in DEFAULT_LIBRARY_ORDER]
                    # Preserve user's existing order while appending any newly added sections (e.g. 'genres')
                    deduped: list[str] = []
                    for item in valid_seen:
                        if item not in deduped:
                            deduped.append(item)
                    for item in DEFAULT_LIBRARY_ORDER:
                        if item not in deduped:
                            deduped.append(item)
                    if len(deduped) == len(DEFAULT_LIBRARY_ORDER):
                        self._data["library_order"] = deduped
                zoom = raw.get("zoom_level")
                if zoom in ZOOM_LEVELS:
                    self._data["zoom_level"] = zoom
                view_zooms = raw.get("view_zoom_levels")
                if isinstance(view_zooms, dict):
                    cleaned = {
                        str(k): str(v)
                        for k, v in view_zooms.items()
                        if isinstance(k, str) and v in ZOOM_LEVELS
                    }
                    self._data["view_zoom_levels"] = cleaned
                alb_sort = raw.get("albums_sort")
                if alb_sort in ALBUMS_SORT_MODES:
                    self._data["albums_sort"] = alb_sort
                art_sort = raw.get("artists_sort")
                if art_sort in ARTISTS_SORT_MODES:
                    self._data["artists_sort"] = art_sort
                songs_sort = raw.get("songs_sort")
                if songs_sort in SONGS_SORT_MODES:
                    self._data["songs_sort"] = songs_sort
                playlist_sort = raw.get("playlist_sort")
                if playlist_sort in PLAYLIST_SORT_MODES:
                    self._data["playlist_sort"] = playlist_sort
                genres_sort = raw.get("genres_sort")
                if genres_sort in GENRES_SORT_MODES:
                    self._data["genres_sort"] = genres_sort
                if "music_folders" in raw and isinstance(raw["music_folders"], list):
                    folders: list[str] = []
                    seen: set[str] = set()
                    for entry in raw["music_folders"]:
                        if isinstance(entry, str) and entry.strip():
                            norm = str(Path(entry).expanduser())
                            if norm not in seen:
                                seen.add(norm)
                                folders.append(norm)
                    self._data["music_folders"] = folders
                if isinstance(raw.get("show_track_covers"), bool):
                    self._data["show_track_covers"] = raw["show_track_covers"]
                startup = raw.get("startup_view")
                if startup in STARTUP_VIEW_IDS:
                    self._data["startup_view"] = startup
                if isinstance(raw.get("background_playback"), bool):
                    self._data["background_playback"] = raw["background_playback"]
        except Exception as exc:
            logger.warning("Falha ao ler preferências %s: %s", self._path, exc)

    def _save(self) -> None:
        tmp_path = self._path.with_name(
            f".{self._path.name}.{threading.get_ident()}.tmp"
        )
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path.write_text(
                json.dumps(self._data, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp_path, self._path)
        except OSError as exc:
            logger.warning("Falha ao salvar preferências %s: %s", self._path, exc)
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    @property
    def library_order(self) -> list[str]:
        return list(self._data["library_order"])  # type: ignore[arg-type]

    @library_order.setter
    def library_order(self, order: list[str]) -> None:
        if set(order) == set(DEFAULT_LIBRARY_ORDER):
            self._data["library_order"] = list(order)
            self._save()

    @property
    def zoom_level(self) -> str:
        return str(self._data["zoom_level"])

    @zoom_level.setter
    def zoom_level(self, level: str) -> None:
        if level in ZOOM_LEVELS:
            self._data["zoom_level"] = level
            self._save()

    def get_view_zoom(self, view_key: str) -> str:
        mapping = self._data.get("view_zoom_levels")
        if isinstance(mapping, dict):
            val = mapping.get(view_key)
            if val in ZOOM_LEVELS:
                return str(val)
        return self.zoom_level

    def set_view_zoom(self, view_key: str, level: str) -> None:
        if level not in ZOOM_LEVELS:
            return
        mapping = self._data.get("view_zoom_levels")
        if not isinstance(mapping, dict):
            mapping = {}
            self._data["view_zoom_levels"] = mapping
        mapping[view_key] = level
        self._save()

    @property
    def albums_sort(self) -> str:
        return str(self._data["albums_sort"])

    @albums_sort.setter
    def albums_sort(self, mode: str) -> None:
        if mode in ALBUMS_SORT_MODES:
            self._data["albums_sort"] = mode
            self._save()

    @property
    def artists_sort(self) -> str:
        return str(self._data["artists_sort"])

    @artists_sort.setter
    def artists_sort(self, mode: str) -> None:
        if mode in ARTISTS_SORT_MODES:
            self._data["artists_sort"] = mode
            self._save()

    @property
    def songs_sort(self) -> str:
        return str(self._data["songs_sort"])

    @songs_sort.setter
    def songs_sort(self, mode: str) -> None:
        if mode in SONGS_SORT_MODES:
            self._data["songs_sort"] = mode
            self._save()

    @property
    def playlist_sort(self) -> str:
        return str(self._data["playlist_sort"])

    @playlist_sort.setter
    def playlist_sort(self, mode: str) -> None:
        if mode in PLAYLIST_SORT_MODES:
            self._data["playlist_sort"] = mode
            self._save()

    @property
    def genres_sort(self) -> str:
        return str(self._data["genres_sort"])

    @genres_sort.setter
    def genres_sort(self, mode: str) -> None:
        if mode in GENRES_SORT_MODES:
            self._data["genres_sort"] = mode
            self._save()

    @property
    def music_folders(self) -> list[str]:
        val = self._data.get("music_folders")
        if isinstance(val, list):
            return [str(p) for p in val]
        return [str(get_music_directory())]

    @music_folders.setter
    def music_folders(self, folders: list[str]) -> None:
        cleaned: list[str] = []
        seen: set[str] = set()
        for entry in folders:
            norm = str(Path(entry).expanduser())
            if norm and norm not in seen:
                seen.add(norm)
                cleaned.append(norm)
        self._data["music_folders"] = cleaned
        self._save()

    def add_music_folders(self, paths: list[str]) -> list[str]:
        current = self.music_folders
        seen = set(current)
        added: list[str] = []
        for p in paths:
            norm = str(Path(p).expanduser())
            if norm and norm not in seen:
                seen.add(norm)
                current.append(norm)
                added.append(norm)
        if added:
            self.music_folders = current
        return added

    def remove_music_folder(self, path: str) -> bool:
        norm = str(Path(path).expanduser())
        current = self.music_folders
        updated = [p for p in current if p != norm]
        if len(updated) != len(current):
            self.music_folders = updated
            return True
        return False

    @property
    def show_track_covers(self) -> bool:
        return bool(self._data.get("show_track_covers", True))

    @show_track_covers.setter
    def show_track_covers(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("show_track_covers") != flag:
            self._data["show_track_covers"] = flag
            self._save()

    @property
    def startup_view(self) -> str:
        val = str(self._data.get("startup_view") or "recent")
        return val if val in STARTUP_VIEW_IDS else "recent"

    @startup_view.setter
    def startup_view(self, view_id: str) -> None:
        if view_id in STARTUP_VIEW_IDS and self._data.get("startup_view") != view_id:
            self._data["startup_view"] = view_id
            self._save()

    @property
    def background_playback(self) -> bool:
        return bool(self._data.get("background_playback", False))

    @background_playback.setter
    def background_playback(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("background_playback") != flag:
            self._data["background_playback"] = flag
            self._save()
