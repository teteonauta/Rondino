"""Central library state manager backed by local Music directories with metadata & history."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Callable

import gi

gi.require_version("GLib", "2.0")
gi.require_version("GObject", "2.0")
from gi.repository import GLib, GObject

from rondino.content_rating import normalize_content_rating
from rondino.models import Album, Playlist, Track
from rondino.scanner import (
    ScanResult,
    cache_cover_file,
    get_music_directory,
    group_tracks_into_albums,
    load_cached_library,
    scan_music_directories_incremental,
)
from rondino.smart_playlists import SmartPlaylistSpec, evaluate_smart_playlist

logger = logging.getLogger(__name__)
_UNSET = object()


def _is_strict_int(val: object) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _atomic_write_json(path: Path, payload: object) -> None:
    """Write JSON atomically via temp file + os.replace to prevent corruption on crash."""
    tmp_path = path.with_name(f".{path.name}.{threading.get_ident()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp_path, path)
    except OSError as exc:
        logger.warning("Falha ao salvar arquivo JSON %s: %s", path, exc)
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


class LibraryManager(GObject.Object):
    """Single source of truth for Rondino's local library, metadata, history, and playlists."""

    __gsignals__ = {
        "favorite-changed": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "track-updated": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "artist-updated": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "playlist-added": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "playlist-updated": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "playlist-removed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "library-reloaded": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "play-history-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, music_dirs: list[Path] | None = None) -> None:
        super().__init__()
        self._music_dirs: list[Path] = (
            [Path(d).expanduser() for d in music_dirs]
            if music_dirs is not None
            else [get_music_directory()]
        )
        config_dir = Path(GLib.get_user_config_dir()) / "rondino"
        self._state_path = config_dir / "playlists.json"
        self._metadata_path = config_dir / "metadata.json"

        self._meta_store: dict[str, object] = self._read_metadata_store()
        self._meta_dirty: bool = False
        self._meta_save_timer_id: int = 0

        self.albums: list[Album] = []
        self.tracks: list[Track] = []
        self.playlists: list[Playlist] = []
        self._albums_by_id: dict[str, Album] = {}
        self._tracks_by_uri: dict[str, Track] = {}
        self._playlists_by_id: dict[str, Playlist] = {}
        self._playlist_counter: int = 1
        self._scan_generation: int = 0
        self._initial_scan_completed: bool = False

        # Instant startup from disk index (zero blocking GStreamer calls);
        # then reconcile disk changes in a background thread.
        cached = load_cached_library(self._music_dirs)
        if cached is not None:
            self._initial_scan_completed = True
            self._apply_scan_result(cached, initial=True)
            self._start_background_sync(force_reload=False)
        else:
            # First-ever run: initialize empty playlists immediately so the window
            # appears instantly, then populate as soon as the background scan finishes.
            self._apply_scan_result(
                ScanResult(music_dirs=list(self._music_dirs), albums=[], tracks=[]),
                initial=True,
            )
            self._start_background_sync(force_reload=True)

    @property
    def music_dirs(self) -> list[Path]:
        return list(self._music_dirs)

    @property
    def music_dir(self) -> Path:
        return self._music_dirs[0] if self._music_dirs else get_music_directory()

    def set_music_dirs(self, dirs: list[Path]) -> int:
        """Replace configured music directories and rescan the library synchronously."""
        self._music_dirs = [Path(d).expanduser() for d in dirs]
        return self.rescan()

    def set_music_dirs_async(
        self,
        dirs: list[Path],
        on_done: Callable[[int], None] | None = None,
    ) -> None:
        """Replace configured music directories and rescan off the GTK main thread."""
        self._music_dirs = [Path(d).expanduser() for d in dirs]
        self.rescan_async(on_done=on_done)

    def rescan(self) -> int:
        """Rescan all configured Music directories synchronously."""
        if self._initial_scan_completed:
            self._save_playlists_state()
        self.flush_pending_saves()
        self._scan_generation += 1
        scan, _changed = scan_music_directories_incremental(self._music_dirs)
        self._initial_scan_completed = True
        self._apply_scan_result(scan, initial=False)
        self.emit("library-reloaded")
        return len(self.tracks)

    def rescan_async(self, on_done: Callable[[int], None] | None = None) -> None:
        """Rescan all configured Music directories without blocking the UI thread."""
        if self._initial_scan_completed:
            self._save_playlists_state()
        self.flush_pending_saves()
        self._start_background_sync(force_reload=True, on_done=on_done)

    def _start_background_sync(
        self,
        force_reload: bool,
        on_done: Callable[[int], None] | None = None,
    ) -> None:
        self._scan_generation += 1
        gen = self._scan_generation
        dirs = list(self._music_dirs)

        def _worker() -> None:
            scan, changed = scan_music_directories_incremental(dirs)

            def _apply_on_main() -> bool:
                if self._scan_generation != gen:
                    return False
                was_first = not self._initial_scan_completed
                self._initial_scan_completed = True
                if force_reload or changed or was_first:
                    self._apply_scan_result(scan, initial=False)
                    self.emit("library-reloaded")
                if on_done is not None:
                    try:
                        on_done(len(self.tracks))
                    except Exception as exc:
                        logger.debug("Erro no callback de rescan: %s", exc)
                return False

            GLib.idle_add(_apply_on_main)

        threading.Thread(target=_worker, name="rondino-lib-sync", daemon=True).start()

    def _rebuild_lookups(self) -> None:
        self._albums_by_id = {a.album_id: a for a in self.albums if a.album_id}
        self._tracks_by_uri = {t.uri: t for t in self.tracks if t.uri}

    def _resolve_live_track(self, track: Track) -> Track:
        """Return the current in-library Track matching `track` (handles post-reload references)."""
        if track.uri:
            live = self._tracks_by_uri.get(track.uri)
            if live is not None:
                return live
        return track

    def flush_pending_saves(self) -> None:
        """Immediately flush any debounced metadata changes to disk."""
        if self._meta_save_timer_id != 0:
            GLib.source_remove(self._meta_save_timer_id)
            self._meta_save_timer_id = 0
        if self._meta_dirty:
            self._save_metadata_store()

    def shutdown(self) -> None:
        """Flush all pending state atomically before application exit."""
        self.flush_pending_saves()

    # ------------------------------------------------------------------
    # Metadata, Play Count & Cover History persistence
    # ------------------------------------------------------------------

    def _read_metadata_store(self) -> dict[str, object]:
        default: dict[str, object] = {
            "tracks": {},
            "play_counts": {},
            "last_played": {},
            "recent_history": [],
            "cover_history": {},
            "artist_profiles": {},
        }
        if not self._metadata_path.is_file():
            return default
        try:
            raw = json.loads(self._metadata_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {
                    "tracks": dict(raw.get("tracks", {}))
                    if isinstance(raw.get("tracks"), dict)
                    else {},
                    "play_counts": dict(raw.get("play_counts", {}))
                    if isinstance(raw.get("play_counts"), dict)
                    else {},
                    "last_played": dict(raw.get("last_played", {}))
                    if isinstance(raw.get("last_played"), dict)
                    else {},
                    "recent_history": list(raw.get("recent_history", []))
                    if isinstance(raw.get("recent_history"), list)
                    else [],
                    "cover_history": dict(raw.get("cover_history", {}))
                    if isinstance(raw.get("cover_history"), dict)
                    else {},
                    "artist_profiles": dict(raw.get("artist_profiles", {}))
                    if isinstance(raw.get("artist_profiles"), dict)
                    else {},
                }
        except Exception as exc:
            logger.warning("Falha ao ler metadados %s: %s", self._metadata_path, exc)
        return default

    def _save_metadata_store(self) -> None:
        if self._meta_save_timer_id != 0:
            GLib.source_remove(self._meta_save_timer_id)
            self._meta_save_timer_id = 0
        self._meta_dirty = False
        _atomic_write_json(self._metadata_path, self._meta_store)

    def _schedule_metadata_save(self, delay_ms: int = 1200) -> None:
        """Coalesce frequent play-history writes without blocking every track transition."""
        self._meta_dirty = True
        if self._meta_save_timer_id != 0:
            return

        def _flush() -> bool:
            self._meta_save_timer_id = 0
            if self._meta_dirty:
                self._save_metadata_store()
            return False

        self._meta_save_timer_id = GLib.timeout_add(delay_ms, _flush)

    def _apply_saved_metadata(self, tracks: list[Track]) -> None:
        overrides = self._meta_store["tracks"]
        play_counts = self._meta_store["play_counts"]
        last_played = self._meta_store.setdefault("last_played", {})
        file_exists_cache: dict[str, bool] = {}

        def _exists(p: str) -> bool:
            res = file_exists_cache.get(p)
            if res is None:
                res = os.path.isfile(p)
                file_exists_cache[p] = res
            return res

        for track in tracks:
            if not track.uri:
                continue
            orig_cover = track.cover_path
            saved_pc = play_counts.get(track.uri)
            if _is_strict_int(saved_pc) and saved_pc >= 0:
                track.play_count = saved_pc
            saved_lp = last_played.get(track.uri)
            if _is_strict_int(saved_lp) and saved_lp > 0:
                track.last_played_at = saved_lp

            ov = overrides.get(track.uri)
            if isinstance(ov, dict):
                if isinstance(ov.get("title"), str) and ov["title"].strip():
                    track.title = ov["title"].strip()
                if isinstance(ov.get("artist"), str) and ov["artist"].strip():
                    track.artist = ov["artist"].strip()
                if "album_artist" in ov and isinstance(ov["album_artist"], str):
                    track.album_artist = ov["album_artist"].strip()
                if isinstance(ov.get("album"), str) and ov["album"].strip():
                    track.album = ov["album"].strip()
                if "composer" in ov and isinstance(ov["composer"], str):
                    track.composer = ov["composer"].strip()
                if "genre" in ov and isinstance(ov["genre"], str):
                    track.genre = ov["genre"].strip()
                if _is_strict_int(ov.get("year")):
                    track.year = max(0, ov["year"])
                if _is_strict_int(ov.get("track_number")):
                    track.track_number = max(1, ov["track_number"])
                if _is_strict_int(ov.get("disc_number")):
                    track.disc_number = max(1, ov["disc_number"])
                if isinstance(ov.get("is_compilation"), bool):
                    track.is_compilation = ov["is_compilation"]
                if "content_rating" in ov:
                    track.content_rating = normalize_content_rating(ov.get("content_rating"))
                if ov.get("cover_removed"):
                    track.cover_path = ""
                    track.cover_id = "no-cover"
                elif isinstance(ov.get("cover_path"), str) and ov["cover_path"]:
                    if _exists(ov["cover_path"]):
                        track.cover_path = ov["cover_path"]
                if "synced_lyrics" in ov and isinstance(ov["synced_lyrics"], list):
                    track.synced_lyrics = [
                        (float(p[0]), str(p[1]))
                        for p in ov["synced_lyrics"]
                        if isinstance(p, (list, tuple)) and len(p) == 2
                    ]
                if "plain_lyrics" in ov and isinstance(ov["plain_lyrics"], str):
                    track.plain_lyrics = ov["plain_lyrics"]

            if orig_cover and _exists(orig_cover):
                self._seed_cover_history_key(track.uri, orig_cover)

    def _seed_cover_history_key(self, key: str, cover_path: str) -> None:
        if not key or not cover_path:
            return
        hist_map = self._meta_store["cover_history"]
        entry = hist_map.get(key)
        if not isinstance(entry, dict):
            entry = {"items": [], "deleted": []}
            hist_map[key] = entry
        deleted = set(entry.get("deleted", []))
        items: list[str] = [p for p in entry.get("items", []) if isinstance(p, str)]
        if cover_path not in deleted and cover_path not in items:
            items.append(cover_path)
            entry["items"] = items

    def _history_keys_for_track(self, track: Track) -> list[str]:
        keys: list[str] = []
        if track.album_id:
            keys.append(f"album:{track.album_id}")
        if track.uri:
            keys.append(track.uri)
        return keys

    def get_cover_history(self, track: Track) -> list[str]:
        """Return deduplicated list of existing historical cover image paths for track/album."""
        hist_map = self._meta_store["cover_history"]
        result: list[str] = []
        seen: set[str] = set()

        for key in self._history_keys_for_track(track):
            entry = hist_map.get(key)
            if isinstance(entry, dict):
                for p in entry.get("items", []):
                    if isinstance(p, str) and p not in seen and Path(p).is_file():
                        seen.add(p)
                        result.append(p)

        # Also include current cover if present and not yet listed
        if track.cover_path and track.cover_path not in seen and Path(track.cover_path).is_file():
            result.insert(0, track.cover_path)
        return result

    def add_cover_to_history(
        self, track: Track, cover_path: str, apply_to_album: bool = True
    ) -> str:
        """Cache `cover_path` and record it in the cover history for the track/album."""
        if not cover_path:
            return ""
        cached = cache_cover_file(cover_path)
        if not cached:
            return ""

        hist_map = self._meta_store["cover_history"]
        keys = [track.uri] if track.uri else []
        if apply_to_album and track.album_id:
            keys.append(f"album:{track.album_id}")

        for key in keys:
            entry = hist_map.get(key)
            if not isinstance(entry, dict):
                entry = {"items": [], "deleted": []}
                hist_map[key] = entry
            deleted = [p for p in entry.get("deleted", []) if p != cached]
            items = [p for p in entry.get("items", []) if isinstance(p, str) and p != cached]
            items.insert(0, cached)
            entry["items"] = items[:16]
            entry["deleted"] = deleted

        self._save_metadata_store()
        return cached

    def remove_cover_from_history(self, track: Track, cover_path: str) -> None:
        """Remove a cover from the track & album history so it won't reappear."""
        if not cover_path:
            return
        hist_map = self._meta_store["cover_history"]
        for key in self._history_keys_for_track(track):
            entry = hist_map.get(key)
            if not isinstance(entry, dict):
                entry = {"items": [], "deleted": []}
                hist_map[key] = entry
            entry["items"] = [p for p in entry.get("items", []) if p != cover_path]
            deleted = list(entry.get("deleted", []))
            if cover_path not in deleted:
                deleted.append(cover_path)
            entry["deleted"] = deleted
        self._save_metadata_store()

    def _is_track_in_latest_recent_playlist(self, track: Track) -> bool:
        """Check whether the most recent history entry is a playlist containing `track`."""
        history = self._meta_store.get("recent_history", [])
        if not isinstance(history, list) or not history:
            return False
        top = history[0]
        if not isinstance(top, dict) or top.get("kind") != "playlist":
            return False
        pl = self._playlists_by_id.get(str(top.get("id") or ""))
        if pl is None:
            return False
        return any(
            (track.uri and t.uri == track.uri) or t.track_id == track.track_id
            for t in pl.tracks
        )

    def record_play(self, track: Track) -> int:
        """Increment and persist the play count and reactively refresh smart playlists."""
        live = self._resolve_live_track(track)
        now = int(time.time())
        new_count = max(0, live.play_count) + 1
        live.play_count = new_count
        live.last_played_at = now
        if live is not track:
            track.play_count = new_count
            track.last_played_at = now
        if live.uri:
            self._meta_store["play_counts"][live.uri] = new_count
            self._meta_store.setdefault("last_played", {})[live.uri] = now
            if not self._is_track_in_latest_recent_playlist(live):
                self._push_recent_history(
                    "album" if live.album_id else "track",
                    live.album_id or live.uri,
                    now,
                )
            self._schedule_metadata_save()
        self.reevaluate_smart_playlists()
        self.emit("play-history-changed")
        return new_count

    def record_recent_playback(
        self,
        track: Track | None = None,
        playlist: Playlist | None = None,
    ) -> None:
        """Record a recently started album, playlist, or track for the Home 'Tocados Recentemente' shelf."""
        now = int(time.time())
        changed = False
        if playlist is not None and playlist.playlist_id:
            self._push_recent_history("playlist", playlist.playlist_id, now)
            changed = True
        if track is not None:
            live = self._resolve_live_track(track)
            live.last_played_at = now
            if live is not track:
                track.last_played_at = now
            if live.uri:
                self._meta_store.setdefault("last_played", {})[live.uri] = now
            if playlist is None and not self._is_track_in_latest_recent_playlist(live):
                if live.album_id:
                    self._push_recent_history("album", live.album_id, now)
                elif live.uri:
                    self._push_recent_history("track", live.uri, now)
            changed = True
        if changed:
            self._schedule_metadata_save()
            self.emit("play-history-changed")

    def _push_recent_history(self, kind: str, item_id: str, ts: int) -> None:
        if not item_id:
            return
        history: list[dict] = self._meta_store.setdefault("recent_history", [])
        filtered = [
            e
            for e in history
            if isinstance(e, dict)
            and not (e.get("kind") == kind and e.get("id") == item_id)
        ]
        filtered.insert(0, {"kind": kind, "id": item_id, "ts": ts})
        self._meta_store["recent_history"] = filtered[:40]

    def get_recently_played(self, limit: int = 16) -> list[tuple[str, Album | Playlist | Track]]:
        """Resolve MRU playback history entries to live Album, Playlist, or Track objects."""
        albums_by_id = self._albums_by_id
        tracks_by_uri = self._tracks_by_uri
        history = self._meta_store.get("recent_history", [])
        results: list[tuple[str, Album | Playlist | Track]] = []
        seen: set[tuple[str, str]] = set()

        if isinstance(history, list):
            for entry in history:
                if not isinstance(entry, dict):
                    continue
                kind = str(entry.get("kind") or "")
                item_id = str(entry.get("id") or "")
                if not kind or not item_id or (kind, item_id) in seen:
                    continue
                obj: Album | Playlist | Track | None = None
                if kind == "album":
                    obj = albums_by_id.get(item_id)
                elif kind == "playlist":
                    pl = self._playlists_by_id.get(item_id)
                    if pl is not None and pl.tracks:
                        obj = pl
                elif kind == "track":
                    obj = tracks_by_uri.get(item_id)
                if obj is not None:
                    seen.add((kind, item_id))
                    results.append((kind, obj))
                    if len(results) >= limit:
                        return results

        # Fallback: derive from tracks that have play_count > 0 if recent_history is empty
        if not results:
            played_tracks = [t for t in self.tracks if t.play_count > 0 or t.last_played_at > 0]
            played_tracks.sort(key=lambda t: (t.last_played_at, t.play_count), reverse=True)
            for trk in played_tracks:
                alb = albums_by_id.get(trk.album_id)
                if alb is not None and ("album", alb.album_id) not in seen:
                    seen.add(("album", alb.album_id))
                    results.append(("album", alb))
                    if len(results) >= limit:
                        break
        return results

    def get_most_played_albums(self, limit: int = 8) -> list[Album]:
        """Return albums ranked by total play count across their tracks."""
        scored: list[tuple[int, int, Album]] = []
        for alb in self.albums:
            plays = sum(t.play_count for t in alb.tracks)
            if plays > 0:
                latest = max((t.last_played_at for t in alb.tracks), default=0)
                scored.append((plays, latest, alb))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in scored[:limit]]

    def get_rediscovery_albums(
        self,
        exclude_album_ids: set[str] | None = None,
        limit: int = 12,
    ) -> list[Album]:
        """Return previously played albums that haven't been played recently (oldest last_played first)."""
        excluded = exclude_album_ids or set()
        candidates: list[tuple[int, int, Album]] = []
        for alb in self.albums:
            if alb.album_id in excluded:
                continue
            plays = sum(t.play_count for t in alb.tracks)
            if plays > 0:
                last_ts = max((t.last_played_at for t in alb.tracks), default=0)
                candidates.append((last_ts, -plays, alb))
        candidates.sort(key=lambda item: (item[0], item[1]))
        return [item[2] for item in candidates[:limit]]

    # ------------------------------------------------------------------
    # Artist Profiles (Custom Name, Photo & Description)
    # ------------------------------------------------------------------

    def get_artist_profile(self, artist_name: str) -> dict[str, str]:
        profiles = self._meta_store.setdefault("artist_profiles", {})
        raw = profiles.get(artist_name)
        if not isinstance(raw, dict):
            return {"photo_path": "", "description": ""}
        photo = str(raw.get("photo_path") or "")
        if photo and not Path(photo).is_file():
            photo = ""
        return {
            "photo_path": photo,
            "description": str(raw.get("description") or ""),
        }

    def update_artist_profile(
        self,
        old_name: str,
        new_name: str,
        photo_path: str,
        description: str,
    ) -> str:
        """Update artist name, custom photo, and description; rename tracks/albums if renamed."""
        clean_new = new_name.strip() or old_name
        cached_photo = cache_cover_file(photo_path) if photo_path else ""
        clean_desc = description.strip()

        profiles = self._meta_store.setdefault("artist_profiles", {})
        if clean_new != old_name and old_name in profiles:
            profiles.pop(old_name, None)

        if cached_photo or clean_desc:
            profiles[clean_new] = {
                "photo_path": cached_photo,
                "description": clean_desc,
            }
        else:
            profiles.pop(clean_new, None)

        renamed = clean_new != old_name
        if renamed:
            old_cf = old_name.casefold()
            for track in self.tracks:
                changed = False
                if track.artist.casefold() == old_cf:
                    track.artist = clean_new
                    changed = True
                if track.album_artist and track.album_artist.casefold() == old_cf:
                    track.album_artist = clean_new
                    changed = True
                if changed:
                    self._persist_track_override(
                        track, cover_removed=(track.cover_id == "no-cover" and not track.cover_path)
                    )
            self.albums = group_tracks_into_albums(self.tracks)
            self._rebuild_lookups()

        self._save_metadata_store()

        if renamed:
            self.reevaluate_smart_playlists()
            self.emit("library-reloaded")

        self.emit("artist-updated", clean_new)
        return clean_new

    # ------------------------------------------------------------------
    # Library loading & playlist state
    # ------------------------------------------------------------------

    def _apply_scan_result(self, scan: ScanResult, initial: bool) -> None:
        self._music_dirs = scan.music_dirs
        self.tracks = scan.tracks

        self._apply_saved_metadata(self.tracks)
        self.albums = group_tracks_into_albums(self.tracks)
        self._rebuild_lookups()

        # Also seed album-level cover history for existing embedded/folder covers
        seen_alb_covers: dict[str, bool] = {}
        for alb in self.albums:
            cp = alb.cover_path
            if cp:
                ok = seen_alb_covers.get(cp)
                if ok is None:
                    ok = os.path.isfile(cp)
                    seen_alb_covers[cp] = ok
                if ok:
                    self._seed_cover_history_key(f"album:{alb.album_id}", cp)

        tracks_by_uri: dict[str, Track] = {t.uri: t for t in self.tracks if t.uri}
        saved = self._read_playlists_state()

        fav_uris = set(saved.get("favorites", []))
        fav_tracks: list[Track] = []
        for track in self.tracks:
            if track.uri in fav_uris:
                track.is_favorite = True
                fav_tracks.append(track)

        if initial or not self.playlists:
            favorites_pl = Playlist(
                playlist_id="pl-favoritas",
                name="Favoritas",
                description="Suas músicas favoritas",
                cover_id="pl-favoritas",
                cover_path="",
                is_favorites=True,
                tracks=fav_tracks,
            )
            self.playlists = [favorites_pl]
            self._playlists_by_id = {favorites_pl.playlist_id: favorites_pl}

            max_num = 0
            for item in saved.get("playlists", []):
                pid = str(item.get("playlist_id") or "").strip()
                name = str(item.get("name") or "").strip()
                if not pid or not name or pid == "pl-favoritas":
                    continue
                if pid.startswith("pl-custom-"):
                    try:
                        max_num = max(max_num, int(pid.rsplit("-", 1)[1]))
                    except ValueError:
                        pass
                pl_tracks = [
                    tracks_by_uri[u]
                    for u in item.get("track_uris", [])
                    if isinstance(u, str) and u in tracks_by_uri
                ]
                pl = Playlist(
                    playlist_id=pid,
                    name=name,
                    description=str(item.get("description") or ""),
                    cover_id=str(item.get("cover_id") or pid),
                    cover_path=str(item.get("cover_path") or ""),
                    is_favorites=False,
                    tracks=pl_tracks,
                )
                self.playlists.append(pl)
                self._playlists_by_id[pid] = pl

            for item in saved.get("smart_playlists", []):
                pid = str(item.get("playlist_id") or "").strip()
                name = str(item.get("name") or "").strip()
                if not pid or not name or pid == "pl-favoritas" or pid in self._playlists_by_id:
                    continue
                if pid.startswith(("pl-custom-", "pl-smart-")):
                    try:
                        max_num = max(max_num, int(pid.rsplit("-", 1)[1]))
                    except ValueError:
                        pass
                spec = SmartPlaylistSpec.from_dict(item.get("smart_spec", {}))
                pl_tracks = evaluate_smart_playlist(spec, self.tracks, seed_key=pid)
                pl = Playlist(
                    playlist_id=pid,
                    name=name,
                    description=str(item.get("description") or ""),
                    cover_id=str(item.get("cover_id") or pid),
                    cover_path=str(item.get("cover_path") or ""),
                    is_favorites=False,
                    is_smart=True,
                    smart_spec=spec,
                    tracks=pl_tracks,
                )
                self.playlists.append(pl)
                self._playlists_by_id[pid] = pl

            self._playlist_counter = max_num + 1
        else:
            fav_pl = self.favorites_playlist
            if fav_pl is not None:
                fav_pl.tracks = fav_tracks
                self.emit("playlist-updated", fav_pl)

            saved_by_id = {
                str(item.get("playlist_id") or ""): item for item in saved.get("playlists", [])
            }
            for pl in self.playlists:
                if pl.is_favorites:
                    continue
                if pl.is_smart and isinstance(pl.smart_spec, SmartPlaylistSpec):
                    pl.tracks = evaluate_smart_playlist(
                        pl.smart_spec, self.tracks, seed_key=pl.playlist_id
                    )
                    self.emit("playlist-updated", pl)
                    continue
                item = saved_by_id.get(pl.playlist_id)
                if item is not None:
                    pl.tracks = [
                        tracks_by_uri[u]
                        for u in item.get("track_uris", [])
                        if isinstance(u, str) and u in tracks_by_uri
                    ]
                else:
                    pl.tracks = [tracks_by_uri[t.uri] for t in pl.tracks if t.uri in tracks_by_uri]
                self.emit("playlist-updated", pl)

    def _read_playlists_state(self) -> dict:
        if not self._state_path.is_file():
            return {}
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception as exc:
            logger.warning("Falha ao ler playlists %s: %s", self._state_path, exc)
            return {}

    def _save_playlists_state(self) -> None:
        # Before initial scan completes on a cold start, self.tracks is empty; preserve
        # previously saved URIs on disk instead of accidentally wiping them.
        existing = self._read_playlists_state() if not self._initial_scan_completed else {}
        existing_pl_uris: dict[str, list[str]] = {
            str(item.get("playlist_id") or ""): list(item.get("track_uris", []))
            for item in existing.get("playlists", [])
            if isinstance(item, dict)
        }
        favorites = (
            [t.uri for t in self.tracks if t.is_favorite and t.uri]
            if self._initial_scan_completed
            else list(existing.get("favorites", []))
        )
        payload: dict[str, object] = {
            "favorites": favorites,
            "playlists": [
                {
                    "playlist_id": pl.playlist_id,
                    "name": pl.name,
                    "description": pl.description,
                    "cover_id": pl.cover_id,
                    "cover_path": pl.cover_path,
                    "track_uris": (
                        [t.uri for t in pl.tracks if t.uri]
                        if (self._initial_scan_completed or pl.tracks)
                        else existing_pl_uris.get(pl.playlist_id, [])
                    ),
                }
                for pl in self.playlists
                if not pl.is_favorites and not pl.is_smart
            ],
            "smart_playlists": [
                {
                    "playlist_id": pl.playlist_id,
                    "name": pl.name,
                    "description": pl.description,
                    "cover_id": pl.cover_id,
                    "cover_path": pl.cover_path,
                    "smart_spec": pl.smart_spec.to_dict(),
                }
                for pl in self.playlists
                if pl.is_smart and isinstance(pl.smart_spec, SmartPlaylistSpec)
            ],
        }
        _atomic_write_json(self._state_path, payload)

    @property
    def favorites_playlist(self) -> Playlist | None:
        for pl in self.playlists:
            if pl.is_favorites:
                return pl
        return None

    def get_playlist(self, playlist_id: str) -> Playlist | None:
        return self._playlists_by_id.get(playlist_id)

    def get_user_playlists(self) -> list[Playlist]:
        """Return manually editable playlists where tracks can be freely added/removed."""
        return [pl for pl in self.playlists if not pl.is_favorites and not pl.is_smart]

    def reevaluate_smart_playlists(self, emit_signals: bool = True) -> None:
        """Recalculate all Smart Playlists and emit playlist-updated only for changed ones."""
        for pl in self.playlists:
            if not pl.is_smart or not isinstance(pl.smart_spec, SmartPlaylistSpec):
                continue
            new_tracks = evaluate_smart_playlist(
                pl.smart_spec, self.tracks, seed_key=pl.playlist_id
            )
            old_ids = [t.track_id for t in pl.tracks]
            new_ids = [t.track_id for t in new_tracks]
            if old_ids != new_ids:
                pl.tracks = new_tracks
                if emit_signals:
                    self.emit("playlist-updated", pl)

    def get_album(self, album_id: str) -> Album | None:
        return self._albums_by_id.get(album_id)

    def update_track_metadata(
        self,
        track: Track,
        title: str,
        artist: str,
        album_title: str,
        genre: str,
        year: int,
        track_number: int,
        cover_path: str,
        synced_lyrics: list[tuple[float, str]],
        plain_lyrics: str,
        album_artist: str = "",
        composer: str = "",
        disc_number: int = 1,
        is_compilation: bool = False,
        content_rating: object = _UNSET,
        apply_cover_to_album: bool = True,
    ) -> None:
        """Update track metadata, artwork (with history), lyrics, and regroup albums if needed."""
        track = self._resolve_live_track(track)
        old_group_sig = (
            track.album,
            track.album_artist,
            track.artist,
            track.disc_number,
            track.is_compilation,
        )

        if title.strip():
            track.title = title.strip()
        if artist.strip():
            track.artist = artist.strip()
        track.album_artist = album_artist.strip()
        if album_title.strip():
            track.album = album_title.strip()
        track.composer = composer.strip()
        track.genre = genre.strip()
        track.year = max(0, int(year))
        track.track_number = max(1, int(track_number))
        track.disc_number = max(1, int(disc_number))
        track.is_compilation = bool(is_compilation)
        if content_rating is not _UNSET:
            track.content_rating = normalize_content_rating(content_rating)
        track.synced_lyrics = list(synced_lyrics)
        track.plain_lyrics = plain_lyrics

        new_group_sig = (
            track.album,
            track.album_artist,
            track.artist,
            track.disc_number,
            track.is_compilation,
        )
        regrouped = new_group_sig != old_group_sig
        if regrouped:
            self.albums = group_tracks_into_albums(self.tracks)
            self._rebuild_lookups()

        target_album = self.get_album(track.album_id)

        cached_cover = ""
        if cover_path:
            cached_cover = self.add_cover_to_history(
                track, cover_path, apply_to_album=apply_cover_to_album
            )
            track.cover_path = cached_cover
            track.cover_id = track.album_id or "no-cover"
        else:
            track.cover_path = ""
            track.cover_id = "no-cover"

        # Save override for this track
        self._persist_track_override(track, cover_removed=(not bool(cached_cover)))

        if apply_cover_to_album and target_album is not None:
            target_album.cover_path = track.cover_path
            target_album.cover_id = track.cover_id
            for sibling in target_album.tracks:
                if sibling is track:
                    continue
                sibling.cover_path = track.cover_path
                sibling.cover_id = track.cover_id
                self._persist_track_override(sibling, cover_removed=(not bool(cached_cover)))

        self._save_metadata_store()

        if regrouped:
            self.emit("library-reloaded")

        self.reevaluate_smart_playlists()
        self.emit("track-updated", track)

    def _persist_track_override(self, track: Track, cover_removed: bool) -> None:
        if not track.uri:
            return
        self._meta_store["tracks"][track.uri] = {
            "title": track.title,
            "artist": track.artist,
            "album_artist": track.album_artist,
            "album": track.album,
            "composer": track.composer,
            "genre": track.genre,
            "year": track.year,
            "track_number": track.track_number,
            "disc_number": track.disc_number,
            "is_compilation": track.is_compilation,
            "content_rating": track.content_rating,
            "cover_path": track.cover_path,
            "cover_removed": cover_removed,
            "synced_lyrics": [[ts, txt] for ts, txt in track.synced_lyrics],
            "plain_lyrics": track.plain_lyrics,
        }

    # ------------------------------------------------------------------
    # Favorites
    # ------------------------------------------------------------------

    def toggle_favorite(self, track: Track) -> bool:
        """Toggle favorite status for a track and sync the 'Favoritas' playlist."""
        new_state = not track.is_favorite
        self.set_favorite(track, new_state)
        return new_state

    def set_favorite(self, track: Track, favorite: bool) -> None:
        live = self._resolve_live_track(track)
        if live.is_favorite == favorite and track.is_favorite == favorite:
            return
        live.is_favorite = favorite
        if live is not track:
            track.is_favorite = favorite
        fav_pl = self.favorites_playlist
        if fav_pl is not None:
            if favorite:
                if not any(t.track_id == live.track_id for t in fav_pl.tracks):
                    fav_pl.tracks.append(live)
            else:
                fav_pl.tracks = [t for t in fav_pl.tracks if t.track_id != live.track_id]
            self.emit("playlist-updated", fav_pl)
        self._save_playlists_state()
        self.reevaluate_smart_playlists()
        self.emit("favorite-changed", live)

    def set_tracks_favorite(self, tracks: list[Track], favorite: bool) -> int:
        """Mark or unmark a batch of tracks as favorite in one atomic update."""
        changed: list[Track] = []
        fav_pl = self.favorites_playlist
        for track in tracks:
            if track.is_favorite == favorite:
                continue
            track.is_favorite = favorite
            changed.append(track)
            if fav_pl is not None:
                if favorite:
                    if not any(t.track_id == track.track_id for t in fav_pl.tracks):
                        fav_pl.tracks.append(track)
                else:
                    fav_pl.tracks = [t for t in fav_pl.tracks if t.track_id != track.track_id]
        if not changed:
            return 0
        self._save_playlists_state()
        if fav_pl is not None:
            self.emit("playlist-updated", fav_pl)
        self.reevaluate_smart_playlists()
        for track in changed:
            self.emit("favorite-changed", track)
        return len(changed)

    # ------------------------------------------------------------------
    # Playlist CRUD
    # ------------------------------------------------------------------

    def create_playlist(
        self,
        name: str,
        description: str = "",
        cover_id: str = "",
        cover_path: str = "",
    ) -> Playlist:
        clean_name = name.strip() or f"Nova Playlist {self._playlist_counter}"
        playlist_id = f"pl-custom-{self._playlist_counter}"
        self._playlist_counter += 1

        playlist = Playlist(
            playlist_id=playlist_id,
            name=clean_name,
            description=description.strip(),
            cover_id=cover_id or playlist_id,
            cover_path=cover_path,
            is_favorites=False,
            tracks=[],
        )
        self.playlists.append(playlist)
        self._playlists_by_id[playlist_id] = playlist
        self._save_playlists_state()
        self.emit("playlist-added", playlist)
        return playlist

    def update_playlist(
        self,
        playlist: Playlist,
        name: str,
        description: str,
        cover_id: str,
        cover_path: str,
    ) -> None:
        if playlist.is_favorites or playlist.is_smart:
            return
        clean_name = name.strip()
        if clean_name:
            playlist.name = clean_name
        playlist.description = description.strip()
        playlist.cover_id = cover_id or playlist.playlist_id
        playlist.cover_path = cover_path
        self._save_playlists_state()
        self.emit("playlist-updated", playlist)

    def create_smart_playlist(
        self,
        name: str,
        smart_spec: SmartPlaylistSpec,
        description: str = "",
        cover_id: str = "",
        cover_path: str = "",
    ) -> Playlist:
        clean_name = name.strip() or f"Playlist Inteligente {self._playlist_counter}"
        playlist_id = f"pl-smart-{self._playlist_counter}"
        self._playlist_counter += 1

        spec_copy = smart_spec.clone()
        matched = evaluate_smart_playlist(spec_copy, self.tracks, seed_key=playlist_id)
        playlist = Playlist(
            playlist_id=playlist_id,
            name=clean_name,
            description=description.strip(),
            cover_id=cover_id or playlist_id,
            cover_path=cover_path,
            is_favorites=False,
            is_smart=True,
            smart_spec=spec_copy,
            tracks=matched,
        )
        self.playlists.append(playlist)
        self._playlists_by_id[playlist_id] = playlist
        self._save_playlists_state()
        self.emit("playlist-added", playlist)
        return playlist

    def update_smart_playlist(
        self,
        playlist: Playlist,
        name: str,
        smart_spec: SmartPlaylistSpec,
        description: str,
        cover_id: str,
        cover_path: str,
    ) -> None:
        if not playlist.is_smart:
            return
        clean_name = name.strip()
        if clean_name:
            playlist.name = clean_name
        playlist.description = description.strip()
        playlist.cover_id = cover_id or playlist.playlist_id
        playlist.cover_path = cover_path
        playlist.smart_spec = smart_spec.clone()
        playlist.tracks = evaluate_smart_playlist(
            playlist.smart_spec, self.tracks, seed_key=playlist.playlist_id
        )
        self._save_playlists_state()
        self.emit("playlist-updated", playlist)

    def delete_playlist(self, playlist: Playlist) -> bool:
        if playlist.is_favorites:
            return False
        pid = playlist.playlist_id
        if pid not in self._playlists_by_id:
            return False
        del self._playlists_by_id[pid]
        self.playlists = [p for p in self.playlists if p.playlist_id != pid]
        self._save_playlists_state()
        self.emit("playlist-removed", pid)
        return True

    def add_track_to_playlist(self, track: Track, playlist: Playlist) -> bool:
        if playlist.is_smart:
            return False
        if playlist.is_favorites:
            self.set_favorite(track, True)
            return True
        if any(t.track_id == track.track_id for t in playlist.tracks):
            return False
        playlist.tracks.append(track)
        self._save_playlists_state()
        self.emit("playlist-updated", playlist)
        return True

    def add_tracks_to_playlist(self, tracks: list[Track], playlist: Playlist) -> int:
        """Add multiple tracks to a playlist at once, skipping duplicates."""
        if playlist.is_smart:
            return 0
        if playlist.is_favorites:
            return self.set_tracks_favorite(tracks, True)
        existing_ids = {t.track_id for t in playlist.tracks}
        added = 0
        for track in tracks:
            if track.track_id not in existing_ids:
                playlist.tracks.append(track)
                existing_ids.add(track.track_id)
                added += 1
        if added > 0:
            self._save_playlists_state()
            self.emit("playlist-updated", playlist)
        return added

    def remove_track_from_playlist(self, track: Track, playlist: Playlist) -> bool:
        if playlist.is_smart:
            return False
        if playlist.is_favorites:
            self.set_favorite(track, False)
            return True
        before = len(playlist.tracks)
        playlist.tracks = [t for t in playlist.tracks if t.track_id != track.track_id]
        if len(playlist.tracks) != before:
            self._save_playlists_state()
            self.emit("playlist-updated", playlist)
            return True
        return False
