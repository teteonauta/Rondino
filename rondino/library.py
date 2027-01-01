"""Central library state manager backed by local Music directories with metadata & history."""

from __future__ import annotations

from collections import defaultdict
import gc
import hashlib
import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Callable

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("GObject", "2.0")
from gi.repository import Gio, GLib, GObject

from rondino.content_rating import normalize_content_rating
from rondino.i18n import _, n_
from rondino.models import Album, Playlist, PlaylistFolder, Track, natural_sort_key
from rondino.scanner import (
    ScanResult,
    cache_cover_file,
    format_lrc_rich,
    get_music_directory,
    get_rondino_library_dir,
    group_tracks_into_albums,
    load_cached_library,
    parse_lrc_rich,
    scan_music_directories_incremental,
)
from rondino.smart_playlists import SmartPlaylistSpec, evaluate_smart_playlist
from rondino.tag_writer import uri_to_local_path, write_track_tags_to_file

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
            json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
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
        "folders-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "library-reloaded": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "play-history-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(
        self,
        music_dirs: list[Path] | None = None,
        *,
        managed_dir: Path | None = None,
        auto_sync_on_startup: bool = True,
    ) -> None:
        super().__init__()
        self._music_dirs: list[Path] = (
            [Path(d).expanduser() for d in music_dirs]
            if music_dirs is not None
            else [get_music_directory()]
        )
        self._managed_dir: Path = (
            Path(managed_dir).expanduser()
            if managed_dir is not None
            else get_rondino_library_dir()
        )
        config_dir = Path(GLib.get_user_config_dir()) / "rondino"
        self._state_path = config_dir / "playlists.json"
        self._metadata_path = config_dir / "metadata.json"

        self._meta_store: dict[str, object] = self._read_metadata_store()
        self._meta_dirty: bool = False
        self._meta_save_timer_id: int = 0
        self._meta_io_lock = threading.Lock()

        self.albums: list[Album] = []
        self.tracks: list[Track] = []
        self.playlists: list[Playlist] = []
        self.folders: list[PlaylistFolder] = []
        self._albums_by_id: dict[str, Album] = {}
        self._tracks_by_uri: dict[str, Track] = {}
        self._playlists_by_id: dict[str, Playlist] = {}
        self._folders_by_id: dict[str, PlaylistFolder] = {}
        self._playlist_counter: int = 1
        self._folder_counter: int = 1
        self._scan_generation: int = 0
        self._initial_scan_completed: bool = False

        # Instant startup from disk index (zero blocking GStreamer calls);
        # optionally reconcile disk changes in a background thread.
        scan_dirs = self._effective_scan_dirs()
        cached = load_cached_library(scan_dirs)
        if cached is not None:
            self._initial_scan_completed = True
            self._apply_scan_result(cached, initial=True)
            if auto_sync_on_startup:
                self._start_background_sync(force_reload=False)
        else:
            # First-ever run: initialize empty playlists immediately so the window
            # appears instantly, then populate as soon as the background scan finishes.
            self._apply_scan_result(
                ScanResult(music_dirs=list(scan_dirs), albums=[], tracks=[]),
                initial=True,
            )
            self._start_background_sync(force_reload=True)

    @property
    def managed_library_dir(self) -> Path:
        return self._managed_dir

    def _effective_scan_dirs(self) -> list[Path]:
        """Return configured music folders plus Rondino's own managed folder (deduplicated)."""
        dirs = list(self._music_dirs)
        try:
            managed_res = self._managed_dir.resolve()
        except OSError:
            managed_res = self._managed_dir

        already_covered = False
        for d in dirs:
            try:
                d_res = d.resolve()
            except OSError:
                d_res = d
            if managed_res == d_res or d_res in managed_res.parents:
                already_covered = True
                break
        if not already_covered:
            dirs.append(self._managed_dir)
        return dirs

    @property
    def music_dirs(self) -> list[Path]:
        return list(self._music_dirs)

    @property
    def music_dir(self) -> Path:
        return self._music_dirs[0] if self._music_dirs else self._managed_dir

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
        """Rescan all configured Music directories plus Rondino's managed library synchronously."""
        if self._initial_scan_completed:
            self._save_playlists_state()
        self.flush_pending_saves()
        self._scan_generation += 1
        scan, _changed = scan_music_directories_incremental(self._effective_scan_dirs())
        self._initial_scan_completed = True
        self._apply_scan_result(scan, initial=False)
        self.emit("library-reloaded")
        return len(self.tracks)

    def rescan_async(self, on_done: Callable[[int], None] | None = None) -> None:
        """Rescan all configured Music directories plus Rondino's managed library asynchronously."""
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
        dirs = self._effective_scan_dirs()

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
            "skip_counts": {},
            "ratings": {},
            "playback_options": {},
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
                raw_tracks = raw.get("tracks", {})
                compact_tracks: dict[str, dict] = {}
                migrated = False
                if isinstance(raw_tracks, dict):
                    for uri, ov in raw_tracks.items():
                        if not isinstance(ov, dict):
                            continue
                        if "synced_lyrics" in ov or "word_synced_lyrics" in ov:
                            migrated = True
                            entry = {
                                k: v
                                for k, v in ov.items()
                                if k not in ("synced_lyrics", "word_synced_lyrics")
                            }
                            s_raw = ov.get("synced_lyrics")
                            w_raw = ov.get("word_synced_lyrics")
                            synced = (
                                [
                                    (float(p[0]), str(p[1]))
                                    for p in s_raw
                                    if isinstance(p, (list, tuple)) and len(p) == 2
                                ]
                                if isinstance(s_raw, list)
                                else []
                            )
                            words: list[list[tuple[float, float, str]]] = []
                            if isinstance(w_raw, list):
                                for ln in w_raw:
                                    if isinstance(ln, list):
                                        words.append(
                                            [
                                                (float(s[0]), float(s[1]), str(s[2]))
                                                for s in ln
                                                if isinstance(s, (list, tuple)) and len(s) == 3
                                            ]
                                        )
                                    else:
                                        words.append([])
                            entry["lrc_raw"] = format_lrc_rich(synced, words) if synced else ""
                            compact_tracks[uri] = entry
                        else:
                            compact_tracks[uri] = ov
                res = {
                    "tracks": compact_tracks,
                    "play_counts": dict(raw.get("play_counts", {}))
                    if isinstance(raw.get("play_counts"), dict)
                    else {},
                    "skip_counts": dict(raw.get("skip_counts", {}))
                    if isinstance(raw.get("skip_counts"), dict)
                    else {},
                    "ratings": dict(raw.get("ratings", {}))
                    if isinstance(raw.get("ratings"), dict)
                    else {},
                    "playback_options": dict(raw.get("playback_options", {}))
                    if isinstance(raw.get("playback_options"), dict)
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
                del raw
                if migrated:
                    gc.collect()
                    _atomic_write_json(self._metadata_path, res)
                return res
        except Exception as exc:
            logger.warning("Falha ao ler metadados %s: %s", self._metadata_path, exc)
        return default

    def _save_metadata_store(self) -> None:
        if self._meta_save_timer_id != 0:
            GLib.source_remove(self._meta_save_timer_id)
            self._meta_save_timer_id = 0
        self._meta_dirty = False
        with self._meta_io_lock:
            _atomic_write_json(self._metadata_path, self._meta_store)

    def _schedule_metadata_save(self, delay_ms: int = 1200) -> None:
        """Coalesce frequent play-history writes and flush off the GTK main thread."""
        self._meta_dirty = True
        if self._meta_save_timer_id != 0:
            return

        def _flush() -> bool:
            self._meta_save_timer_id = 0
            if not self._meta_dirty:
                return False
            self._meta_dirty = False
            try:
                raw_json = json.dumps(
                    self._meta_store, separators=(",", ":"), ensure_ascii=False
                )
            except Exception:
                self._save_metadata_store()
                return False

            path = self._metadata_path
            lock = self._meta_io_lock

            def _io_worker() -> None:
                with lock:
                    tmp_path = path.with_name(f".{path.name}.{threading.get_ident()}.tmp")
                    try:
                        path.parent.mkdir(parents=True, exist_ok=True)
                        tmp_path.write_text(raw_json, encoding="utf-8")
                        os.replace(tmp_path, path)
                    except OSError as exc:
                        logger.warning("Falha ao salvar %s: %s", path, exc)
                        try:
                            tmp_path.unlink(missing_ok=True)
                        except OSError:
                            pass

            threading.Thread(
                target=_io_worker, name="rondino-meta-io", daemon=True
            ).start()
            return False

        self._meta_save_timer_id = GLib.timeout_add(delay_ms, _flush)

    def _apply_saved_metadata(self, tracks: list[Track]) -> None:
        overrides = self._meta_store["tracks"]
        play_counts = self._meta_store["play_counts"]
        skip_counts = self._meta_store.setdefault("skip_counts", {})
        ratings = self._meta_store.setdefault("ratings", {})
        playback_opts = self._meta_store.setdefault("playback_options", {})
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
            saved_sc = skip_counts.get(track.uri)
            if _is_strict_int(saved_sc) and saved_sc >= 0:
                track.skip_count = saved_sc
            saved_rt = ratings.get(track.uri)
            if _is_strict_int(saved_rt):
                track.rating = max(0, min(5, saved_rt))
            saved_lp = last_played.get(track.uri)
            if _is_strict_int(saved_lp) and saved_lp > 0:
                track.last_played_at = saved_lp

            popt = playback_opts.get(track.uri)
            if isinstance(popt, dict):
                st = popt.get("start_time")
                if isinstance(st, (int, float)) and not isinstance(st, bool):
                    track.start_time = max(0.0, float(st))
                et = popt.get("end_time")
                if isinstance(et, (int, float)) and not isinstance(et, bool):
                    track.end_time = max(0.0, float(et))
                if isinstance(popt.get("remember_position"), bool):
                    track.remember_position = popt["remember_position"]
                sp = popt.get("saved_position")
                if isinstance(sp, (int, float)) and not isinstance(sp, bool):
                    track.saved_position = max(0.0, float(sp))
                if isinstance(popt.get("skip_when_shuffling"), bool):
                    track.skip_when_shuffling = popt["skip_when_shuffling"]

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
                if "lrc_raw" in ov and isinstance(ov["lrc_raw"], str):
                    if ov["lrc_raw"].strip():
                        p_sync, p_words, _p_plain = parse_lrc_rich(ov["lrc_raw"])
                        track.synced_lyrics = p_sync
                        track.word_synced_lyrics = p_words
                    else:
                        track.synced_lyrics = []
                        track.word_synced_lyrics = []
                else:
                    if "synced_lyrics" in ov and isinstance(ov["synced_lyrics"], list):
                        track.synced_lyrics = [
                            (float(p[0]), str(p[1]))
                            for p in ov["synced_lyrics"]
                            if isinstance(p, (list, tuple)) and len(p) == 2
                        ]
                    if "word_synced_lyrics" in ov and isinstance(ov["word_synced_lyrics"], list):
                        parsed_words: list[list[tuple[float, float, str]]] = []
                        for line in ov["word_synced_lyrics"]:
                            if isinstance(line, list):
                                parsed_words.append(
                                    [
                                        (float(seg[0]), float(seg[1]), str(seg[2]))
                                        for seg in line
                                        if isinstance(seg, (list, tuple)) and len(seg) == 3
                                    ]
                                )
                            else:
                                parsed_words.append([])
                        track.word_synced_lyrics = (
                            parsed_words if any(bool(w) for w in parsed_words) else []
                        )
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
        excluded_uris = set(self._meta_store.get("excluded_uris", []))
        if excluded_uris:
            self.tracks = [t for t in scan.tracks if t.uri not in excluded_uris]
        else:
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
            # Load saved Playlist Folders
            self.folders = []
            self._folders_by_id = {}
            max_folder_num = 0
            for fitem in saved.get("folders", []):
                if not isinstance(fitem, dict):
                    continue
                fid = str(fitem.get("folder_id") or "").strip()
                fname = str(fitem.get("name") or "").strip()
                if not fid or not fname or fid in self._folders_by_id:
                    continue
                if fid.startswith("folder-"):
                    try:
                        max_folder_num = max(max_folder_num, int(fid.rsplit("-", 1)[1]))
                    except ValueError:
                        pass
                folder = PlaylistFolder(
                    folder_id=fid,
                    name=fname,
                    expanded=bool(fitem.get("expanded", True)),
                )
                self.folders.append(folder)
                self._folders_by_id[fid] = folder
            self._folder_counter = max_folder_num + 1

            favorites_pl = Playlist(
                playlist_id="pl-favoritas",
                name=_("Favorites"),
                description=_("Tracks you marked as favorites"),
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
                raw_fid = str(item.get("folder_id") or "").strip()
                valid_fid = raw_fid if raw_fid in self._folders_by_id else ""
                pl = Playlist(
                    playlist_id=pid,
                    name=name,
                    description=str(item.get("description") or ""),
                    cover_id=str(item.get("cover_id") or pid),
                    cover_path=str(item.get("cover_path") or ""),
                    folder_id=valid_fid,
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
                raw_fid = str(item.get("folder_id") or "").strip()
                valid_fid = raw_fid if raw_fid in self._folders_by_id else ""
                pl = Playlist(
                    playlist_id=pid,
                    name=name,
                    description=str(item.get("description") or ""),
                    cover_id=str(item.get("cover_id") or pid),
                    cover_path=str(item.get("cover_path") or ""),
                    folder_id=valid_fid,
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
            "folders": [
                {
                    "folder_id": f.folder_id,
                    "name": f.name,
                    "expanded": bool(f.expanded),
                }
                for f in self.folders
            ],
            "playlists": [
                {
                    "playlist_id": pl.playlist_id,
                    "name": pl.name,
                    "description": pl.description,
                    "cover_id": pl.cover_id,
                    "cover_path": pl.cover_path,
                    "folder_id": pl.folder_id,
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
                    "folder_id": pl.folder_id,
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
        word_synced_lyrics: list[list[tuple[float, float, str]]] | None = None,
        album_artist: str = "",
        composer: str = "",
        disc_number: int = 1,
        is_compilation: bool = False,
        content_rating: object = _UNSET,
        rating: object = _UNSET,
        start_time: object = _UNSET,
        end_time: object = _UNSET,
        remember_position: object = _UNSET,
        skip_when_shuffling: object = _UNSET,
        reset_saved_position: bool = False,
        apply_cover_to_album: bool = True,
        write_to_file: bool = False,
        on_tags_written: Callable[[bool, str], None] | None = None,
    ) -> None:
        """Update track metadata, artwork, lyrics, rating, playback options, and optionally real file tags."""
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
        if rating is not _UNSET and isinstance(rating, int) and not isinstance(rating, bool):
            clamped_r = max(0, min(5, rating))
            track.rating = clamped_r
            if track.uri:
                self._meta_store.setdefault("ratings", {})[track.uri] = clamped_r

        if (
            start_time is not _UNSET
            or end_time is not _UNSET
            or remember_position is not _UNSET
            or skip_when_shuffling is not _UNSET
            or reset_saved_position
        ):
            if start_time is not _UNSET and isinstance(start_time, (int, float)):
                track.start_time = max(0.0, float(start_time))
            if end_time is not _UNSET and isinstance(end_time, (int, float)):
                track.end_time = max(0.0, float(end_time))
            if remember_position is not _UNSET:
                track.remember_position = bool(remember_position)
            if skip_when_shuffling is not _UNSET:
                track.skip_when_shuffling = bool(skip_when_shuffling)
            if reset_saved_position or not track.remember_position:
                track.saved_position = 0.0
            self._persist_playback_options(track)

        track.synced_lyrics = list(synced_lyrics)
        track.word_synced_lyrics = (
            [list(line) for line in word_synced_lyrics]
            if word_synced_lyrics is not None
            else []
        )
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

        updated_siblings: list[Track] = []
        if apply_cover_to_album and target_album is not None:
            target_album.cover_path = track.cover_path
            target_album.cover_id = track.cover_id
            for sibling in target_album.tracks:
                if sibling is track:
                    continue
                sibling.cover_path = track.cover_path
                sibling.cover_id = track.cover_id
                self._persist_track_override(sibling, cover_removed=(not bool(cached_cover)))
                updated_siblings.append(sibling)

        self._save_metadata_store()

        if regrouped:
            self.emit("library-reloaded")

        self.reevaluate_smart_playlists()
        self.emit("track-updated", track)

        if write_to_file and track.uri:
            targets = [track, *updated_siblings]

            def _write_worker() -> None:
                ok_main, msg_main = write_track_tags_to_file(targets[0])
                for sib in targets[1:]:
                    write_track_tags_to_file(sib)
                if on_tags_written is not None:
                    GLib.idle_add(lambda: (on_tags_written(ok_main, msg_main), False)[1])

            threading.Thread(
                target=_write_worker,
                name="rondino-tag-writer",
                daemon=True,
            ).start()

    def update_tracks_lyrics_batch(
        self,
        items: list[
            tuple[Track, list[tuple[float, str]], str]
            | tuple[Track, list[tuple[float, str]], list[list[tuple[float, float, str]]], str]
        ],
        *,
        write_to_file: bool = False,
    ) -> int:
        """Update only synced/word-synced/plain lyrics for tracks without touching other tags or covers."""
        if not items:
            return 0

        tracks_meta = self._meta_store.setdefault("tracks", {})
        updated_tracks: list[Track] = []

        for item in items:
            if len(item) == 4:
                raw_track, synced_lyrics, word_lyrics, plain_lyrics = item
            else:
                raw_track, synced_lyrics, plain_lyrics = item
                word_lyrics = []

            live = self._resolve_live_track(raw_track)
            live.synced_lyrics = list(synced_lyrics)
            live.word_synced_lyrics = [list(line) for line in word_lyrics] if word_lyrics else []
            live.plain_lyrics = str(plain_lyrics or "")
            if live is not raw_track:
                raw_track.synced_lyrics = list(synced_lyrics)
                raw_track.word_synced_lyrics = (
                    [list(line) for line in word_lyrics] if word_lyrics else []
                )
                raw_track.plain_lyrics = str(plain_lyrics or "")

            if live.uri:
                entry = dict(tracks_meta.get(live.uri, {}))
                entry.pop("synced_lyrics", None)
                entry.pop("word_synced_lyrics", None)
                entry["lrc_raw"] = (
                    format_lrc_rich(live.synced_lyrics, live.word_synced_lyrics)
                    if live.synced_lyrics
                    else ""
                )
                entry["plain_lyrics"] = live.plain_lyrics
                tracks_meta[live.uri] = entry

            updated_tracks.append(live)

        self._save_metadata_store()
        self.reevaluate_smart_playlists()

        for trk in updated_tracks:
            self.emit("track-updated", trk)

        if write_to_file:
            write_targets = [t for t in updated_tracks if t.uri]
            if write_targets:
                def _write_lyrics_worker() -> None:
                    for trk in write_targets:
                        try:
                            ok, msg = write_track_tags_to_file(trk)
                            if not ok:
                                logger.warning("Falha ao gravar letra em %s: %s", trk.uri, msg)
                        except Exception as exc:
                            logger.warning("Erro ao gravar letra em %s: %s", trk.uri, exc)

                threading.Thread(
                    target=_write_lyrics_worker,
                    name="rondino-lyrics-tag-writer",
                    daemon=True,
                ).start()

        return len(updated_tracks)

    def update_track_lyrics(
        self,
        track: Track,
        synced_lyrics: list[tuple[float, str]],
        plain_lyrics: str,
        *,
        word_synced_lyrics: list[list[tuple[float, float, str]]] | None = None,
        write_to_file: bool = False,
    ) -> None:
        """Update only synced/word-synced/plain lyrics for a single track without altering cover/tags."""
        self.update_tracks_lyrics_batch(
            [(track, synced_lyrics, word_synced_lyrics or [], plain_lyrics)],
            write_to_file=write_to_file,
        )

    def _persist_playback_options(self, track: Track) -> None:
        if not track.uri:
            return
        opts_map = self._meta_store.setdefault("playback_options", {})
        if (
            track.start_time <= 0.0
            and track.end_time <= 0.0
            and not track.remember_position
            and track.saved_position <= 0.0
            and not track.skip_when_shuffling
        ):
            opts_map.pop(track.uri, None)
        else:
            opts_map[track.uri] = {
                "start_time": round(track.start_time, 2),
                "end_time": round(track.end_time, 2),
                "remember_position": bool(track.remember_position),
                "saved_position": round(track.saved_position, 2),
                "skip_when_shuffling": bool(track.skip_when_shuffling),
            }

    def set_track_rating(self, track: Track, rating: int) -> int:
        """Set a track's 0..5 star rating, persist it, and update Smart Playlists."""
        live = self._resolve_live_track(track)
        clamped = max(0, min(5, int(rating)))
        live.rating = clamped
        if live is not track:
            track.rating = clamped
        if live.uri:
            ratings = self._meta_store.setdefault("ratings", {})
            if clamped > 0:
                ratings[live.uri] = clamped
            else:
                ratings.pop(live.uri, None)
            self._save_metadata_store()
        self.reevaluate_smart_playlists()
        self.emit("track-updated", live)
        return clamped

    def record_skip(self, track: Track) -> int:
        """Increment and persist a track's skip count and refresh Smart Playlists."""
        live = self._resolve_live_track(track)
        new_count = max(0, live.skip_count) + 1
        live.skip_count = new_count
        if live is not track:
            track.skip_count = new_count
        if live.uri:
            self._meta_store.setdefault("skip_counts", {})[live.uri] = new_count
            self._schedule_metadata_save()
        self.reevaluate_smart_playlists()
        return new_count

    def save_track_position(self, track: Track, position: float) -> None:
        """Persist playback position for tracks with 'remember_position' enabled."""
        live = self._resolve_live_track(track)
        if not live.remember_position:
            return
        pos = max(0.0, float(position))
        if live.duration > 0 and pos >= live.duration - 2.0:
            pos = 0.0
        live.saved_position = pos
        if live is not track:
            track.saved_position = pos
        self._persist_playback_options(live)
        self._schedule_metadata_save()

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
            "lrc_raw": (
                format_lrc_rich(track.synced_lyrics, track.word_synced_lyrics)
                if track.synced_lyrics
                else ""
            ),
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
        initial_tracks: list[Track] | None = None,
    ) -> Playlist:
        clean_name = name.strip() or _("New Playlist {num}").format(num=self._playlist_counter)
        playlist_id = f"pl-custom-{self._playlist_counter}"
        self._playlist_counter += 1

        tracks: list[Track] = []
        if initial_tracks:
            seen_ids: set[str] = set()
            for trk in initial_tracks:
                if trk.track_id not in seen_ids:
                    seen_ids.add(trk.track_id)
                    tracks.append(trk)

        playlist = Playlist(
            playlist_id=playlist_id,
            name=clean_name,
            description=description.strip(),
            cover_id=cover_id or playlist_id,
            cover_path=cover_path,
            is_favorites=False,
            tracks=tracks,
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
        clean_name = name.strip() or _("Smart Playlist {num}").format(num=self._playlist_counter)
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

    def reorder_playlist_track(
        self, playlist: Playlist, from_index: int, to_index: int
    ) -> bool:
        """Reorder a track inside a manual playlist and persist the new order."""
        if playlist.is_favorites or playlist.is_smart:
            return False
        n = len(playlist.tracks)
        if not (0 <= from_index < n) or not (0 <= to_index < n) or from_index == to_index:
            return False
        moved = playlist.tracks.pop(from_index)
        playlist.tracks.insert(to_index, moved)
        self._save_playlists_state()
        self.emit("playlist-updated", playlist)
        return True

    # ------------------------------------------------------------------
    # Playlist Folders CRUD
    # ------------------------------------------------------------------

    def get_folder(self, folder_id: str) -> PlaylistFolder | None:
        return self._folders_by_id.get(folder_id)

    def create_folder(self, name: str) -> PlaylistFolder:
        clean_name = name.strip() or _("New Folder {num}").format(num=self._folder_counter)
        folder_id = f"folder-{self._folder_counter}"
        self._folder_counter += 1
        folder = PlaylistFolder(folder_id=folder_id, name=clean_name, expanded=True)
        self.folders.append(folder)
        self._folders_by_id[folder_id] = folder
        self._save_playlists_state()
        self.emit("folders-changed")
        return folder

    def rename_folder(self, folder: PlaylistFolder, new_name: str) -> None:
        clean = new_name.strip()
        if not clean or clean == folder.name:
            return
        folder.name = clean
        self._save_playlists_state()
        self.emit("folders-changed")

    def set_folder_expanded(self, folder: PlaylistFolder, expanded: bool) -> None:
        flag = bool(expanded)
        if folder.expanded == flag:
            return
        folder.expanded = flag
        self._save_playlists_state()

    def delete_folder(self, folder: PlaylistFolder) -> bool:
        """Delete a playlist folder while keeping all its playlists safe at root level."""
        fid = folder.folder_id
        if fid not in self._folders_by_id:
            return False
        del self._folders_by_id[fid]
        self.folders = [f for f in self.folders if f.folder_id != fid]
        for pl in self.playlists:
            if pl.folder_id == fid:
                pl.folder_id = ""
        self._save_playlists_state()
        self.emit("folders-changed")
        return True

    def move_playlist_to_folder(self, playlist: Playlist, folder_id: str) -> None:
        """Assign a playlist to a folder (or '' to move back to root)."""
        if playlist.is_favorites:
            return
        target = folder_id if (folder_id and folder_id in self._folders_by_id) else ""
        if playlist.folder_id == target:
            return
        playlist.folder_id = target
        self._save_playlists_state()
        self.emit("folders-changed")

    # ------------------------------------------------------------------
    # Library Maintenance: Duplicates & Missing Files
    # ------------------------------------------------------------------

    def find_duplicate_tracks(self) -> list[list[Track]]:
        """Group potential duplicate tracks sharing the same normalized title and artist."""
        groups: dict[tuple[str, str], list[Track]] = defaultdict(list)
        for trk in self.tracks:
            title_norm = natural_sort_key(trk.title)[1]
            artist_norm = natural_sort_key(trk.artist)[1]
            if not title_norm:
                continue
            groups[(title_norm, artist_norm)].append(trk)

        dups = [
            sorted(items, key=lambda t: (t.uri, t.duration))
            for items in groups.values()
            if len(items) >= 2
        ]
        dups.sort(key=lambda grp: natural_sort_key(grp[0].title))
        return dups

    def find_missing_entries(self) -> list[dict[str, object]]:
        """Find tracks/URIs referenced in the library, playlists, or metadata whose file is missing."""
        missing_sources: dict[str, set[str]] = defaultdict(set)
        uri_labels: dict[str, str] = {}
        exists_cache: dict[str, bool] = {}

        def _check_uri(uri: str, source: str, label: str = "") -> None:
            if not uri or not uri.startswith("file://"):
                return
            exists = exists_cache.get(uri)
            if exists is None:
                p = uri_to_local_path(uri)
                exists = bool(p is not None and p.is_file())
                exists_cache[uri] = exists
            if not exists:
                missing_sources[uri].add(source)
                if label and uri not in uri_labels:
                    uri_labels[uri] = label

        for trk in list(self.tracks):
            _check_uri(trk.uri, _("Library"), f"{trk.title} — {trk.artist}")

        saved = self._read_playlists_state()
        for uri in saved.get("favorites", []):
            if isinstance(uri, str):
                _check_uri(uri, _("Favorites"))
        for item in saved.get("playlists", []):
            if isinstance(item, dict):
                pl_name = str(item.get("name") or _("Playlist"))
                for uri in item.get("track_uris", []):
                    if isinstance(uri, str):
                        _check_uri(uri, _('Playlist "{name}"').format(name=pl_name))

        meta_sections = (
            ("tracks", _("Metadata")),
            ("play_counts", _("History")),
            ("ratings", _("Ratings")),
            ("skip_counts", _("Skips")),
            ("playback_options", _("Options")),
        )
        for key, label in meta_sections:
            mapping = self._meta_store.get(key)
            if isinstance(mapping, dict):
                for uri, val in list(mapping.items()):
                    if isinstance(uri, str):
                        trk_label = ""
                        if key == "tracks" and isinstance(val, dict):
                            t = str(val.get("title") or "").strip()
                            a = str(val.get("artist") or "").strip()
                            if t:
                                trk_label = f"{t} — {a}" if a else t
                        _check_uri(uri, label, trk_label)

        results: list[dict[str, object]] = []
        for uri, sources in sorted(missing_sources.items()):
            p = uri_to_local_path(uri)
            path_str = str(p) if p is not None else uri
            fallback_name = p.name if p is not None else uri
            results.append(
                {
                    "uri": uri,
                    "path": path_str,
                    "label": uri_labels.get(uri) or fallback_name,
                    "sources": sorted(sources),
                }
            )
        return results

    def clean_missing_entries(self, uris: list[str] | None = None) -> int:
        """Remove missing/orphan file URIs from library, playlists, and metadata cleanly."""
        target_uris = (
            set(uris)
            if uris is not None
            else {str(item["uri"]) for item in self.find_missing_entries()}
        )
        if not target_uris:
            return 0

        removed_live = False
        kept_tracks = [t for t in self.tracks if t.uri not in target_uris]
        if len(kept_tracks) != len(self.tracks):
            self.tracks = kept_tracks
            self.albums = group_tracks_into_albums(self.tracks)
            self._rebuild_lookups()
            removed_live = True

        for pl in self.playlists:
            if not pl.is_smart:
                pl.tracks = [t for t in pl.tracks if t.uri not in target_uris]

        # Clean saved playlists.json directly too (handles URIs not currently in memory)
        saved = self._read_playlists_state()
        if saved:
            saved["favorites"] = [
                u for u in saved.get("favorites", []) if u not in target_uris
            ]
            for item in saved.get("playlists", []):
                if isinstance(item, dict) and isinstance(item.get("track_uris"), list):
                    item["track_uris"] = [
                        u for u in item["track_uris"] if u not in target_uris
                    ]
            _atomic_write_json(self._state_path, saved)
        else:
            self._save_playlists_state()

        for section in (
            "tracks",
            "play_counts",
            "skip_counts",
            "ratings",
            "playback_options",
            "last_played",
            "cover_history",
        ):
            mapping = self._meta_store.get(section)
            if isinstance(mapping, dict):
                for uri in target_uris:
                    mapping.pop(uri, None)

        history = self._meta_store.get("recent_history")
        if isinstance(history, list):
            self._meta_store["recent_history"] = [
                e
                for e in history
                if isinstance(e, dict)
                and not (e.get("kind") == "track" and e.get("id") in target_uris)
            ]

        self._save_metadata_store()
        self.reevaluate_smart_playlists()
        if removed_live:
            self.emit("library-reloaded")
        return len(target_uris)

    def _all_managed_roots(self) -> list[Path]:
        candidates = [self._managed_dir]
        for mdir in self._music_dirs:
            candidates.append(mdir / "Rondino" / "Músicas")
        out: list[Path] = []
        for c in candidates:
            try:
                res = c.resolve()
            except OSError:
                res = c
            if res not in out:
                out.append(res)
        return out

    def is_track_managed_by_rondino(self, track: Track) -> bool:
        """Return True if the track's file lives inside Rondino's managed `Rondino/Músicas/` folder."""
        local = uri_to_local_path(track.uri)
        if local is None:
            return False
        try:
            resolved = local.resolve()
        except OSError:
            resolved = local
        return any(mr in resolved.parents for mr in self._all_managed_roots())

    def _cleanup_empty_managed_dirs(self, audio_path: Path) -> None:
        """Remove empty Album / Artist subfolders inside `Rondino/Músicas/` without touching parent roots."""
        managed_roots = set(self._all_managed_roots())

        cur = audio_path.parent
        for _ in range(3):
            try:
                cur_res = cur.resolve()
            except OSError:
                break
            if cur_res in managed_roots:
                break
            if not any(mr in cur_res.parents for mr in managed_roots):
                break
            try:
                cur.rmdir()  # succeeds ONLY if directory is completely empty
            except OSError:
                break
            cur = cur.parent

    def remove_track_from_library(
        self, track: Track, *, trash_file: bool = False
    ) -> tuple[bool, str]:
        """Remove a track from Rondino's library, optionally trashing its file (+ .lrc sidecar)."""
        live = self._resolve_live_track(track)
        if not live.uri:
            return False, _("Track has no local file")

        local_path = uri_to_local_path(live.uri)
        was_managed = self.is_track_managed_by_rondino(live)

        if trash_file:
            try:
                gfile = Gio.File.new_for_uri(live.uri)
                if gfile.query_exists(None):
                    gfile.trash(None)
            except Exception as exc:
                logger.warning("Falha ao mover %s para a lixeira: %s", live.uri, exc)
                return False, _("Could not move to Trash: {error}").format(error=exc)

            if local_path is not None:
                lrc = self._find_sidecar_lrc(local_path)
                if lrc is not None and lrc.is_file():
                    try:
                        Gio.File.new_for_path(str(lrc)).trash(None)
                    except Exception:
                        pass
                if was_managed:
                    self._cleanup_empty_managed_dirs(local_path)

            # Ensure URI is not left in excluded_uris if file was trashed
            excl = self._meta_store.get("excluded_uris")
            if isinstance(excl, list) and live.uri in excl:
                self._meta_store["excluded_uris"] = [u for u in excl if u != live.uri]
            self.clean_missing_entries([live.uri])
            if was_managed:
                return True, _('"{title}" removed from library').format(title=live.title)
            return True, _('"{title}" moved to Trash').format(title=live.title)

        # Keep file on disk: remember excluded URI so rescans don't re-add it
        excl_list = list(self._meta_store.get("excluded_uris", []))
        if live.uri not in excl_list:
            excl_list.append(live.uri)
            self._meta_store["excluded_uris"] = excl_list
        self.clean_missing_entries([live.uri])
        return True, _('"{title}" removed from library (file kept)').format(title=live.title)

    def remove_tracks_from_library(
        self, tracks: list[Track], *, trash_file: bool = False
    ) -> tuple[int, str]:
        """Atomically remove multiple tracks from the library, optionally moving files (+ .lrc) to Trash."""
        unique_live: list[Track] = []
        seen_uris: set[str] = set()
        for raw in tracks:
            live = self._resolve_live_track(raw)
            if live.uri and live.uri not in seen_uris:
                seen_uris.add(live.uri)
                unique_live.append(live)

        if not unique_live:
            return 0, _("No local tracks selected")

        if len(unique_live) == 1:
            ok, msg = self.remove_track_from_library(unique_live[0], trash_file=trash_file)
            return (1 if ok else 0), msg

        removed_uris: list[str] = []
        failed_count = 0
        all_managed = True

        if trash_file:
            for live in unique_live:
                local_path = uri_to_local_path(live.uri)
                was_managed = self.is_track_managed_by_rondino(live)
                if not was_managed:
                    all_managed = False
                try:
                    gfile = Gio.File.new_for_uri(live.uri)
                    if gfile.query_exists(None):
                        gfile.trash(None)
                except Exception as exc:
                    logger.warning("Falha ao mover %s para a lixeira: %s", live.uri, exc)
                    failed_count += 1
                    continue

                if local_path is not None:
                    lrc = self._find_sidecar_lrc(local_path)
                    if lrc is not None and lrc.is_file():
                        try:
                            Gio.File.new_for_path(str(lrc)).trash(None)
                        except Exception:
                            pass
                    if was_managed:
                        self._cleanup_empty_managed_dirs(local_path)
                removed_uris.append(live.uri)

            if removed_uris:
                removed_set = set(removed_uris)
                excl = self._meta_store.get("excluded_uris")
                if isinstance(excl, list):
                    self._meta_store["excluded_uris"] = [u for u in excl if u not in removed_set]
                self.clean_missing_entries(removed_uris)

            count = len(removed_uris)
            if count == 0:
                return 0, _("Could not move files to Trash")
            if all_managed:
                msg = n_(
                    "{count} track removed from library",
                    "{count} tracks removed from library",
                    count,
                ).format(count=count)
            else:
                msg = n_(
                    "{count} track moved to Trash",
                    "{count} tracks moved to Trash",
                    count,
                ).format(count=count)
            if failed_count:
                err_part = _("{count} failed").format(count=failed_count)
                msg = f"{msg} ({err_part})"
            return count, msg

        # Keep files on disk: add all URIs to excluded_uris and clean once
        excl_list = list(self._meta_store.get("excluded_uris", []))
        excl_set = set(excl_list)
        for live in unique_live:
            removed_uris.append(live.uri)
            if live.uri not in excl_set:
                excl_list.append(live.uri)
                excl_set.add(live.uri)
        self._meta_store["excluded_uris"] = excl_list
        self.clean_missing_entries(removed_uris)
        count = len(removed_uris)
        msg = n_(
            "{count} track removed from library (files kept)",
            "{count} tracks removed from library (files kept)",
            count,
        ).format(count=count)
        return count, msg

    def trash_track_file(self, track: Track) -> tuple[bool, str]:
        """Safely move a track's audio file to the system Trash and remove it from the library."""
        return self.remove_track_from_library(track, trash_file=True)

    def update_tracks_metadata_batch(
        self,
        tracks: list[Track],
        *,
        album: object = _UNSET,
        artist: object = _UNSET,
        album_artist: object = _UNSET,
        composer: object = _UNSET,
        genre: object = _UNSET,
        year: object = _UNSET,
        content_rating: object = _UNSET,
        cover_path: object = _UNSET,
        write_to_file: bool | None = None,
    ) -> int:
        """Update shared metadata fields across multiple tracks in one atomic operation."""
        live_tracks = [self._resolve_live_track(t) for t in tracks]
        if not live_tracks:
            return 0

        should_write = True if write_to_file is None else bool(write_to_file)
        cached_cover = ""
        if cover_path is not _UNSET and isinstance(cover_path, str) and cover_path:
            cached_cover = self.add_cover_to_history(
                live_tracks[0], cover_path, apply_to_album=True
            )

        regroup_needed = (
            album is not _UNSET
            or artist is not _UNSET
            or album_artist is not _UNSET
        )
        album_meta_changed = bool(
            cached_cover
            or genre is not _UNSET
            or year is not _UNSET
            or content_rating is not _UNSET
            or composer is not _UNSET
        )
        tracks_meta = self._meta_store.setdefault("tracks", {})

        for trk in live_tracks:
            if album is not _UNSET and isinstance(album, str) and album.strip():
                trk.album = album.strip()
            if artist is not _UNSET and isinstance(artist, str) and artist.strip():
                trk.artist = artist.strip()
            if album_artist is not _UNSET and isinstance(album_artist, str):
                trk.album_artist = album_artist.strip()
            if composer is not _UNSET and isinstance(composer, str):
                trk.composer = composer.strip()
            if genre is not _UNSET and isinstance(genre, str):
                trk.genre = genre.strip()
            if year is not _UNSET and isinstance(year, int) and not isinstance(year, bool):
                trk.year = max(0, year)
            if content_rating is not _UNSET:
                trk.content_rating = normalize_content_rating(content_rating)
            if cached_cover:
                trk.cover_path = cached_cover
                trk.cover_id = trk.album_id or "no-cover"

            if trk.uri:
                entry = dict(tracks_meta.get(trk.uri, {}))
                entry.update(
                    {
                        "title": trk.title,
                        "artist": trk.artist,
                        "album_artist": trk.album_artist,
                        "album": trk.album,
                        "composer": trk.composer,
                        "genre": trk.genre,
                        "year": trk.year,
                        "track_number": trk.track_number,
                        "disc_number": trk.disc_number,
                        "is_compilation": trk.is_compilation,
                        "content_rating": trk.content_rating,
                        "cover_path": trk.cover_path,
                    }
                )
                if cached_cover:
                    entry["cover_removed"] = False
                tracks_meta[trk.uri] = entry

        if regroup_needed:
            self.albums = group_tracks_into_albums(self.tracks)
            self._rebuild_lookups()
        else:
            # Refresh affected Album metadata (genre, year, cover_path)
            affected_ids = {t.album_id for t in live_tracks if t.album_id}
            for aid in affected_ids:
                alb = self.get_album(aid)
                if alb is not None:
                    if cached_cover:
                        alb.cover_path = cached_cover
                        alb.cover_id = alb.album_id
                    if genre is not _UNSET and isinstance(genre, str):
                        alb.genre = genre.strip()
                    if year is not _UNSET and isinstance(year, int):
                        alb.year = max(0, year)

        self._save_metadata_store()
        self.reevaluate_smart_playlists()

        if should_write:
            def _write_batch() -> None:
                for trk in live_tracks:
                    if not trk.uri:
                        continue
                    try:
                        ok, msg = write_track_tags_to_file(trk)
                        if not ok:
                            logger.warning("Falha ao gravar tags em %s: %s", trk.uri, msg)
                    except Exception as exc:
                        logger.warning("Erro ao gravar tags em %s: %s", trk.uri, exc)

            threading.Thread(
                target=_write_batch,
                name="rondino-batch-tag-writer",
                daemon=True,
            ).start()

        for trk in live_tracks:
            self.emit("track-updated", trk)
        if regroup_needed or album_meta_changed:
            self.emit("library-reloaded")
        return len(live_tracks)

    def get_track_by_uri(self, uri: str) -> Track | None:
        """Look up a live library track by its file URI (falling back to normalized local path)."""
        if not uri:
            return None
        hit = self._tracks_by_uri.get(uri)
        if hit is not None:
            return hit
        target_path = uri_to_local_path(uri)
        if target_path is None:
            return None
        try:
            norm = target_path.resolve().as_uri()
        except OSError:
            return None
        return self._tracks_by_uri.get(norm)

    def load_external_audio_paths(self, paths: list[Path]) -> list[Track]:
        """Resolve local audio files or folders into playable Track objects."""
        from rondino.scanner import AUDIO_EXTENSIONS, discover_audio_file

        expanded: list[Path] = []
        for raw in paths:
            try:
                p = raw.resolve()
            except OSError:
                continue
            if p.is_dir():
                for child in sorted(p.rglob("*")):
                    if child.is_file() and child.suffix.lower() in AUDIO_EXTENSIONS:
                        expanded.append(child)
            elif p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS:
                expanded.append(p)

        results: list[Track] = []
        seen_uris: set[str] = set()
        for p in expanded:
            uri = p.as_uri()
            if uri in seen_uris:
                continue
            seen_uris.add(uri)
            existing = self.get_track_by_uri(uri)
            if existing is not None:
                results.append(existing)
                continue
            discovered = discover_audio_file(p)
            if discovered is not None:
                results.append(discovered)
        return results

    @staticmethod
    def _sanitize_folder_component(name: str, fallback: str) -> str:
        """Sanitize an artist or album name for safe cross-filesystem directory creation."""
        cleaned = name.strip()
        for ch in ('/', '\\', '\x00', ':', '*', '?', '"', '<', '>', '|'):
            cleaned = cleaned.replace(ch, " ")
        cleaned = " ".join(cleaned.split()).strip(" .")
        if not cleaned or cleaned in (".", ".."):
            return fallback
        return cleaned[:120].rstrip(" .") or fallback

    @staticmethod
    def _find_sidecar_lrc(audio_path: Path) -> Path | None:
        """Locate a matching .lrc synced-lyrics sidecar alongside `audio_path` (case-insensitive)."""
        direct = audio_path.with_suffix(".lrc")
        if direct.is_file():
            return direct
        stem_cf = audio_path.stem.casefold()
        try:
            for sibling in audio_path.parent.iterdir():
                if (
                    sibling.is_file()
                    and sibling.suffix.lower() == ".lrc"
                    and sibling.stem.casefold() == stem_cf
                ):
                    return sibling
        except OSError:
            pass
        return None

    @staticmethod
    def _files_identical(path_a: Path, path_b: Path) -> bool:
        """Fast check whether two local files have identical size and SHA-256 content."""
        try:
            if path_a.stat().st_size != path_b.stat().st_size:
                return False
            ha, hb = hashlib.sha256(), hashlib.sha256()
            for p, h in ((path_a, ha), (path_b, hb)):
                with p.open("rb") as fh:
                    while chunk := fh.read(65536):
                        h.update(chunk)
            return ha.digest() == hb.digest()
        except OSError:
            return False

    def import_external_audio_paths(
        self,
        paths: list[Path],
        dest_base_dir: Path | None = None,
    ) -> tuple[list[Path], int, int]:
        """Copy external audio files (and matching .lrc lyrics) into `Rondino/Músicas/<Artista>/<Álbum>/`.

        Returns `(copied_paths, imported_count, already_present_count)`.
        """
        import shutil
        from rondino.scanner import AUDIO_EXTENSIONS, discover_audio_file

        managed_root = (
            dest_base_dir.expanduser() / "Rondino" / "Músicas"
            if dest_base_dir is not None
            else self._managed_dir
        )

        # Only treat actively watched scan roots (configured folders + Rondino/Músicas) as
        # already-in-library locations so removing ~/Músicas still lets the user drag songs
        # from ~/Músicas into Rondino's own managed folder!
        watched_roots: list[Path] = []
        for mdir in self._effective_scan_dirs():
            try:
                r = mdir.resolve()
            except OSError:
                r = mdir
            if r not in watched_roots:
                watched_roots.append(r)
        try:
            managed_res = managed_root.resolve()
        except OSError:
            managed_res = managed_root
        if managed_res not in watched_roots:
            watched_roots.append(managed_res)

        expanded: list[Path] = []
        seen_src: set[Path] = set()
        for raw in paths:
            try:
                p = raw.resolve()
            except OSError:
                continue
            if p.is_dir():
                for child in sorted(p.rglob("*")):
                    if child.is_file() and child.suffix.lower() in AUDIO_EXTENSIONS:
                        if child not in seen_src:
                            seen_src.add(child)
                            expanded.append(child)
            elif p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS:
                if p not in seen_src:
                    seen_src.add(p)
                    expanded.append(p)

        copied_paths: list[Path] = []
        already_present = 0

        def _norm_meta(s: str) -> str:
            return " ".join(s.strip().casefold().split())

        def _meta_identity(trk: Track | None) -> tuple[str, str, str] | None:
            if trk is None:
                return None
            t = _norm_meta(trk.title)
            a = _norm_meta(trk.artist)
            alb = _norm_meta(trk.album)
            if not t:
                return None
            return (t, a, alb)

        # Index existing library tracks by metadata identity (title, artist, album) + duration
        # so re-dropping a song whose cover art was edited never duplicates it!
        existing_by_meta: dict[tuple[str, str, str], list[tuple[int, Path | None]]] = defaultdict(list)
        for lib_trk in self.tracks:
            ident = _meta_identity(lib_trk)
            if ident is not None:
                existing_by_meta[ident].append(
                    (int(lib_trk.duration), uri_to_local_path(lib_trk.uri))
                )

        def _copy_lrc_if_missing(src_audio: Path, existing_audio: Path | None) -> None:
            if existing_audio is None:
                return
            src_lrc = self._find_sidecar_lrc(src_audio)
            if src_lrc is None:
                return
            dest_lrc = existing_audio.with_suffix(".lrc")
            if not dest_lrc.exists():
                try:
                    shutil.copy2(src_lrc, dest_lrc)
                except OSError:
                    pass

        for src in expanded:
            src_uri = src.as_uri()
            # If the user explicitly drops a previously hidden file back into Rondino, un-hide it!
            excl = self._meta_store.get("excluded_uris")
            if isinstance(excl, list) and src_uri in excl:
                self._meta_store["excluded_uris"] = [u for u in excl if u != src_uri]
                self._save_metadata_store()
                copied_paths.append(src)
                continue

            # Skip copying if file is already inside any watched music folder or indexed by URI
            inside_library = any(
                src == root or root in src.parents for root in watched_roots
            )
            if inside_library or self.get_track_by_uri(src_uri) is not None:
                already_present += 1
                continue

            meta_track = discover_audio_file(src)

            # Check if an existing track in the library already has the exact same metadata
            # identity (title + artist + album + ~same duration) — e.g. only cover art was changed!
            src_ident = _meta_identity(meta_track)
            if src_ident is not None and src_ident in existing_by_meta:
                src_dur = int(meta_track.duration) if meta_track is not None else 0
                matched_existing: Path | None = None
                is_same_track = False
                for ex_dur, ex_path in existing_by_meta[src_ident]:
                    if src_dur <= 0 or ex_dur <= 0 or abs(src_dur - ex_dur) <= 2:
                        is_same_track = True
                        matched_existing = ex_path
                        break
                if is_same_track:
                    _copy_lrc_if_missing(src, matched_existing)
                    already_present += 1
                    continue

            raw_artist = ""
            raw_album = ""
            if meta_track is not None:
                raw_artist = (meta_track.album_artist or meta_track.artist or "").strip()
                raw_album = (meta_track.album or "").strip()

            safe_artist = self._sanitize_folder_component(raw_artist, _("Unknown Artist"))
            safe_album = self._sanitize_folder_component(raw_album, _("Unknown Album"))

            target_dir = managed_root / safe_artist / safe_album
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                logger.warning("Não foi possível criar pasta %s: %s", target_dir, exc)
                continue

            def _same_song_file(path_a: Path, path_b: Path) -> bool:
                if self._files_identical(path_a, path_b):
                    return True
                if src_ident is None:
                    return False
                other_meta = discover_audio_file(path_b)
                other_ident = _meta_identity(other_meta)
                if other_ident != src_ident:
                    return False
                d_a = int(meta_track.duration) if meta_track is not None else 0
                d_b = int(other_meta.duration) if other_meta is not None else 0
                return d_a <= 0 or d_b <= 0 or abs(d_a - d_b) <= 2

            dest_file: Path | None = target_dir / src.name
            if dest_file.exists():
                if _same_song_file(src, dest_file):
                    _copy_lrc_if_missing(src, dest_file)
                    already_present += 1
                    continue
                counter = 2
                while True:
                    cand = target_dir / f"{src.stem} ({counter}){src.suffix}"
                    if not cand.exists():
                        dest_file = cand
                        break
                    if _same_song_file(src, cand):
                        _copy_lrc_if_missing(src, cand)
                        already_present += 1
                        dest_file = None
                        break
                    counter += 1
                if dest_file is None:
                    continue

            try:
                shutil.copy2(src, dest_file)
            except OSError as exc:
                logger.warning("Falha ao copiar %s para %s: %s", src, dest_file, exc)
                continue

            # Copy matching .lrc synced lyrics sidecar alongside the audio file
            src_lrc = self._find_sidecar_lrc(src)
            if src_lrc is not None:
                dest_lrc = dest_file.with_suffix(".lrc")
                try:
                    shutil.copy2(src_lrc, dest_lrc)
                except OSError as exc:
                    logger.warning("Falha ao copiar letra %s: %s", src_lrc, exc)

            if src_ident is not None:
                existing_by_meta[src_ident].append(
                    (int(meta_track.duration) if meta_track is not None else 0, dest_file)
                )
            copied_paths.append(dest_file)

        return copied_paths, len(copied_paths), already_present

    def import_external_audio_paths_async(
        self,
        paths: list[Path],
        on_done=None,
    ) -> None:
        """Import dropped audio files (+ .lrc) in a background thread and refresh the library."""

        def _worker() -> None:
            copied, imported_count, already_count = self.import_external_audio_paths(paths)

            def _after_copy() -> bool:
                if imported_count > 0:
                    self.rescan_async(
                        on_done=(
                            (lambda _total: on_done(copied, imported_count, already_count))
                            if on_done is not None
                            else None
                        )
                    )
                elif on_done is not None:
                    on_done(copied, imported_count, already_count)
                return False

            GLib.idle_add(_after_copy)

        threading.Thread(
            target=_worker,
            name="rondino-drop-importer",
            daemon=True,
        ).start()

    def import_m3u_playlist(self, src_path: Path) -> tuple[Playlist | None, int, int]:
        """Import an M3U/M3U8 file as a new manual playlist.

        Returns `(playlist, matched_count, missing_count)`.
        """
        from rondino.m3u import parse_m3u_file

        name, raw_paths = parse_m3u_file(src_path)
        if not raw_paths:
            return None, 0, 0

        matched: list[Track] = []
        missing = 0
        seen_ids: set[str] = set()
        for p in raw_paths:
            if not p.is_file():
                missing += 1
                continue
            loaded = self.load_external_audio_paths([p])
            if loaded and loaded[0].track_id not in seen_ids:
                matched.append(loaded[0])
                seen_ids.add(loaded[0].track_id)
            elif not loaded:
                missing += 1

        if not matched:
            return None, 0, missing

        playlist = self.create_playlist(
            name=name,
            description=_("Imported from {filename}").format(filename=src_path.name),
            initial_tracks=matched,
        )
        return playlist, len(matched), missing
