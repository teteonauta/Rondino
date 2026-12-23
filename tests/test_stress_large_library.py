"""Stress tests for 20,000-track libraries plus tests for new preferences, session restore, and UI views."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from rondino.library import LibraryManager
from rondino.models import Track
from rondino.preferences import PreferencesStore
from rondino.scanner import group_tracks_into_albums
from rondino.smart_playlists import SmartPlaylistSpec, SmartRule, evaluate_smart_playlist


def _build_synthetic_tracks(count: int = 20_000) -> list[Track]:
    genres = [
        "Pop",
        "Rock",
        "Indie",
        "Electronic",
        "Jazz",
        "Classical",
        "Hip-Hop",
        "MPB",
        "R&B",
        "Soundtrack",
    ]
    tracks: list[Track] = []
    for i in range(count):
        alb_idx = i // 10  # 2,000 albums
        art_idx = alb_idx % 1_500  # 1,500 artists
        comp_idx = alb_idx % 500  # 500 composers
        tracks.append(
            Track(
                track_id=f"syn-{i}",
                title=f"Faixa Sintética {i % 10 + 1} ({alb_idx})",
                artist=f"Artista {art_idx:04d}",
                album=f"Álbum {alb_idx:04d}",
                album_id=f"alb-{alb_idx:04d}",
                duration=180 + (i % 140),
                track_number=(i % 10) + 1,
                disc_number=1,
                year=1990 + (alb_idx % 36),
                genre=genres[alb_idx % len(genres)],
                composer=f"Compositor {comp_idx:03d}" if i % 4 != 0 else "",
                play_count=(i * 7) % 45,
                rating=(i % 6),
                skip_count=(i % 5),
                is_favorite=(i % 29 == 0),
                added_order=i,
                uri=f"file:///tmp/rondino-nonexistent-stress/alb-{alb_idx:04d}/trk-{i:05d}.flac",
                sample_rate=96000 if i % 5 == 0 else 44100,
                bit_depth=24 if i % 5 == 0 else 16,
                is_lossless=(i % 3 == 0),
                audio_codec="FLAC" if i % 3 == 0 else "MP3",
            )
        )
    return tracks


class TestPreferencesAndSession(unittest.TestCase):
    def test_new_preferences_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch("rondino.preferences.GLib.get_user_config_dir", return_value=tmp):
                prefs = PreferencesStore()
                self.assertTrue(prefs.restore_session_on_startup)
                self.assertTrue(prefs.auto_scan_on_startup)
                self.assertFalse(prefs.desktop_notifications)
                self.assertTrue(prefs.animated_stage_backdrop)
                self.assertTrue(prefs.show_audio_quality_badges)
                self.assertTrue(prefs.show_content_rating_badges)

                prefs.restore_session_on_startup = False
                prefs.auto_scan_on_startup = False
                prefs.desktop_notifications = True
                prefs.animated_stage_backdrop = False
                prefs.show_audio_quality_badges = False
                prefs.show_content_rating_badges = False

                reloaded = PreferencesStore()
                self.assertFalse(reloaded.restore_session_on_startup)
                self.assertFalse(reloaded.auto_scan_on_startup)
                self.assertTrue(reloaded.desktop_notifications)
                self.assertFalse(reloaded.animated_stage_backdrop)
                self.assertFalse(reloaded.show_audio_quality_badges)
                self.assertFalse(reloaded.show_content_rating_badges)

    def test_playback_session_windowing_large_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch("rondino.preferences.GLib.get_user_config_dir", return_value=tmp):
                prefs = PreferencesStore()
                uris = [f"file:///music/song-{i:04d}.flac" for i in range(2_000)]
                prefs.save_playback_session(
                    uris=uris,
                    current_index=1_234,
                    position=87.5,
                    shuffle=True,
                    repeat_mode="one",
                )
                loaded = prefs.load_playback_session()
                self.assertIsNotNone(loaded)
                assert loaded is not None
                saved_uris = loaded["uris"]
                saved_idx = loaded["index"]
                self.assertLessEqual(len(saved_uris), 500)
                self.assertEqual(saved_uris[saved_idx], "file:///music/song-1234.flac")
                self.assertAlmostEqual(loaded["position"], 87.5, places=1)
                self.assertTrue(loaded["shuffle"])
                self.assertEqual(loaded["repeat"], "one")


class TestLargeLibraryStress(unittest.TestCase):
    """Benchmark core engine & GTK widgets with 20,000 tracks / 2,000 albums / 1,500 artists."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tracks = _build_synthetic_tracks(20_000)

    def test_grouping_smart_playlist_and_duplicates_20k(self) -> None:
        t0 = time.perf_counter()
        albums = group_tracks_into_albums(self.tracks)
        dt_group = (time.perf_counter() - t0) * 1000
        self.assertEqual(len(albums), 2_000)
        self.assertLess(dt_group, 2_000.0, f"group_tracks_into_albums(20k) too slow: {dt_group:.1f}ms")

        spec = SmartPlaylistSpec(
            match_mode="all",
            rules=[
                SmartRule(field="rating", operator="at_least", value="4"),
                SmartRule(field="skip_count", operator="equals", value="0"),
                SmartRule(field="genre", operator="contains", value="Rock"),
            ],
            limit=100,
            sort_by="most-played",
        )
        t1 = time.perf_counter()
        matched = evaluate_smart_playlist(spec, self.tracks, seed_key="stress")
        dt_smart = (time.perf_counter() - t1) * 1000
        self.assertGreater(len(matched), 0)
        self.assertLessEqual(len(matched), 100)
        self.assertLess(dt_smart, 500.0, f"evaluate_smart_playlist(20k) too slow: {dt_smart:.1f}ms")

        with tempfile.TemporaryDirectory() as tmp:
            with patch("rondino.library.GLib.get_user_config_dir", return_value=tmp):
                lib = LibraryManager(
                    music_dirs=[Path(tmp) / "empty-music"],
                    auto_sync_on_startup=False,
                )
                lib.tracks = list(self.tracks)
                lib.albums = list(albums)
                lib._rebuild_lookups()

                t2 = time.perf_counter()
                dups = lib.find_duplicate_tracks()
                dt_dups = (time.perf_counter() - t2) * 1000
                self.assertEqual(len(dups), 0)
                self.assertLess(dt_dups, 500.0, f"find_duplicate_tracks(20k) too slow: {dt_dups:.1f}ms")

                t3 = time.perf_counter()
                for i in range(1_000):
                    self.assertIsNotNone(lib.get_album(albums[i].album_id))
                dt_lookup = (time.perf_counter() - t3) * 1000
                self.assertLess(dt_lookup, 100.0)
                lib.shutdown()

    def test_player_queue_operations_20k(self) -> None:
        from rondino.player import PlayerController

        player = PlayerController()
        try:
            t0 = time.perf_counter()
            player.set_queue(self.tracks, start_index=0, autoplay=False)
            dt_set = (time.perf_counter() - t0) * 1000
            self.assertEqual(len(player.queue), 20_000)
            self.assertLess(dt_set, 200.0, f"player.set_queue(20k) too slow: {dt_set:.1f}ms")

            t1 = time.perf_counter()
            player.set_shuffle(True)
            dt_shuf = (time.perf_counter() - t1) * 1000
            self.assertLess(dt_shuf, 250.0, f"player.set_shuffle(20k) too slow: {dt_shuf:.1f}ms")

            t2 = time.perf_counter()
            player.play_next([self.tracks[999]])
            player.move_queue_item(1, 5)
            dt_ops = (time.perf_counter() - t2) * 1000
            self.assertLess(dt_ops, 50.0)
        finally:
            player.shutdown()

    def test_gtk_views_20k_responsiveness_and_badges(self) -> None:
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            self.skipTest("No graphical display available for GTK widget stress test")

        import gi

        gi.require_version("Adw", "1")
        gi.require_version("Gtk", "4.0")
        from gi.repository import Adw, Gtk

        Adw.init()
        from rondino.player import PlayerController
        from rondino.widgets.artists_view import ArtistsView
        from rondino.widgets.audio_quality_badge import AudioQualityBadge
        from rondino.widgets.composers_view import ComposersView
        from rondino.widgets.content_badge import ContentRatingBadge
        from rondino.widgets.home_view import HomeView
        from rondino.widgets.songs_view import SongsTable

        with tempfile.TemporaryDirectory() as tmp:
            with patch("rondino.library.GLib.get_user_config_dir", return_value=tmp):
                lib = LibraryManager(
                    music_dirs=[Path(tmp) / "empty-music"],
                    auto_sync_on_startup=False,
                )
                albums = group_tracks_into_albums(self.tracks)
                lib.tracks = list(self.tracks)
                lib.albums = list(albums)
                lib._rebuild_lookups()
                player = PlayerController()

                try:
                    # 1. Global badge toggle check
                    qb = AudioQualityBadge(compact=False)
                    qb.set_item(self.tracks[0])
                    cb = ContentRatingBadge("explicit")
                    self.assertTrue(qb.get_visible())
                    self.assertTrue(cb.get_visible())
                    AudioQualityBadge.set_global_enabled(False)
                    ContentRatingBadge.set_global_enabled(False)
                    self.assertFalse(qb.get_visible())
                    self.assertFalse(cb.get_visible())
                    AudioQualityBadge.set_global_enabled(True)
                    ContentRatingBadge.set_global_enabled(True)
                    self.assertTrue(qb.get_visible())
                    self.assertTrue(cb.get_visible())

                    # 2. SongsTable (20,000 tracks)
                    table = SongsTable(player=player, library=lib)
                    t0 = time.perf_counter()
                    table.set_tracks(self.tracks)
                    dt_songs = (time.perf_counter() - t0) * 1000
                    self.assertLess(dt_songs, 800.0, f"SongsTable(20k) too slow: {dt_songs:.1f}ms")

                    t1 = time.perf_counter()
                    table.set_search_query("Artista 0420")
                    dt_search = (time.perf_counter() - t1) * 1000
                    self.assertLess(dt_search, 300.0, f"SongsTable search(20k) too slow: {dt_search:.1f}ms")

                    # 3. ArtistsView (1,500 artists, 20,000 tracks) — batch-streamed!
                    artists_view = ArtistsView(library=lib, player=player)
                    t2 = time.perf_counter()
                    artists_view._rebuild_artists_list()
                    dt_artists = (time.perf_counter() - t2) * 1000
                    self.assertLess(
                        dt_artists,
                        350.0,
                        f"ArtistsView initial batch(1500 artists / 20k tracks) too slow: {dt_artists:.1f}ms",
                    )
                    # Ensure selecting a late artist before idle streaming completes still works!
                    self.assertTrue(artists_view.select_artist("Artista 1450"))
                    self.assertEqual(artists_view._selected_artist, "Artista 1450")

                    # 4. ComposersView (500 composers, 20,000 tracks) — batch-streamed!
                    composers_view = ComposersView(library=lib, player=player)
                    t3 = time.perf_counter()
                    composers_view._rebuild_composers_list()
                    dt_composers = (time.perf_counter() - t3) * 1000
                    self.assertLess(
                        dt_composers,
                        350.0,
                        f"ComposersView initial batch(500 composers / 20k tracks) too slow: {dt_composers:.1f}ms",
                    )

                    # 5. HomeView (20,000 tracks)
                    home_view = HomeView(library=lib, player=player)
                    t4 = time.perf_counter()
                    home_view._rebuild_shelves()
                    dt_home = (time.perf_counter() - t4) * 1000
                    self.assertLess(dt_home, 600.0, f"HomeView(20k) too slow: {dt_home:.1f}ms")

                    print(
                        f"\n[STRESS 20k] SongsTable={dt_songs:.1f}ms "
                        f"Search={dt_search:.1f}ms "
                        f"ArtistsView={dt_artists:.1f}ms "
                        f"ComposersView={dt_composers:.1f}ms "
                        f"HomeView={dt_home:.1f}ms"
                    )
                finally:
                    player.shutdown()
                    lib.shutdown()


if __name__ == "__main__":
    unittest.main()
