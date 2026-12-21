"""Tests for LRC parsing, sidecar signatures, album grouping, and harmonic grid layout."""

from __future__ import annotations

import tempfile
from pathlib import Path
import unittest

from rondino.models import Track
from rondino.scanner import (
    _sidecar_signature,
    group_tracks_into_albums,
    parse_lrc_text,
)
from rondino.widgets.harmonic_grid import compute_harmonic_grid


class TestScannerAndLayout(unittest.TestCase):
    def test_lrc_header_and_footer_offset(self) -> None:
        raw_footer = "[00:10.00]Linha 1\n[00:20.50][00:30.00]Refrão\n[offset:500]\n"
        synced, plain = parse_lrc_text(raw_footer)
        self.assertEqual(plain, "")
        self.assertEqual(len(synced), 3)
        self.assertAlmostEqual(synced[0][0], 9.5, places=3)
        self.assertAlmostEqual(synced[1][0], 20.0, places=3)
        self.assertAlmostEqual(synced[2][0], 29.5, places=3)

    def test_lrc_enhanced_word_timestamps_stripped(self) -> None:
        synced, _ = parse_lrc_text("[00:05.00]<00:05.00>Olá <00:05.50>mundo")
        self.assertEqual(synced, [(5.0, "Olá mundo")])

    def test_sidecar_signature_skips_empty_lrc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "song.mp3"
            lrc = root / "song.lrc"
            txt = root / "song.txt"
            audio.write_bytes(b"")
            lrc.write_text("", encoding="utf-8")
            txt.write_text("Letra simples", encoding="utf-8")
            entries = {p.name.casefold(): p for p in root.iterdir()}
            sig = _sidecar_signature(audio, entries)
            self.assertTrue(sig.startswith(".txt:"))

    def test_group_tracks_into_albums_compilation(self) -> None:
        t1 = Track("1", "F1", "Artista A", "Coletânea", "", 180, album_artist="Various Artists", is_compilation=True)
        t2 = Track("2", "F2", "Artista B", "Coletânea", "", 190, album_artist="Various Artists", is_compilation=True)
        albums = group_tracks_into_albums([t1, t2])
        self.assertEqual(len(albums), 1)
        self.assertTrue(albums[0].is_compilation)
        self.assertEqual(len(albums[0].tracks), 2)

    def test_harmonic_grid_invariants(self) -> None:
        cols_narrow, gap_narrow, start_narrow = compute_harmonic_grid(220, 152)
        self.assertEqual(cols_narrow, 1)
        self.assertEqual(gap_narrow, 0)
        self.assertGreaterEqual(start_narrow, 16)

        cols_wide, gap_wide, start_wide = compute_harmonic_grid(900, 152)
        self.assertGreaterEqual(cols_wide, 4)
        self.assertGreaterEqual(gap_wide, 12)
        self.assertGreaterEqual(start_wide, 16)


if __name__ == "__main__":
    unittest.main()
