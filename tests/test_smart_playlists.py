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


if __name__ == "__main__":
    unittest.main()
