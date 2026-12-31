"""Tests for M3U import/export, batch metadata updates, and external audio file loading."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rondino.i18n import _
from rondino.library import LibraryManager
from rondino.m3u import export_m3u8, parse_m3u_file
from rondino.models import Playlist, Track
from rondino.scanner import group_tracks_into_albums


class TestM3UAndBatchEditing(unittest.TestCase):
    def test_m3u8_export_and_parse_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f1 = root / "song1.flac"
            f2 = root / "sub" / "song2.mp3"
            f2.parent.mkdir(parents=True)
            f1.write_bytes(b"fake")
            f2.write_bytes(b"fake")

            t1 = Track("1", "Track One", "Artist A", "Alb", "a1", 215, uri=f1.as_uri())
            t2 = Track("2", "Track Two", "Artist B", "Alb", "a1", 180, uri=f2.as_uri())
            pl = Playlist(playlist_id="pl-1", name="Treino Hi-Res", tracks=[t1, t2])

            out_m3u = root / "treino.m3u8"
            exported = export_m3u8(pl, out_m3u)
            self.assertEqual(exported, 2)

            parsed_name, parsed_paths = parse_m3u_file(out_m3u)
            self.assertEqual(parsed_name, "Treino Hi-Res")
            self.assertEqual([p.resolve() for p in parsed_paths], [f1.resolve(), f2.resolve()])

    def test_batch_metadata_edit_updates_multiple_tracks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch("rondino.library.GLib.get_user_config_dir", return_value=tmp):
                lib = LibraryManager(
                    music_dirs=[Path(tmp) / "empty"],
                    auto_sync_on_startup=False,
                )
                try:
                    t1 = Track("1", "Song 1", "Art", "Old Album", "alb-1", 200, genre="Pop", year=2020, uri="file:///tmp/b1.mp3")
                    t2 = Track("2", "Song 2", "Art", "Old Album", "alb-1", 210, genre="Pop", year=2020, uri="file:///tmp/b2.mp3")
                    lib.tracks = [t1, t2]
                    lib.albums = group_tracks_into_albums(lib.tracks)
                    lib._rebuild_lookups()

                    count = lib.update_tracks_metadata_batch(
                        [t1, t2],
                        genre="Indie Rock",
                        composer="Compositor Teste",
                        year=2024,
                        content_rating="explicit",
                        write_to_file=False,
                    )
                    self.assertEqual(count, 2)
                    self.assertEqual(t1.genre, "Indie Rock")
                    self.assertEqual(t2.genre, "Indie Rock")
                    self.assertEqual(t1.composer, "Compositor Teste")
                    self.assertEqual(t2.year, 2024)
                    self.assertEqual(t1.content_rating, "explicit")

                    # Also verify default write_to_file=None does NOT crash with AttributeError
                    count2 = lib.update_tracks_metadata_batch(
                        [t1, t2],
                        content_rating="clean",
                    )
                    self.assertEqual(count2, 2)
                    self.assertEqual(t1.content_rating, "clean")
                    self.assertEqual(t2.content_rating, "clean")

                    # Verify clearing content_rating back to None works properly
                    count3 = lib.update_tracks_metadata_batch(
                        [t1, t2],
                        content_rating=None,
                        write_to_file=False,
                    )
                    self.assertEqual(count3, 2)
                    self.assertIsNone(t1.content_rating)
                    self.assertIsNone(t2.content_rating)
                    self.assertIsNone(lib.albums[0].content_rating)
                finally:
                    lib.shutdown()

    def test_load_external_audio_paths_matches_existing_library_track(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch("rondino.library.GLib.get_user_config_dir", return_value=tmp):
                lib = LibraryManager(
                    music_dirs=[Path(tmp) / "empty"],
                    auto_sync_on_startup=False,
                )
                try:
                    audio_file = Path(tmp) / "my song.mp3"
                    audio_file.write_bytes(b"fake")
                    trk = Track("t1", "My Song", "Artist", "Alb", "alb-1", 180, uri=audio_file.as_uri())
                    lib.tracks = [trk]
                    lib.albums = group_tracks_into_albums(lib.tracks)
                    lib._rebuild_lookups()

                    resolved = lib.load_external_audio_paths([audio_file])
                    self.assertEqual(len(resolved), 1)
                    self.assertIs(resolved[0], trk)
                finally:
                    lib.shutdown()

    def test_home_personalized_mixes_generation(self) -> None:
        from rondino.widgets.home_view import build_personalized_mixes

        with tempfile.TemporaryDirectory() as tmp:
            with patch("rondino.library.GLib.get_user_config_dir", return_value=tmp):
                lib = LibraryManager(
                    music_dirs=[Path(tmp) / "empty"],
                    auto_sync_on_startup=False,
                )
                try:
                    lib.tracks = [
                        Track("1", "Hit 1", "Art A", "Alb 1", "a1", 200, genre="Pop", play_count=10, rating=5, is_favorite=True, is_lossless=True, bit_depth=24, sample_rate=96000),
                        Track("2", "Hit 2", "Art B", "Alb 2", "a2", 210, genre="Pop", play_count=6, rating=4),
                        Track("3", "Hit 3", "Art C", "Alb 3", "a3", 190, genre="Pop", play_count=3),
                        Track("4", "Quiet 1", "Art D", "Alb 4", "a4", 220, genre="Rock", play_count=0),
                    ]
                    lib.albums = group_tracks_into_albums(lib.tracks)
                    lib._rebuild_lookups()

                    mixes = build_personalized_mixes(lib)
                    titles = [m.title for m in mixes]
                    self.assertIn(_("Heavy Rotation"), titles)
                    self.assertIn(_("Essentials"), titles)
                    self.assertIn(_("Rediscover"), titles)
                    self.assertIn(_("{genre} Mix").format(genre="Pop"), titles)
                    self.assertIn(_("Pure Sound"), titles)
                finally:
                    lib.shutdown()

    def test_startup_view_migrates_legacy_retrospectiva_to_home(self) -> None:
        import json
        from rondino.preferences import PreferencesStore

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "rondino"
            cfg.mkdir(parents=True)
            (cfg / "preferences.json").write_text(
                json.dumps({"startup_view": "retrospectiva"}), encoding="utf-8"
            )
            with patch("rondino.preferences.GLib.get_user_config_dir", return_value=tmp):
                prefs = PreferencesStore()
                self.assertEqual(prefs.startup_view, "home")

    def test_create_playlist_with_initial_tracks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch("rondino.library.GLib.get_user_config_dir", return_value=tmp):
                lib = LibraryManager(
                    music_dirs=[Path(tmp) / "empty"],
                    auto_sync_on_startup=False,
                )
                try:
                    t1 = Track("t1", "A", "Art", "Alb", "a1", 200, uri="file:///tmp/a.mp3")
                    t2 = Track("t2", "B", "Art", "Alb", "a1", 210, uri="file:///tmp/b.mp3")
                    lib.tracks = [t1, t2]
                    lib.albums = group_tracks_into_albums(lib.tracks)
                    lib._rebuild_lookups()

                    pl = lib.create_playlist(
                        name="Mix Teste",
                        description="Desc",
                        cover_id="style-aurora",
                        initial_tracks=[t1, t2, t1],
                    )
                    self.assertEqual(pl.name, "Mix Teste")
                    self.assertEqual([t.track_id for t in pl.tracks], ["t1", "t2"])
                finally:
                    lib.shutdown()

    def test_import_external_audio_organizes_into_rondino_musicas_artist_album_with_lrc(self) -> None:
        import struct, wave

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            music_dir = root / "Musicas"
            music_dir.mkdir()
            downloads_dir = root / "Downloads"
            downloads_dir.mkdir()

            # Create a real minimal FLAC or WAV (use real FLAC via mutagen? Or WAV + fallback, or real MP3/FLAC!)
            wav_file = downloads_dir / "track01.wav"
            with wave.open(str(wav_file), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(44100)
                wf.writeframes(struct.pack("<hh", 0, 0) * 4410)

            lrc_file = downloads_dir / "track01.lrc"
            lrc_file.write_text("[00:01.00] Hello Rondino\n", encoding="utf-8")

            with patch("rondino.library.GLib.get_user_config_dir", return_value=tmp):
                lib = LibraryManager(
                    music_dirs=[music_dir],
                    managed_dir=music_dir / "Rondino" / "Músicas",
                    auto_sync_on_startup=False,
                )
                try:
                    fake_meta = Track(
                        "m1",
                        "Back In Black",
                        "AC/DC",
                        "Back: In Black",
                        "a1",
                        200,
                        album_artist="AC/DC",
                        uri=wav_file.as_uri(),
                    )
                    with patch("rondino.scanner.discover_audio_file", return_value=fake_meta):
                        copied, imported, already = lib.import_external_audio_paths([wav_file])

                    self.assertEqual(imported, 1)
                    self.assertEqual(already, 0)
                    expected_audio = music_dir / "Rondino" / "Músicas" / "AC DC" / "Back In Black" / "track01.wav"
                    expected_lrc = expected_audio.with_suffix(".lrc")
                    self.assertEqual(copied, [expected_audio])
                    self.assertTrue(expected_audio.is_file())
                    self.assertTrue(expected_lrc.is_file())
                    self.assertIn("Hello Rondino", expected_lrc.read_text(encoding="utf-8"))
                    # Original file is preserved (copied, not moved/deleted)
                    self.assertTrue(wav_file.is_file())

                    # Re-importing the exact same file does NOT duplicate it
                    with patch("rondino.scanner.discover_audio_file", return_value=fake_meta):
                        copied2, imported2, already2 = lib.import_external_audio_paths([wav_file])
                    self.assertEqual(imported2, 0)
                    self.assertEqual(already2, 1)
                    self.assertEqual(copied2, [])

                    # Dropping a file already inside music_dir does NOT copy it
                    copied3, imported3, already3 = lib.import_external_audio_paths([expected_audio])
                    self.assertEqual(imported3, 0)
                    self.assertEqual(already3, 1)
                    self.assertEqual(copied3, [])

                    # Even if the cover/bytes of the library file changed (different hash!),
                    # re-dropping the original song with same title/artist/album/duration must NOT duplicate!
                    expected_audio.write_bytes(expected_audio.read_bytes() + b"\x00" * 128)
                    with patch("rondino.scanner.discover_audio_file", return_value=fake_meta):
                        copied4, imported4, already4 = lib.import_external_audio_paths([wav_file])
                    self.assertEqual(imported4, 0)
                    self.assertEqual(already4, 1)
                    self.assertEqual(copied4, [])
                    self.assertFalse(expected_audio.with_name("track01 (2).wav").exists())
                finally:
                    lib.shutdown()

    def test_online_services_preferences_persist(self) -> None:
        from rondino.preferences import PreferencesStore

        with tempfile.TemporaryDirectory() as tmp:
            with patch("rondino.preferences.GLib.get_user_config_dir", return_value=tmp):
                prefs = PreferencesStore()
                self.assertTrue(prefs.service_lrclib)
                self.assertTrue(prefs.service_deezer)
                self.assertTrue(prefs.service_itunes)
                self.assertTrue(prefs.service_musicbrainz)
                self.assertTrue(prefs.service_wikipedia)
                self.assertTrue(prefs.has_any_metadata_service)
                self.assertTrue(prefs.has_any_artist_service)

                prefs.service_lrclib = False
                prefs.service_deezer = False
                prefs.service_itunes = False
                prefs.service_musicbrainz = False
                prefs.service_wikipedia = False

                reloaded = PreferencesStore()
                self.assertFalse(reloaded.service_lrclib)
                self.assertFalse(reloaded.has_any_metadata_service)
                self.assertFalse(reloaded.has_any_artist_service)

    def test_remove_track_from_library_managed_vs_external_keep(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            music_dir = root / "Musicas"
            managed_dir = music_dir / "Rondino" / "Músicas" / "Artista X" / "Álbum Y"
            managed_dir.mkdir(parents=True)
            ext_file = music_dir / "external.mp3"
            ext_file.write_bytes(b"ext-audio")
            managed_file = managed_dir / "managed.mp3"
            managed_file.write_bytes(b"managed-audio")

            with patch("rondino.library.GLib.get_user_config_dir", return_value=tmp):
                lib = LibraryManager(
                    music_dirs=[music_dir],
                    managed_dir=music_dir / "Rondino" / "Músicas",
                    auto_sync_on_startup=False,
                )
                try:
                    t_ext = Track("t-ext", "Ext Song", "Art", "Alb", "a1", 180, uri=ext_file.as_uri())
                    t_man = Track("t-man", "Man Song", "Artista X", "Álbum Y", "a2", 180, uri=managed_file.as_uri())
                    lib.tracks = [t_ext, t_man]
                    lib.albums = group_tracks_into_albums(lib.tracks)
                    lib._rebuild_lookups()

                    self.assertFalse(lib.is_track_managed_by_rondino(t_ext))
                    self.assertTrue(lib.is_track_managed_by_rondino(t_man))

                    # Remove external track keeping file on disk
                    ok, _msg = lib.remove_track_from_library(t_ext, trash_file=False)
                    self.assertTrue(ok)
                    self.assertTrue(ext_file.is_file())
                    self.assertNotIn(t_ext, lib.tracks)
                    self.assertIn(t_ext.uri, lib._meta_store.get("excluded_uris", []))
                finally:
                    lib.shutdown()

    def test_empty_music_dirs_still_scans_and_imports_into_rondino_managed_folder(self) -> None:
        import struct, wave

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            music_dir = root / "Musicas"
            music_dir.mkdir()
            managed = music_dir / "Rondino" / "Músicas"

            # Two loose files inside ~/Musicas (which user REMOVED from music_dirs)
            loose_ignored = music_dir / "ignored.wav"
            loose_to_drop = music_dir / "dropped.wav"
            for f in (loose_ignored, loose_to_drop):
                with wave.open(str(f), "wb") as wf:
                    wf.setnchannels(2)
                    wf.setsampwidth(2)
                    wf.setframerate(44100)
                    wf.writeframes(struct.pack("<hh", 0, 0) * 4410)

            with (
                patch("rondino.library.GLib.get_user_config_dir", return_value=tmp),
                patch("rondino.scanner.GLib.get_user_cache_dir", return_value=tmp),
            ):
                # User removed ~/Musicas -> music_dirs=[]
                lib = LibraryManager(
                    music_dirs=[],
                    managed_dir=managed,
                    auto_sync_on_startup=False,
                )
                try:
                    # Dropping loose_to_drop (even though it lives in ~/Musicas!) MUST copy it
                    # into Rondino/Músicas/Artista/Álbum and rescan MUST find ONLY that imported track!
                    fake_meta = Track("d1", "Dropped Song", "Artist Z", "Album Z", "az", 1, uri=loose_to_drop.as_uri())
                    with patch("rondino.scanner.discover_audio_file", return_value=fake_meta):
                        copied, imported, already = lib.import_external_audio_paths([loose_to_drop])
                    self.assertEqual(imported, 1)
                    self.assertEqual(already, 0)
                    self.assertEqual(len(copied), 1)
                    self.assertTrue(managed in copied[0].parents)

                    count = lib.rescan()
                    self.assertEqual(count, 1)
                    self.assertEqual(len(lib.tracks), 1)
                    # ignored.wav in ~/Musicas was NOT scanned!
                    self.assertNotIn("ignored.wav", lib.tracks[0].uri)
                    self.assertIn("dropped.wav", lib.tracks[0].uri)
                finally:
                    lib.shutdown()


if __name__ == "__main__":
    unittest.main()
