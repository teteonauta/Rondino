"""Tests for audio effects presets, audio preferences persistence, ReplayGain, EQ, and Sleep Timer."""

from __future__ import annotations

import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from rondino.audio_effects import (
    EQ_MAX_DB,
    EQ_MIN_DB,
    clamp_eq_gain,
    detect_matching_preset,
    get_preset_bands,
    normalize_eq_bands,
)
from rondino.models import Track
from rondino.player import PlayerController
from rondino.preferences import PreferencesStore


class TestAudioEffects(unittest.TestCase):
    def test_clamp_and_normalize_eq_bands(self) -> None:
        self.assertEqual(clamp_eq_gain(20.0), EQ_MAX_DB)
        self.assertEqual(clamp_eq_gain(-25.0), EQ_MIN_DB)
        self.assertEqual(clamp_eq_gain(True), 0.0)
        self.assertEqual(clamp_eq_gain(float("nan")), 0.0)

        norm = normalize_eq_bands([5.0, -3.5, 99.0])
        self.assertEqual(len(norm), 10)
        self.assertEqual(norm[:4], [5.0, -3.5, 12.0, 0.0])

    def test_preset_detection(self) -> None:
        rock = get_preset_bands("rock")
        self.assertEqual(detect_matching_preset(rock), "rock")
        rock[0] += 1.0
        self.assertEqual(detect_matching_preset(rock), "custom")


class TestAudioPreferencesAndPlayer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg_dir = Path(self._tmp.name) / "config"
        self._p_cfg = patch("gi.repository.GLib.get_user_config_dir", return_value=str(self.cfg_dir))
        self._p_cfg.start()

    def tearDown(self) -> None:
        self._p_cfg.stop()
        self._tmp.cleanup()

    def test_audio_preferences_persist_and_validate(self) -> None:
        prefs = PreferencesStore()
        self.assertTrue(prefs.gapless_playback)
        self.assertFalse(prefs.crossfade_enabled)
        self.assertEqual(prefs.crossfade_seconds, 4)
        self.assertFalse(prefs.sound_check)
        self.assertEqual(prefs.replaygain_mode, "track")
        self.assertFalse(prefs.eq_enabled)

        prefs.gapless_playback = False
        prefs.crossfade_enabled = True
        prefs.crossfade_seconds = 9
        prefs.sound_check = True
        prefs.replaygain_mode = "album"
        prefs.eq_enabled = True
        prefs.eq_preset = "rock"
        prefs.eq_bands = get_preset_bands("rock")

        reloaded = PreferencesStore()
        self.assertFalse(reloaded.gapless_playback)
        self.assertTrue(reloaded.crossfade_enabled)
        self.assertEqual(reloaded.crossfade_seconds, 9)
        self.assertTrue(reloaded.sound_check)
        self.assertEqual(reloaded.replaygain_mode, "album")
        self.assertTrue(reloaded.eq_enabled)
        self.assertEqual(reloaded.eq_preset, "rock")
        self.assertEqual(reloaded.eq_bands, get_preset_bands("rock"))

    def test_player_replaygain_and_equalizer_pipeline(self) -> None:
        player = PlayerController()
        try:
            # Equalizer element attached on both decks
            self.assertIsNotNone(player._deck_a.eq)
            self.assertIsNotNone(player._deck_b.eq)

            # Sound Check disabled initially -> no rgvolume in chain
            self.assertIsNone(player._deck_a.rgvolume)

            # Enable Sound Check (ReplayGain track mode)
            player.set_sound_check(True, "track")
            self.assertIsNotNone(player._deck_a.rgvolume)
            self.assertIsNotNone(player._deck_a.rglimiter)
            self.assertFalse(player._deck_a.rgvolume.get_property("album-mode"))

            # Switch ReplayGain to album mode live
            player.set_sound_check(True, "album")
            self.assertTrue(player._deck_a.rgvolume.get_property("album-mode"))
            self.assertTrue(player._deck_b.rgvolume.get_property("album-mode"))

            # Enable EQ and verify gains apply live to both decks
            rock = get_preset_bands("rock")
            player.set_equalizer(True, rock)
            self.assertAlmostEqual(player._deck_a.eq.get_property("band0"), rock[0], places=2)
            self.assertAlmostEqual(player._deck_b.eq.get_property("band0"), rock[0], places=2)

            # Single band live tweak
            player.set_eq_band(2, 6.5)
            self.assertAlmostEqual(player._deck_a.eq.get_property("band2"), 6.5, places=2)

            # Disabling EQ flattens hardware output without losing saved bands
            player.set_equalizer(False)
            self.assertAlmostEqual(player._deck_a.eq.get_property("band0"), 0.0, places=2)
            self.assertEqual(player.eq_bands[2], 6.5)
        finally:
            player.shutdown()

    def test_sleep_timer_end_of_track_and_countdown(self) -> None:
        player = PlayerController()
        triggered: list[bool] = []
        changed: list[tuple[int, bool]] = []
        player.connect("sleep-timer-triggered", lambda _p: triggered.append(True))
        player.connect("sleep-timer-changed", lambda _p, rem, eot: changed.append((rem, eot)))

        try:
            t1 = Track("1", "Track 1", "Art", "Alb", "a1", 10, uri="")
            t2 = Track("2", "Track 2", "Art", "Alb", "a1", 10, uri="")
            player.set_queue([t1, t2], start_index=0, autoplay=True)

            # Countdown timer activation & cancellation
            player.set_sleep_timer(15)
            self.assertEqual(player.sleep_timer_remaining, 900)
            self.assertTrue(player.sleep_timer_active)
            player.cancel_sleep_timer()
            self.assertFalse(player.sleep_timer_active)

            # End-of-track timer must pause at end of t1 instead of advancing to t2
            player.set_sleep_timer_end_of_track()
            self.assertTrue(player.sleep_timer_end_of_track)
            player._on_track_finished()

            self.assertFalse(player.is_playing)
            self.assertEqual(player.current_index, 0)
            self.assertFalse(player.sleep_timer_end_of_track)
            self.assertEqual(len(triggered), 1)
        finally:
            player.shutdown()


if __name__ == "__main__":
    unittest.main()
