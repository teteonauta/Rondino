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

from rondino.audio_effects import (
    CROSSFADE_MAX_SECONDS,
    CROSSFADE_MIN_SECONDS,
    EQ_PRESET_IDS,
    REPLAYGAIN_MODE_IDS,
    normalize_eq_bands,
)
from rondino.i18n import _
from rondino.scanner import get_music_directory

logger = logging.getLogger(__name__)

DEFAULT_LIBRARY_ORDER: list[str] = ["recent", "artists", "albums", "songs", "genres", "composers"]
ZOOM_LEVELS: tuple[str, ...] = ("small", "medium", "large")
ZOOM_LABELS: dict[str, str] = {
    "small": _("Small"),
    "medium": _("Medium"),
    "large": _("Large"),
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
COMPOSERS_SORT_MODES: tuple[str, ...] = ("name-asc", "name-desc", "albums-desc", "tracks-desc")
STARTUP_VIEW_OPTIONS: tuple[tuple[str, str], ...] = (
    ("home", _("Home")),
    ("recent", _("Recently Added")),
    ("albums", _("Albums")),
    ("songs", _("Songs")),
    ("artists", _("Artists")),
    ("genres", _("Genres")),
    ("composers", _("Composers")),
    ("all-playlists", _("All Playlists")),
)
STARTUP_VIEW_IDS: tuple[str, ...] = tuple(vid for vid, _lbl in STARTUP_VIEW_OPTIONS)


class PreferencesStore:
    """Persists sidebar item order, icon zoom level, and view sort modes."""

    def __init__(self) -> None:
        config_dir = Path(GLib.get_user_config_dir()) / "rondino"
        self._path = config_dir / "preferences.json"
        self._data: dict[str, object] = {
            "library_order": list(DEFAULT_LIBRARY_ORDER),
            "hidden_library_items": [],
            "zoom_level": "medium",
            "view_zoom_levels": {},
            "albums_sort": "title",
            "artists_sort": "name-asc",
            "songs_sort": "title-asc",
            "playlist_sort": "playlist-order",
            "genres_sort": "name-asc",
            "composers_sort": "name-asc",
            "music_folders": [str(get_music_directory())],
            "show_track_covers": True,
            "write_tags_to_files": True,
            "copy_on_drop": True,
            "service_lrclib": True,
            "service_betterlyrics": True,
            "service_unison": True,
            "service_lrcmux": True,
            "service_deezer": True,
            "service_itunes": True,
            "service_musicbrainz": True,
            "service_wikipedia": True,
            "startup_view": "recent",
            "background_playback": False,
            "restore_session_on_startup": True,
            "auto_scan_on_startup": True,
            "desktop_notifications": False,
            "animated_stage_backdrop": True,
            "show_audio_quality_badges": True,
            "show_content_rating_badges": True,
            "gapless_playback": True,
            "crossfade_enabled": False,
            "crossfade_seconds": 4,
            "sound_check": False,
            "replaygain_mode": "track",
            "eq_enabled": False,
            "eq_preset": "flat",
            "eq_bands": [0.0] * 10,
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
                hidden = raw.get("hidden_library_items")
                if isinstance(hidden, list):
                    valid_hidden: list[str] = []
                    for item in hidden:
                        if item in DEFAULT_LIBRARY_ORDER and item not in valid_hidden:
                            valid_hidden.append(item)
                    self._data["hidden_library_items"] = valid_hidden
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
                composers_sort = raw.get("composers_sort")
                if composers_sort in COMPOSERS_SORT_MODES:
                    self._data["composers_sort"] = composers_sort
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
                if isinstance(raw.get("write_tags_to_files"), bool):
                    self._data["write_tags_to_files"] = raw["write_tags_to_files"]
                startup = raw.get("startup_view")
                if startup == "retrospectiva":
                    startup = "home"
                if startup in STARTUP_VIEW_IDS:
                    self._data["startup_view"] = startup
                if isinstance(raw.get("background_playback"), bool):
                    self._data["background_playback"] = raw["background_playback"]
                for bkey in (
                    "copy_on_drop",
                    "service_lrclib",
                    "service_betterlyrics",
                    "service_unison",
                    "service_lrcmux",
                    "service_deezer",
                    "service_itunes",
                    "service_musicbrainz",
                    "service_wikipedia",
                    "restore_session_on_startup",
                    "auto_scan_on_startup",
                    "desktop_notifications",
                    "animated_stage_backdrop",
                    "show_audio_quality_badges",
                    "show_content_rating_badges",
                ):
                    if isinstance(raw.get(bkey), bool):
                        self._data[bkey] = raw[bkey]
                if isinstance(raw.get("gapless_playback"), bool):
                    self._data["gapless_playback"] = raw["gapless_playback"]
                if isinstance(raw.get("crossfade_enabled"), bool):
                    self._data["crossfade_enabled"] = raw["crossfade_enabled"]
                cf_sec = raw.get("crossfade_seconds")
                if isinstance(cf_sec, int) and not isinstance(cf_sec, bool):
                    self._data["crossfade_seconds"] = max(
                        CROSSFADE_MIN_SECONDS, min(CROSSFADE_MAX_SECONDS, cf_sec)
                    )
                if isinstance(raw.get("sound_check"), bool):
                    self._data["sound_check"] = raw["sound_check"]
                rg_mode = raw.get("replaygain_mode")
                if rg_mode in REPLAYGAIN_MODE_IDS:
                    self._data["replaygain_mode"] = rg_mode
                if isinstance(raw.get("eq_enabled"), bool):
                    self._data["eq_enabled"] = raw["eq_enabled"]
                eq_preset = raw.get("eq_preset")
                if eq_preset in EQ_PRESET_IDS:
                    self._data["eq_preset"] = eq_preset
                if "eq_bands" in raw:
                    self._data["eq_bands"] = normalize_eq_bands(raw.get("eq_bands"))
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
    def hidden_library_items(self) -> list[str]:
        val = self._data.get("hidden_library_items")
        if isinstance(val, list):
            return [x for x in val if x in DEFAULT_LIBRARY_ORDER]
        return []

    @hidden_library_items.setter
    def hidden_library_items(self, items: list[str]) -> None:
        cleaned: list[str] = []
        for item in items:
            if item in DEFAULT_LIBRARY_ORDER and item not in cleaned:
                cleaned.append(item)
        if self._data.get("hidden_library_items") != cleaned:
            self._data["hidden_library_items"] = cleaned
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
    def composers_sort(self) -> str:
        return str(self._data.get("composers_sort", "name-asc"))

    @composers_sort.setter
    def composers_sort(self, mode: str) -> None:
        if mode in COMPOSERS_SORT_MODES:
            self._data["composers_sort"] = mode
            self._save()

    @property
    def write_tags_to_files(self) -> bool:
        return bool(self._data.get("write_tags_to_files", True))

    @write_tags_to_files.setter
    def write_tags_to_files(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("write_tags_to_files") != flag:
            self._data["write_tags_to_files"] = flag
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

    @property
    def gapless_playback(self) -> bool:
        return bool(self._data.get("gapless_playback", True))

    @gapless_playback.setter
    def gapless_playback(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("gapless_playback") != flag:
            self._data["gapless_playback"] = flag
            self._save()

    @property
    def crossfade_enabled(self) -> bool:
        return bool(self._data.get("crossfade_enabled", False))

    @crossfade_enabled.setter
    def crossfade_enabled(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("crossfade_enabled") != flag:
            self._data["crossfade_enabled"] = flag
            self._save()

    @property
    def crossfade_seconds(self) -> int:
        raw = self._data.get("crossfade_seconds", 4)
        val = int(raw) if isinstance(raw, int) and not isinstance(raw, bool) else 4
        return max(CROSSFADE_MIN_SECONDS, min(CROSSFADE_MAX_SECONDS, val))

    @crossfade_seconds.setter
    def crossfade_seconds(self, seconds: int) -> None:
        clamped = max(CROSSFADE_MIN_SECONDS, min(CROSSFADE_MAX_SECONDS, int(seconds)))
        if self._data.get("crossfade_seconds") != clamped:
            self._data["crossfade_seconds"] = clamped
            self._save()

    @property
    def sound_check(self) -> bool:
        return bool(self._data.get("sound_check", False))

    @sound_check.setter
    def sound_check(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("sound_check") != flag:
            self._data["sound_check"] = flag
            self._save()

    @property
    def replaygain_mode(self) -> str:
        val = str(self._data.get("replaygain_mode") or "track")
        return val if val in REPLAYGAIN_MODE_IDS else "track"

    @replaygain_mode.setter
    def replaygain_mode(self, mode: str) -> None:
        if mode in REPLAYGAIN_MODE_IDS and self._data.get("replaygain_mode") != mode:
            self._data["replaygain_mode"] = mode
            self._save()

    @property
    def eq_enabled(self) -> bool:
        return bool(self._data.get("eq_enabled", False))

    @eq_enabled.setter
    def eq_enabled(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("eq_enabled") != flag:
            self._data["eq_enabled"] = flag
            self._save()

    @property
    def eq_preset(self) -> str:
        val = str(self._data.get("eq_preset") or "flat")
        return val if val in EQ_PRESET_IDS else "flat"

    @eq_preset.setter
    def eq_preset(self, preset_id: str) -> None:
        if preset_id in EQ_PRESET_IDS and self._data.get("eq_preset") != preset_id:
            self._data["eq_preset"] = preset_id
            self._save()

    @property
    def eq_bands(self) -> list[float]:
        return normalize_eq_bands(self._data.get("eq_bands"))

    @eq_bands.setter
    def eq_bands(self, bands: list[float]) -> None:
        norm = normalize_eq_bands(bands)
        if self._data.get("eq_bands") != norm:
            self._data["eq_bands"] = norm
            self._save()

    @property
    def restore_session_on_startup(self) -> bool:
        return bool(self._data.get("restore_session_on_startup", True))

    @restore_session_on_startup.setter
    def restore_session_on_startup(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("restore_session_on_startup") != flag:
            self._data["restore_session_on_startup"] = flag
            self._save()

    @property
    def auto_scan_on_startup(self) -> bool:
        return bool(self._data.get("auto_scan_on_startup", True))

    @auto_scan_on_startup.setter
    def auto_scan_on_startup(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("auto_scan_on_startup") != flag:
            self._data["auto_scan_on_startup"] = flag
            self._save()

    @property
    def desktop_notifications(self) -> bool:
        return bool(self._data.get("desktop_notifications", False))

    @desktop_notifications.setter
    def desktop_notifications(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("desktop_notifications") != flag:
            self._data["desktop_notifications"] = flag
            self._save()

    @property
    def animated_stage_backdrop(self) -> bool:
        return bool(self._data.get("animated_stage_backdrop", True))

    @animated_stage_backdrop.setter
    def animated_stage_backdrop(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("animated_stage_backdrop") != flag:
            self._data["animated_stage_backdrop"] = flag
            self._save()

    @property
    def show_audio_quality_badges(self) -> bool:
        return bool(self._data.get("show_audio_quality_badges", True))

    @show_audio_quality_badges.setter
    def show_audio_quality_badges(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("show_audio_quality_badges") != flag:
            self._data["show_audio_quality_badges"] = flag
            self._save()

    @property
    def show_content_rating_badges(self) -> bool:
        return bool(self._data.get("show_content_rating_badges", True))

    @show_content_rating_badges.setter
    def show_content_rating_badges(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("show_content_rating_badges") != flag:
            self._data["show_content_rating_badges"] = flag
            self._save()

    @property
    def copy_on_drop(self) -> bool:
        return bool(self._data.get("copy_on_drop", True))

    @copy_on_drop.setter
    def copy_on_drop(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("copy_on_drop") != flag:
            self._data["copy_on_drop"] = flag
            self._save()

    @property
    def service_lrclib(self) -> bool:
        return bool(self._data.get("service_lrclib", True))

    @service_lrclib.setter
    def service_lrclib(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("service_lrclib") != flag:
            self._data["service_lrclib"] = flag
            self._save()

    @property
    def service_betterlyrics(self) -> bool:
        return bool(self._data.get("service_betterlyrics", True))

    @service_betterlyrics.setter
    def service_betterlyrics(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("service_betterlyrics") != flag:
            self._data["service_betterlyrics"] = flag
            self._save()

    @property
    def service_unison(self) -> bool:
        return bool(self._data.get("service_unison", True))

    @service_unison.setter
    def service_unison(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("service_unison") != flag:
            self._data["service_unison"] = flag
            self._save()

    @property
    def service_lrcmux(self) -> bool:
        return bool(self._data.get("service_lrcmux", True))

    @service_lrcmux.setter
    def service_lrcmux(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("service_lrcmux") != flag:
            self._data["service_lrcmux"] = flag
            self._save()

    @property
    def service_deezer(self) -> bool:
        return bool(self._data.get("service_deezer", True))

    @service_deezer.setter
    def service_deezer(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("service_deezer") != flag:
            self._data["service_deezer"] = flag
            self._save()

    @property
    def service_itunes(self) -> bool:
        return bool(self._data.get("service_itunes", True))

    @service_itunes.setter
    def service_itunes(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("service_itunes") != flag:
            self._data["service_itunes"] = flag
            self._save()

    @property
    def service_musicbrainz(self) -> bool:
        return bool(self._data.get("service_musicbrainz", True))

    @service_musicbrainz.setter
    def service_musicbrainz(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("service_musicbrainz") != flag:
            self._data["service_musicbrainz"] = flag
            self._save()

    @property
    def service_wikipedia(self) -> bool:
        return bool(self._data.get("service_wikipedia", True))

    @service_wikipedia.setter
    def service_wikipedia(self, value: bool) -> None:
        flag = bool(value)
        if self._data.get("service_wikipedia") != flag:
            self._data["service_wikipedia"] = flag
            self._save()

    @property
    def has_any_metadata_service(self) -> bool:
        return self.service_deezer or self.service_itunes or self.service_musicbrainz

    @property
    def has_any_artist_service(self) -> bool:
        return self.service_deezer or self.service_wikipedia

    @property
    def has_any_lyrics_service(self) -> bool:
        return (
            self.service_betterlyrics
            or self.service_unison
            or self.service_lrcmux
            or self.service_lrclib
        )

    @property
    def has_any_word_lyrics_service(self) -> bool:
        return self.service_betterlyrics or self.service_unison or self.service_lrcmux

    @property
    def _session_path(self) -> Path:
        return self._path.with_name("session.json")

    def save_playback_session(
        self,
        *,
        uris: list[str],
        current_index: int,
        position: float,
        shuffle: bool,
        repeat_mode: str,
    ) -> None:
        """Atomically persist active playback queue window (capped at 500 tracks) for fast resume."""
        if not uris or current_index < 0 or current_index >= len(uris):
            try:
                self._session_path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        # Cap saved queue window around current_index so massive 20k+ queues serialize in <2ms
        start = max(0, current_index - 50)
        end = min(len(uris), start + 500)
        payload = {
            "uris": uris[start:end],
            "index": current_index - start,
            "position": max(0.0, float(position)),
            "shuffle": bool(shuffle),
            "repeat": str(repeat_mode),
        }
        tmp_path = self._session_path.with_name(
            f".{self._session_path.name}.{threading.get_ident()}.tmp"
        )
        try:
            self._session_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp_path, self._session_path)
        except OSError:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def load_playback_session(self) -> dict[str, object] | None:
        if not self._session_path.is_file():
            return None
        try:
            raw = json.loads(self._session_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("uris"), list):
                return raw
        except Exception:
            pass
        return None
