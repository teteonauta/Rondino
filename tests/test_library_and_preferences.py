"""Tests for LibraryManager and PreferencesStore persistence, history, and safety invariants."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from rondino.library import LibraryManager
from rondino.models import Track
from rondino.preferences import PreferencesStore
from rondino.scanner import ScanResult, group_tracks_into_albums


def _make_scan_result(root: Path, tracks: list[Track]) -> ScanResult:
    albums = group_tracks_into_albums(tracks)
    return ScanResult(music_dirs=[root], albums=albums, tracks=tracks)


class TestLibraryAndPreferences(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cfg_dir = self.root / "config"
        self.cache_dir = self.root / "cache"
        self.music_dir = self.root / "music"
        self.music_dir.mkdir(parents=True)

        self._p_cfg = patch("gi.repository.GLib.get_user_config_dir", return_value=str(self.cfg_dir))
        self._p_cache = patch("gi.repository.GLib.get_user_cache_dir", return_value=str(self.cache_dir))
        self._p_cfg.start()
        self._p_cache.start()

    def tearDown(self) -> None:
        self._p_cfg.stop()
        self._p_cache.stop()
        self._tmp.cleanup()

    def test_preferences_atomic_save_and_corrupt_recovery(self) -> None:
        prefs = PreferencesStore()
        prefs.zoom_level = "large"
        prefs.background_playback = True
        prefs.startup_view = "home"

        reloaded = PreferencesStore()
        self.assertEqual(reloaded.zoom_level, "large")
        self.assertTrue(reloaded.background_playback)
        self.assertEqual(reloaded.startup_view, "home")

        # Corrupt JSON should gracefully fall back to defaults without crashing
        (self.cfg_dir / "rondino" / "preferences.json").write_text("{broken", encoding="utf-8")
        recovered = PreferencesStore()
        self.assertEqual(recovered.zoom_level, "medium")

    def test_cold_start_does_not_wipe_existing_playlists(self) -> None:
        state_path = self.cfg_dir / "rondino" / "playlists.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps(
                {
                    "favorites": ["file:///music/a.mp3"],
                    "playlists": [
                        {
                            "playlist_id": "pl-custom-1",
                            "name": "Minhas",
                            "description": "",
                            "cover_id": "pl-custom-1",
                            "cover_path": "",
                            "track_uris": ["file:///music/a.mp3"],
                        }
                    ],
                    "smart_playlists": [],
                }
            ),
            encoding="utf-8",
        )

        # Simulate cold start (no disk index cache, background sync mocked out)
        with (
            patch("rondino.library.load_cached_library", return_value=None),
            patch.object(LibraryManager, "_start_background_sync", return_value=None),
        ):
            lib = LibraryManager(music_dirs=[self.music_dir])
            self.assertFalse(lib._initial_scan_completed)
            # Trigger a playlist save before initial scan completes
            lib.create_playlist("Nova")

        saved = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["favorites"], ["file:///music/a.mp3"])
        by_id = {p["playlist_id"]: p for p in saved["playlists"]}
        self.assertEqual(by_id["pl-custom-1"]["track_uris"], ["file:///music/a.mp3"])
        lib.shutdown()

    def test_stale_track_favorite_and_playlist_history_dedup(self) -> None:
        t1 = Track("t1", "Song 1", "Art", "Alb 1", "", 200, uri="file:///music/1.mp3")
        t2 = Track("t2", "Song 2", "Art", "Alb 1", "", 210, uri="file:///music/2.mp3")
        cached = _make_scan_result(self.music_dir, [t1, t2])

        with (
            patch("rondino.library.load_cached_library", return_value=cached),
            patch.object(LibraryManager, "_start_background_sync", return_value=None),
        ):
            lib = LibraryManager(music_dirs=[self.music_dir])

        # Stale Track reference (same URI, different object instance)
        stale_t1 = Track("t1", "Song 1", "Art", "Alb 1", "", 200, uri="file:///music/1.mp3")
        lib.set_favorite(stale_t1, True)
        self.assertTrue(t1.is_favorite)
        saved_pl = json.loads((self.cfg_dir / "rondino" / "playlists.json").read_text(encoding="utf-8"))
        self.assertIn("file:///music/1.mp3", saved_pl["favorites"])

        # Playing a playlist shouldn't be immediately buried by its own tracks' albums
        pl = lib.create_playlist("Mix")
        lib.add_tracks_to_playlist([t1, t2], pl)
        lib.record_recent_playback(playlist=pl)
        lib.record_recent_playback(track=t1)
        lib.record_play(t1)

        recent = lib.get_recently_played(limit=5)
        self.assertEqual(recent[0][0], "playlist")
        self.assertEqual(recent[0][1].playlist_id, pl.playlist_id)

        # Updating track metadata moving track to a new album must not touch old album sibling
        t1.content_rating = "explicit"
        lib.update_track_metadata(
            track=t1,
            title="Song 1",
            artist="Art",
            album_title="Novo Álbum",
            genre="Pop",
            year=2025,
            track_number=1,
            cover_path="",
            synced_lyrics=[],
            plain_lyrics="",
            apply_cover_to_album=True,
        )
        # Omitting content_rating preserves existing rating
        self.assertEqual(t1.content_rating, "explicit")
        self.assertEqual(len(lib.albums), 2)
        lib.shutdown()


if __name__ == "__main__":
    unittest.main()
