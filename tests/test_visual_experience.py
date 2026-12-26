"""Tests for Section 3: Audio quality badges, playback history, and smooth color transitions."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from rondino.models import Album, Track
from rondino.player import PlayerController
from rondino.scanner import scan_music_directories


def _make_track(
    tid: str,
    title: str = "Faixa",
    *,
    codec: str = "",
    sample_rate: int = 0,
    bit_depth: int = 0,
    bitrate: int = 0,
    is_lossless: bool = False,
) -> Track:
    return Track(
        track_id=tid,
        title=title,
        artist="Artista Teste",
        album="Álbum Teste",
        album_id="alb-test",
        duration=180,
        track_number=1,
        audio_codec=codec,
        sample_rate=sample_rate,
        bit_depth=bit_depth,
        bitrate=bitrate,
        is_lossless=is_lossless,
    )


class TestAudioQualityMetadata(unittest.TestCase):
    def test_track_quality_tiers_and_details(self) -> None:
        hires = _make_track(
            "t-hires",
            codec="FLAC",
            sample_rate=96000,
            bit_depth=24,
            is_lossless=True,
        )
        self.assertEqual(hires.quality_tier, "hi-res")
        self.assertIn("FLAC", hires.quality_detail_str)
        self.assertIn("24-bit", hires.quality_detail_str)
        self.assertIn("96 kHz", hires.quality_detail_str)

        cd_lossless = _make_track(
            "t-cd",
            codec="FLAC",
            sample_rate=44100,
            bit_depth=16,
            is_lossless=True,
        )
        self.assertEqual(cd_lossless.quality_tier, "lossless")
        self.assertIn("16-bit", cd_lossless.quality_detail_str)
        self.assertIn("44.1 kHz", cd_lossless.quality_detail_str)

        lossy = _make_track(
            "t-mp3",
            codec="MP3",
            sample_rate=44100,
            bitrate=320000,
            is_lossless=False,
        )
        self.assertEqual(lossy.quality_tier, "")
        self.assertIn("MP3", lossy.quality_detail_str)
        self.assertIn("320 kbps", lossy.quality_detail_str)

    def test_album_quality_inherits_highest_tier(self) -> None:
        t1 = _make_track("a1", codec="FLAC", sample_rate=44100, bit_depth=16, is_lossless=True)
        t2 = _make_track("a2", codec="FLAC", sample_rate=96000, bit_depth=24, is_lossless=True)
        alb = Album(
            album_id="alb-1",
            title="Hi-Res Album",
            artist="Artista",
            year=2024,
            genre="Eletrônica",
            tracks=[t1, t2],
        )
        self.assertEqual(alb.quality_tier, "hi-res")
        self.assertIn("96 kHz", alb.quality_detail_str)

        alb_lossy = Album(
            album_id="alb-2",
            title="MP3 Album",
            artist="Artista",
            year=2024,
            genre="Pop",
            tracks=[_make_track("m1", codec="MP3", bitrate=320000, is_lossless=False)],
        )
        self.assertEqual(alb_lossy.quality_tier, "")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_scanner_extracts_real_flac_audio_quality(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "music"
            cache_dir = Path(tmp) / "cache"
            music_dir.mkdir()
            flac_path = music_dir / "01-hires.flac"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:sample_rate=96000:duration=1",
                    "-sample_fmt",
                    "s32",
                    "-bits_per_raw_sample",
                    "24",
                    "-metadata",
                    "title=Teste Hi-Res",
                    "-metadata",
                    "artist=Orquestra",
                    "-metadata",
                    "album=Master",
                    str(flac_path),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            scan_res = scan_music_directories([music_dir])
            tracks = scan_res.tracks
            self.assertEqual(len(tracks), 1)
            trk = tracks[0]
            self.assertEqual(trk.audio_codec, "FLAC")
            self.assertTrue(trk.is_lossless)
            self.assertEqual(trk.sample_rate, 96000)
            self.assertGreaterEqual(trk.bit_depth, 24)
            self.assertEqual(trk.quality_tier, "hi-res")


class TestSessionPlaybackHistory(unittest.TestCase):
    def test_history_records_dedupes_caps_and_clears(self) -> None:
        player = PlayerController()
        try:
            tracks = [_make_track(f"h-{i}", title=f"Track {i}") for i in range(35)]
            # Simulate playing tracks through _record_session_history directly
            for trk in tracks:
                player._record_session_history(trk)

            hist = player.played_history
            self.assertEqual(len(hist), 30)
            # Most recent played track is at index 0
            self.assertEqual(hist[0].track_id, "h-34")
            self.assertEqual(hist[-1].track_id, "h-5")

            # Recording the exact same track twice in a row does not duplicate head
            player._record_session_history(tracks[34])
            self.assertEqual(len(player.played_history), 30)
            self.assertEqual(player.played_history[0].track_id, "h-34")
            self.assertEqual(player.played_history[1].track_id, "h-33")

            # Clearing history empties it
            player.clear_history()
            self.assertEqual(player.played_history, [])
        finally:
            player.shutdown()


class TestSidebarVisibilityPreferences(unittest.TestCase):
    def test_hidden_library_items_persist_and_validate(self) -> None:
        from unittest import mock
        from rondino.preferences import PreferencesStore

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("rondino.preferences.GLib.get_user_config_dir", return_value=tmp):
                prefs = PreferencesStore()
                self.assertEqual(prefs.hidden_library_items, [])

                prefs.hidden_library_items = ["composers", "genres", "invalid-key", "composers"]
                self.assertEqual(prefs.hidden_library_items, ["composers", "genres"])

                reloaded = PreferencesStore()
                self.assertEqual(reloaded.hidden_library_items, ["composers", "genres"])

                reloaded.hidden_library_items = []
                self.assertEqual(PreferencesStore().hidden_library_items, [])


class TestRepeatOneBehavior(unittest.TestCase):
    def test_repeat_one_replays_current_track_and_blocks_gapless_advance(self) -> None:
        player = PlayerController()
        try:
            t1 = _make_track("r-1", title="Faixa Um")
            t1.uri = "file:///tmp/fake1.flac"
            t2 = _make_track("r-2", title="Faixa Dois")
            t2.uri = "file:///tmp/fake2.flac"

            player.set_gapless_enabled(True)
            player.set_queue([t1, t2], start_index=0, autoplay=False)
            player.set_repeat_mode("one")

            # Gapless about-to-finish must NOT queue the next track when repeat_mode == "one"
            player._on_deck_about_to_finish(player._active_deck)
            self.assertIsNone(player._gapless_pending_index)

            # Natural end-of-track must keep current_index on t1 and reset position to start
            player._position = 179.0
            player._on_track_finished()
            self.assertEqual(player.current_track.track_id, "r-1")
            self.assertEqual(player.position, 0.0)

            # Pressing Next or Previous while repeat_mode == "one" also restarts t1 instead of skipping
            player._position = 42.0
            player.next_track()
            self.assertEqual(player.current_track.track_id, "r-1")
            self.assertEqual(player.position, 0.0)

            player._position = 1.0
            player.previous_track()
            self.assertEqual(player.current_track.track_id, "r-1")
            self.assertEqual(player.position, 0.0)

            # Even if about-to-finish fired BEFORE user enabled repeat_mode == "one",
            # enabling repeat_mode == "one" marks stale gapless and stream-start stays on t1!
            player.set_repeat_mode("off")
            player._active_deck.awaiting_initial_stream_start = False
            player._on_deck_about_to_finish(player._active_deck)
            self.assertEqual(player._gapless_pending_index, 1)

            player.set_repeat_mode("one")
            self.assertIsNone(player._gapless_pending_index)
            self.assertTrue(player._gapless_stale_queued)

            player._on_deck_stream_start(player._active_deck)
            self.assertEqual(player.current_track.track_id, "r-1")
        finally:
            player.shutdown()


class TestGrayscalePaletteExtraction(unittest.TestCase):
    def test_grayscale_cover_extracts_monochrome_palette(self) -> None:
        import colorsys
        from PIL import Image
        from rondino.cover_generator import (
            extract_palette_from_covers,
            normalize_surface_palette,
            tune_surface_color,
        )

        with tempfile.TemporaryDirectory() as tmp:
            bw_path = Path(tmp) / "bw_cover.png"
            img = Image.new("RGB", (64, 64))
            px = img.load()
            for y in range(64):
                for x in range(64):
                    g = 35 if x < 20 else (128 if x < 44 else 210)
                    px[x, y] = (g, g, g)
            img.save(bw_path)

            pal = extract_palette_from_covers((str(bw_path),))
            self.assertIsNotNone(pal)
            assert pal is not None
            self.assertEqual(len(pal), 4)

            norm = normalize_surface_palette(pal)
            self.assertEqual(len(norm), 4)
            # Every extracted & tuned color must remain neutral grayscale (not generic blue accent!)
            for c in norm:
                _h, s, _v = colorsys.rgb_to_hsv(*c)
                self.assertLess(s, 0.10)
                tuned_dark = tune_surface_color(c, is_dark=True)
                _hd, sd, _vd = colorsys.rgb_to_hsv(*tuned_dark)
                self.assertLess(sd, 0.11)


if __name__ == "__main__":
    unittest.main()
