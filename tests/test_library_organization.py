"""Tests for Section 2 Library Organization: Folders, Ratings, Skips, Reorder, Track Options, Real Tag Writer, Maintenance."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from rondino.library import LibraryManager
from rondino.models import Track
from rondino.player import PlayerController
from rondino.scanner import ScanResult, group_tracks_into_albums, scan_music_directory
from rondino.smart_playlists import SmartPlaylistSpec, SmartRule, evaluate_smart_playlist
from rondino.tag_writer import write_track_tags_to_file


def _make_scan(root: Path, tracks: list[Track]) -> ScanResult:
    return ScanResult(music_dirs=[root], albums=group_tracks_into_albums(tracks), tracks=tracks)


class TestLibraryOrganization(unittest.TestCase):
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

    def _make_library(self, tracks: list[Track]) -> LibraryManager:
        cached = _make_scan(self.music_dir, tracks)
        with (
            patch("rondino.library.load_cached_library", return_value=cached),
            patch.object(LibraryManager, "_start_background_sync", return_value=None),
        ):
            return LibraryManager(music_dirs=[self.music_dir])

    def test_playlist_folders_crud_and_persistence(self) -> None:
        t1 = Track("1", "A", "Art", "Alb", "", 180, uri="file:///tmp/a.mp3")
        lib = self._make_library([t1])
        try:
            pl = lib.create_playlist("Treino Pesado")
            folder = lib.create_folder("Treino")
            lib.move_playlist_to_folder(pl, folder.folder_id)
            self.assertEqual(pl.folder_id, folder.folder_id)

            lib.rename_folder(folder, "Academia")
            self.assertEqual(folder.name, "Academia")

            # Reload from disk and verify folder & assignment survived
            lib2 = self._make_library([t1])
            try:
                self.assertEqual(len(lib2.folders), 1)
                self.assertEqual(lib2.folders[0].name, "Academia")
                reloaded_pl = lib2.get_playlist(pl.playlist_id)
                self.assertIsNotNone(reloaded_pl)
                self.assertEqual(reloaded_pl.folder_id, folder.folder_id)

                # Deleting folder must keep playlist intact at root
                self.assertTrue(lib2.delete_folder(lib2.folders[0]))
                self.assertEqual(reloaded_pl.folder_id, "")
                self.assertIsNotNone(lib2.get_playlist(pl.playlist_id))
            finally:
                lib2.shutdown()
        finally:
            lib.shutdown()

    def test_ratings_skip_count_and_smart_playlists(self) -> None:
        t1 = Track("1", "Hit", "Art", "Alb", "", 200, uri="file:///tmp/1.mp3")
        t2 = Track("2", "Skip Me", "Art", "Alb", "", 200, uri="file:///tmp/2.mp3")
        t3 = Track("3", "Good", "Art", "Alb", "", 200, uri="file:///tmp/3.mp3")
        lib = self._make_library([t1, t2, t3])
        try:
            lib.set_track_rating(t1, 5)
            lib.set_track_rating(t2, 2)
            lib.set_track_rating(t3, 4)
            lib.record_skip(t2)
            lib.record_skip(t2)
            lib.flush_pending_saves()

            spec = SmartPlaylistSpec(
                match_mode="all",
                rules=[
                    SmartRule(field="rating", operator="at_least", value=4),
                    SmartRule(field="skip_count", operator="equals", value=0),
                ],
                sort_by="highest-rated",
            )
            matched = evaluate_smart_playlist(spec, lib.tracks)
            self.assertEqual([t.track_id for t in matched], ["1", "3"])
        finally:
            lib.shutdown()

    def test_queue_and_manual_playlist_reordering(self) -> None:
        t1 = Track("1", "One", "Art", "Alb", "", 180, uri="")
        t2 = Track("2", "Two", "Art", "Alb", "", 180, uri="")
        t3 = Track("3", "Three", "Art", "Alb", "", 180, uri="")
        t4 = Track("4", "Four", "Art", "Alb", "", 180, uri="")

        # Queue reordering in PlayerController
        player = PlayerController()
        try:
            player.set_queue([t1, t2, t3, t4], start_index=0, autoplay=False)
            # Cannot move currently playing track (index 0)
            self.assertFalse(player.move_queue_item(0, 2))
            # Move index 3 ('Four') ahead of index 1 ('Two')
            self.assertTrue(player.move_queue_item(3, 1))
            self.assertEqual([t.track_id for t in player.queue], ["1", "4", "2", "3"])
        finally:
            player.shutdown()

        # Manual playlist reordering in LibraryManager
        lib = self._make_library([t1, t2, t3])
        try:
            pl = lib.create_playlist("Ordem Manual")
            lib.add_tracks_to_playlist([t1, t2, t3], pl)
            self.assertTrue(lib.reorder_playlist_track(pl, 2, 0))
            self.assertEqual([t.track_id for t in pl.tracks], ["3", "1", "2"])
            # Favorites cannot be manually reordered
            self.assertFalse(lib.reorder_playlist_track(lib.favorites_playlist, 0, 0))
        finally:
            lib.shutdown()

    def test_track_playback_options_and_skip_signal(self) -> None:
        t1 = Track(
            "1",
            "Podcast Ep 1",
            "Host",
            "Show",
            "",
            300,
            uri="",
            start_time=15.0,
            end_time=60.0,
            remember_position=True,
            saved_position=42.0,
        )
        t2 = Track("2", "Interlude", "Art", "Alb", "", 120, uri="", skip_when_shuffling=True)
        t3 = Track("3", "Normal Song", "Art", "Alb", "", 180, uri="")

        player = PlayerController()
        saved_events: list[tuple[str, float]] = []
        skipped_events: list[str] = []
        player.connect("track-position-saved", lambda _p, trk, pos: saved_events.append((trk.track_id, pos)))
        player.connect("track-skipped", lambda _p, trk: skipped_events.append(trk.track_id))

        try:
            # 1. Remember position starts at saved_position (42s)
            player.set_queue([t1, t3], start_index=0, autoplay=False)
            self.assertAlmostEqual(player.position, 42.0, places=1)
            # Effective end_time is 60s
            self.assertAlmostEqual(player._effective_end_time(t1), 60.0, places=1)

            # 2. Skipping after >=2s elapsed emits track-skipped & saves remember_position
            player._played_elapsed = 3.5
            player.next_track()
            self.assertEqual(skipped_events, ["1"])
            self.assertTrue(any(tid == "1" for tid, _ in saved_events))

            # 3. Skip when shuffling excludes t2 from shuffled queue
            player.set_shuffle(True)
            player.set_queue([t3, t2], start_index=0, autoplay=False)
            self.assertEqual([t.track_id for t in player.queue], ["3"])
        finally:
            player.shutdown()

    def test_write_real_tags_to_audio_file_and_read_back(self) -> None:
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg não disponível")

        audio_path = self.music_dir / "sample.flac"
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

        trk = Track(
            track_id="trk-test",
            title="Sinfonia Teste",
            artist="Orquestra Rondino",
            album_artist="Orquestra Rondino",
            album="Álbum Real",
            album_id="alb-1",
            composer="Bach",
            duration=1,
            track_number=3,
            disc_number=1,
            year=2025,
            genre="Clássica",
            uri=audio_path.as_uri(),
            rating=5,
            synced_lyrics=[(0.5, "Primeira linha")],
        )

        ok, msg = write_track_tags_to_file(trk)
        self.assertTrue(ok, msg)
        self.assertTrue(audio_path.with_suffix(".lrc").is_file())

        # Scan the modified file back with GStreamer Discoverer to confirm real tags persisted
        scan = scan_music_directory(self.music_dir)
        self.assertEqual(len(scan.tracks), 1)
        read_back = scan.tracks[0]
        self.assertEqual(read_back.title, "Sinfonia Teste")
        self.assertEqual(read_back.artist, "Orquestra Rondino")
        self.assertEqual(read_back.album, "Álbum Real")
        self.assertEqual(read_back.composer, "Bach")
        self.assertEqual(read_back.genre, "Clássica")
        self.assertEqual(read_back.year, 2025)
        self.assertEqual(read_back.track_number, 3)
        self.assertEqual(read_back.synced_lyrics, [(0.5, "Primeira linha")])

    def test_duplicates_and_missing_files_cleanup(self) -> None:
        f1 = self.music_dir / "copy1.mp3"
        f2 = self.music_dir / "copy2.mp3"
        f1.write_bytes(b"a")
        f2.write_bytes(b"b")
        missing_uri = (self.music_dir / "deleted.mp3").as_uri()

        t1 = Track("1", "Água Viva", "Banda X", "A1", "", 180, uri=f1.as_uri())
        t2 = Track("2", "agua viva", "banda x", "A2", "", 182, uri=f2.as_uri())
        lib = self._make_library([t1, t2])
        try:
            dups = lib.find_duplicate_tracks()
            self.assertEqual(len(dups), 1)
            self.assertEqual(len(dups[0]), 2)

            # Inject a missing URI into saved playlists & metadata
            state_path = self.cfg_dir / "rondino" / "playlists.json"
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(
                json.dumps({"favorites": [missing_uri], "playlists": [], "smart_playlists": []}),
                encoding="utf-8",
            )
            lib._meta_store["play_counts"][missing_uri] = 7

            missing = lib.find_missing_entries()
            self.assertEqual(len(missing), 1)
            self.assertEqual(missing[0]["uri"], missing_uri)

            cleaned = lib.clean_missing_entries()
            self.assertEqual(cleaned, 1)
            self.assertEqual(lib.find_missing_entries(), [])
            self.assertNotIn(missing_uri, lib._meta_store["play_counts"])
        finally:
            lib.shutdown()


if __name__ == "__main__":
    unittest.main()
