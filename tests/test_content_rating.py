"""Tests for Explicit / Clean content rating normalization and ID3v2 TXXX parsing."""

from __future__ import annotations

import struct
import unittest

from rondino.content_rating import normalize_content_rating, parse_id3v2_txxx_frame


def _make_txxx(desc: str, val: str, encoding: int = 3, flags: bytes = b"\x00\x00") -> bytes:
    if encoding == 3:
        payload = bytes([3]) + desc.encode("utf-8") + b"\x00" + val.encode("utf-8")
    elif encoding == 1:
        payload = (
            bytes([1])
            + desc.encode("utf-16")
            + b"\x00\x00"
            + val.encode("utf-16")
        )
    else:
        payload = bytes([0]) + desc.encode("latin-1") + b"\x00" + val.encode("latin-1")
    return b"TXXX" + struct.pack(">I", len(payload)) + flags + payload


class TestContentRating(unittest.TestCase):
    def test_advisory_numeric_and_binary(self) -> None:
        self.assertEqual(normalize_content_rating(1, key="rtng"), "explicit")
        self.assertEqual(normalize_content_rating(4, key="rtng"), "explicit")
        self.assertEqual(normalize_content_rating(2, key="rtng"), "clean")
        self.assertIsNone(normalize_content_rating(0, key="rtng"))
        # Binary raw bytes inside ITUNESADVISORY freeform atom
        self.assertEqual(normalize_content_rating(b"\x01", key="ITUNESADVISORY"), "explicit")
        self.assertEqual(normalize_content_rating(b"\x02", key="ITUNESADVISORY"), "clean")
        self.assertIsNone(normalize_content_rating(b"\x00", key="ITUNESADVISORY"))

    def test_clean_and_explicit_boolean_semantics(self) -> None:
        self.assertEqual(normalize_content_rating("true", key="CLEAN"), "clean")
        self.assertEqual(normalize_content_rating(True, key="CLEAN"), "clean")
        self.assertIsNone(normalize_content_rating("false", key="EXPLICIT"))
        self.assertEqual(normalize_content_rating("explicit", key="CONTENTRATING"), "explicit")

    def test_id3v2_txxx_utf8_and_utf16(self) -> None:
        frame_utf8 = _make_txxx("ITUNESADVISORY", "1", encoding=3)
        self.assertEqual(parse_id3v2_txxx_frame(frame_utf8), ("ITUNESADVISORY", "1"))

        frame_utf16 = _make_txxx("CONTENTRATING", "Clean", encoding=1)
        self.assertEqual(parse_id3v2_txxx_frame(frame_utf16), ("CONTENTRATING", "Clean"))

    def test_id3v2_flags_handling(self) -> None:
        # ID3v2.3 compressed (0x80) or encrypted (0x40) must be skipped safely
        self.assertIsNone(parse_id3v2_txxx_frame(_make_txxx("EXPLICIT", "1", flags=b"\x00\x80")))
        self.assertIsNone(parse_id3v2_txxx_frame(_make_txxx("EXPLICIT", "1", flags=b"\x00\x40")))

        # ID3v2.3 grouping identity (0x20): 1-byte group ID prefix before encoding byte
        body = b"\x7f" + bytes([3]) + b"EXPLICIT\x001"
        frame_grp = b"TXXX" + struct.pack(">I", len(body)) + b"\x00\x20" + body
        self.assertEqual(parse_id3v2_txxx_frame(frame_grp), ("EXPLICIT", "1"))

        # ID3v2.4 Data Length Indicator (0x01) + Unsync (0x02)
        dli_body = b"\x00\x00\x00\x10" + bytes([3]) + b"ITUNESADVISORY\x002"
        frame_v24 = b"TXXX" + struct.pack(">I", len(dli_body)) + b"\x00\x03" + dli_body
        self.assertEqual(parse_id3v2_txxx_frame(frame_v24), ("ITUNESADVISORY", "2"))


if __name__ == "__main__":
    unittest.main()
