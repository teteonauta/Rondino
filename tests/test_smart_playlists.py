"""Tests for Smart Playlist rule serialization, evaluation, and sorting."""

from __future__ import annotations

import unittest

from rondino.models import Track
from rondino.smart_playlists import (
    SmartPlaylistSpec,
    SmartRule,
    evaluate_smart_playlist,
    parse_duration_value,
)


class TestSmartPlaylists(unittest.TestCase):
    def setUp(self) -> None:
        self.tracks = [
            Track("1", "Águas de Março", "Elis Regina", "Elis & Tom", "a1", 212, year=1974, genre="MPB", is_favorite=True, play_count=12),
            Track("2", "Bohemian Rhapsody", "Queen", "A Night at the Opera", "a2", 355, year=1975, genre="Rock", is_favorite=True, play_count=5),
            Track("3", "Tempo Perdido", "Legião Urbana", "Dois", "a3", 302, year=1986, genre="Rock Nacional", is_favorite=False, play_count=20),
        ]

    def test_bool_rejected_as_int_limit_and_duration(self) -> None:
        spec = SmartPlaylistSpec.from_dict({"limit": True, "rules": []})
        self.assertIsNone(spec.limit)
        self.assertIsNone(parse_duration_value(True))
        self.assertEqual(parse_duration_value("3:32"), 212)

    def test_accent_insensitive_and_numeric_rules(self) -> None:
        spec = SmartPlaylistSpec(
            match_mode="all",
            rules=[
                SmartRule(field="title", operator="contains", value="aguas de marco"),
                SmartRule(field="year", operator="between", value=1970, value_end=1979),
            ],
        )
        res = evaluate_smart_playlist(spec, self.tracks)
        self.assertEqual([t.track_id for t in res], ["1"])

    def test_any_mode_sort_and_limit(self) -> None:
        spec = SmartPlaylistSpec(
            match_mode="any",
            rules=[
                SmartRule(field="genre", operator="contains", value="rock"),
                SmartRule(field="is_favorite", operator="is_true", value=True),
            ],
            sort_by="most-played",
            limit=2,
        )
        res = evaluate_smart_playlist(spec, self.tracks)
        self.assertEqual([t.track_id for t in res], ["3", "1"])

    def test_deterministic_random_sort(self) -> None:
        spec = SmartPlaylistSpec(match_mode="all", rules=[], sort_by="random")
        r1 = [t.track_id for t in evaluate_smart_playlist(spec, self.tracks, seed_key="pl-smart-1")]
        r2 = [t.track_id for t in evaluate_smart_playlist(spec, self.tracks, seed_key="pl-smart-1")]
        self.assertEqual(r1, r2)

    def test_audio_quality_rules_and_sorting(self) -> None:
        q_tracks = [
            Track("mp3", "Lossy Song", "A", "Alb", "a1", 200, audio_codec="MP3", bitrate=320000, sample_rate=44100, is_lossless=False),
            Track("cd", "CD FLAC", "A", "Alb", "a1", 200, audio_codec="FLAC", bit_depth=16, sample_rate=44100, is_lossless=True),
            Track("hires", "Hi-Res ALAC", "A", "Alb", "a1", 200, audio_codec="ALAC", bit_depth=24, sample_rate=96000, is_lossless=True),
        ]

        # Any lossless (includes both CD Lossless and Hi-Res Lossless)
        spec_all_lossless = SmartPlaylistSpec.from_dict(
            {
                "match_mode": "all",
                "rules": [{"field": "audio_quality", "operator": "is", "value": "any_lossless"}],
                "sort_by": "quality-desc",
            }
        )
        self.assertEqual([t.track_id for t in evaluate_smart_playlist(spec_all_lossless, q_tracks)], ["hires", "cd"])

        # Hi-Res only
        spec_hires = SmartPlaylistSpec(
            rules=[SmartRule(field="audio_quality", operator="is", value="hi-res")]
        )
        self.assertEqual([t.track_id for t in evaluate_smart_playlist(spec_hires, q_tracks)], ["hires"])

        # Standard CD Lossless only
        spec_cd = SmartPlaylistSpec(
            rules=[SmartRule(field="audio_quality", operator="is", value="lossless_standard")]
        )
        self.assertEqual([t.track_id for t in evaluate_smart_playlist(spec_cd, q_tracks)], ["cd"])

        # Lossy only + is_not
        spec_lossy = SmartPlaylistSpec(
            rules=[SmartRule(field="audio_quality", operator="is", value="lossy")]
        )
        self.assertEqual([t.track_id for t in evaluate_smart_playlist(spec_lossy, q_tracks)], ["mp3"])

        spec_not_hires = SmartPlaylistSpec(
            rules=[SmartRule(field="audio_quality", operator="is_not", value="hi-res")]
        )
        self.assertEqual({t.track_id for t in evaluate_smart_playlist(spec_not_hires, q_tracks)}, {"mp3", "cd"})

        # Codec + bit_depth + sample_rate rules
        spec_tech = SmartPlaylistSpec(
            rules=[
                SmartRule(field="audio_codec", operator="equals", value="alac"),
                SmartRule(field="bit_depth", operator="at_least", value=24),
                SmartRule(field="sample_rate", operator="greater_than", value=48000),
            ]
        )
        self.assertEqual([t.track_id for t in evaluate_smart_playlist(spec_tech, q_tracks)], ["hires"])


if __name__ == "__main__":
    unittest.main()
