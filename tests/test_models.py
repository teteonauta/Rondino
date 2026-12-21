"""Tests for Rondino core models, sorting, and formatting helpers."""

from __future__ import annotations

import unittest

from rondino.models import (
    Album,
    Playlist,
    Track,
    format_duration,
    format_remaining,
    natural_sort_key,
)


class TestModels(unittest.TestCase):
    def test_natural_sort_key_order_and_accents(self) -> None:
        items = ["Órbita", "Água", "Banana", "100%", "!Intro", "abacaxi"]
        ordered = sorted(items, key=natural_sort_key)
        self.assertEqual(ordered[0], "!Intro")
        self.assertEqual(ordered[1], "100%")
        # Accented letters sort naturally alongside plain A-Z
        self.assertEqual(ordered[2:], ["abacaxi", "Água", "Banana", "Órbita"])

    def test_format_duration_and_remaining(self) -> None:
        self.assertEqual(format_duration(0), "0:00")
        self.assertEqual(format_duration(65), "1:05")
        self.assertEqual(format_duration(3661), "1:01:01")
        self.assertEqual(format_remaining(30, 100), "-1:10")
        self.assertEqual(format_remaining(120, 100), "-0:00")

    def test_album_content_rating_and_discs(self) -> None:
        t1 = Track("1", "B", "Art", "Alb", "a1", 180, track_number=2, disc_number=1, content_rating="clean")
        t2 = Track("2", "A", "Art", "Alb", "a1", 200, track_number=1, disc_number=2, content_rating="explicit")
        t3 = Track("3", "C", "Art", "Alb", "a1", 150, track_number=1, disc_number=1)
        alb = Album("a1", "Alb", "Art", 2024, tracks=[t1, t2, t3])

        self.assertEqual(alb.content_rating, "explicit")
        self.assertTrue(alb.has_multiple_discs)
        self.assertEqual(alb.disc_numbers, [1, 2])
        self.assertEqual(alb.total_duration, 530)

        by_disc = alb.tracks_by_disc()
        self.assertEqual([t.track_id for t in by_disc[0][1]], ["3", "1"])
        self.assertEqual([t.track_id for t in by_disc[1][1]], ["2"])

        pl_clean = Playlist("p1", "Clean Only", tracks=[t1, t3])
        self.assertEqual(pl_clean.content_rating, "clean")


if __name__ == "__main__":
    unittest.main()
