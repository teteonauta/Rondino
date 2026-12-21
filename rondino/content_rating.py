"""Explicit / Clean content rating extraction and normalization across audio formats.

Normalizes metadata tags from:
- MP4 / M4A / ALAC iTunes atoms (`rtng` and freeform `----` atoms via `private-qt-tag`)
- MP3 ID3v2 `TXXX` / `TXX` frames (`ITUNESADVISORY`, `CONTENTRATING`, `CONTENT RATING`,
  `EXPLICIT`, `CLEAN` via `private-id3v2-frame`)
- FLAC / OGG Vorbis / Opus Vorbis Comments (`ITUNESADVISORY`, `CONTENTRATING`,
  `CONTENT_RATING`, `EXPLICIT`, `CLEAN` via `extended-comment`)

Canonical return values:
    - ``"explicit"``
    - ``"clean"``
    - ``None`` (unmarked / unknown / advisory 0)
"""

from __future__ import annotations

import struct
from typing import Literal

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

ContentRating = Literal["explicit", "clean"] | None

# Canonical normalized tag keys
_ADVISORY_KEYS: frozenset[str] = frozenset({"RTNG", "ITUNESADVISORY"})
_RATING_TEXT_KEYS: frozenset[str] = frozenset(
    {
        "CONTENTRATING",
        "CONTENT RATING",
        "CONTENT_RATING",
        "EXPLICIT",
        "CLEAN",
    }
)
_ALL_KNOWN_KEYS: frozenset[str] = _ADVISORY_KEYS | _RATING_TEXT_KEYS

_EXPLICIT_WORDS: frozenset[str] = frozenset({"explicit", "explict", "true", "yes"})
_CLEAN_WORDS: frozenset[str] = frozenset({"clean", "not explicit", "not_explicit"})


def _normalize_key(key: str | None) -> str:
    if not key:
        return ""
    # Strip NULs, collapse whitespace, uppercase
    cleaned = key.replace("\x00", "").strip()
    return " ".join(cleaned.upper().split())


def _decode_bytes_safe(raw: bytes | bytearray | memoryview, *, prefer_int: bool = False) -> str | int | None:
    data = bytes(raw)
    if not data:
        return None
    if prefer_int and len(data) in (1, 2, 4, 8):
        int_val = int.from_bytes(data, byteorder="big", signed=False)
        if int_val in (0, 1, 2, 4):
            return int_val
    for enc in ("utf-8", "utf-16", "latin-1"):
        try:
            text = data.decode(enc, errors="strict").replace("\x00", "").strip()
            if text:
                return text
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace").replace("\x00", "").strip() or None


def normalize_content_rating(raw_value: object, *, key: str | None = None) -> ContentRating:
    """Normalize any raw tag value into ``'explicit'``, ``'clean'``, or ``None``.

    Safely handles ``list``, ``tuple``, ``set``, ``bytes``, ``bytearray``, ``memoryview``,
    ``bool``, ``int``, ``float``, ``str``, and ``None`` without raising on malformed inputs.
    """
    try:
        if raw_value is None:
            return None

        if isinstance(raw_value, (list, tuple, set)):
            for item in raw_value:
                res = normalize_content_rating(item, key=key)
                if res is not None:
                    return res
            return None

        norm_key = _normalize_key(key)
        is_advisory = norm_key in _ADVISORY_KEYS
        is_clean_key = norm_key == "CLEAN"
        is_explicit_key = norm_key == "EXPLICIT"

        if isinstance(raw_value, (bytes, bytearray, memoryview)):
            decoded = _decode_bytes_safe(raw_value, prefer_int=is_advisory)
            if decoded is None:
                return None
            return normalize_content_rating(decoded, key=key)

        if isinstance(raw_value, bool):
            if not raw_value:
                return None
            return "clean" if is_clean_key else "explicit"

        if isinstance(raw_value, float):
            if raw_value.is_integer():
                raw_value = int(raw_value)
            else:
                return None

        if isinstance(raw_value, int):
            if is_clean_key:
                return "clean" if raw_value == 1 else None
            if is_explicit_key:
                return "explicit" if raw_value in (1, 4) else None
            # Standard iTunes rtng / ITUNESADVISORY / generic numeric rating
            if raw_value in (1, 4):
                return "explicit"
            if raw_value == 2:
                return "clean"
            return None

        if not isinstance(raw_value, str):
            return None

        text = " ".join(raw_value.replace("\x00", "").strip().split()).casefold()
        if not text:
            return None

        # Canonical advisory numeric tags: rtng, ITUNESADVISORY
        if is_advisory:
            if text in ("1", "4"):
                return "explicit"
            if text == "2":
                return "clean"
            if text == "0":
                return None
            # Graceful text fallback if a tagger wrote words into ITUNESADVISORY
            if text in ("explicit", "explict"):
                return "explicit"
            if text in _CLEAN_WORDS:
                return "clean"
            return None

        # CLEAN tag key: avoid misclassifying CLEAN=true/yes/1 as explicit
        if is_clean_key:
            if text in _CLEAN_WORDS or text in ("true", "yes", "1"):
                return "clean"
            if text in ("explicit", "explict"):
                return "explicit"
            return None

        # CONTENTRATING / CONTENT RATING / CONTENT_RATING / EXPLICIT / generic
        if text in _EXPLICIT_WORDS:
            return "explicit"
        if text in _CLEAN_WORDS:
            return "clean"

        if is_explicit_key:
            if text in ("1", "4"):
                return "explicit"
            return None

        # Numeric values inside CONTENTRATING or generic calls
        if text in ("1", "4"):
            return "explicit"
        if text == "2":
            return "clean"
        return None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Binary parsers for GStreamer private tag samples (ID3v2 & MP4/QuickTime)
# ---------------------------------------------------------------------------


def _split_utf16_nul(data: bytes) -> tuple[bytes, bytes]:
    """Split a UTF-16 byte buffer at the first 2-byte-aligned NUL terminator (0x0000)."""
    end = len(data) - (len(data) % 2)
    for i in range(0, end, 2):
        if data[i] == 0 and data[i + 1] == 0:
            return data[:i], data[i + 2 :]
    return data, b""


def _decode_id3_text(raw: bytes, encoding: int) -> str:
    if not raw:
        return ""
    if encoding == 0:
        return raw.decode("latin-1", errors="replace").rstrip("\x00").strip()
    if encoding == 1:
        # Strip trailing NUL code units while keeping even length
        trimmed = raw
        while len(trimmed) >= 2 and trimmed[-2:] == b"\x00\x00":
            trimmed = trimmed[:-2]
        if not trimmed:
            return ""
        try:
            return trimmed.decode("utf-16", errors="replace").replace("\x00", "").strip()
        except UnicodeError:
            return trimmed.decode("latin-1", errors="replace").replace("\x00", "").strip()
    if encoding == 2:
        trimmed = raw
        while len(trimmed) >= 2 and trimmed[-2:] == b"\x00\x00":
            trimmed = trimmed[:-2]
        return trimmed.decode("utf-16-be", errors="replace").replace("\x00", "").strip()
    # encoding == 3 (UTF-8) or unknown fallback
    return raw.decode("utf-8", errors="replace").rstrip("\x00").strip()


def parse_id3v2_txxx_frame(raw_frame: bytes) -> tuple[str, str] | None:
    """Parse a raw ID3v2 TXXX (v2.3/v2.4) or TXX (v2.2) frame into ``(description, value)``."""
    try:
        if not raw_frame or len(raw_frame) < 7:
            return None

        if raw_frame[:4] == b"TXXX":
            if len(raw_frame) < 11:
                return None
            flags = raw_frame[8:10]
            payload = raw_frame[10:]
            fmt_flags = flags[1]
            # ID3v2.3: compression=0x80, encryption=0x40, grouping=0x20
            # ID3v2.4: grouping=0x40, compression=0x08, encryption=0x04, unsync=0x02, dli=0x01
            # Skip compressed/encrypted frames safely (v2.3 0x80/0x40 when v2.4 low bits unset, or v2.4 0x0C)
            if (fmt_flags & 0x8C) != 0:
                return None
            # Handle v2.3 encryption (0x40) vs v2.4 grouping (0x40): if any v2.4 flag bit is set,
            # treat 0x40 as v2.4 grouping (1-byte prefix); otherwise reject conservatively as encrypted.
            if (fmt_flags & 0x40) != 0:
                if (fmt_flags & 0x03) != 0 and len(payload) > 1:
                    payload = payload[1:]
                else:
                    return None
            # ID3v2.3 grouping identity adds a 1-byte group identifier prefix
            if (fmt_flags & 0x20) != 0 and len(payload) > 1:
                payload = payload[1:]
            # ID3v2.4 Data Length Indicator adds a 4-byte syncsafe length prefix
            if (fmt_flags & 0x01) != 0 and len(payload) > 4:
                payload = payload[4:]
            # ID3v2.4 Unsynchronisation inserts 0x00 after every 0xFF
            if (fmt_flags & 0x02) != 0:
                payload = payload.replace(b"\xff\x00", b"\xff")
        elif raw_frame[:3] == b"TXX":
            payload = raw_frame[6:]
        else:
            return None

        if len(payload) < 2:
            return None

        encoding = payload[0]
        body = payload[1:]

        if encoding in (1, 2):
            desc_raw, val_raw = _split_utf16_nul(body)
        else:
            sep_idx = body.find(b"\x00")
            if sep_idx == -1:
                return None
            desc_raw, val_raw = body[:sep_idx], body[sep_idx + 1 :]

        desc = _decode_id3_text(desc_raw, encoding)
        val = _decode_id3_text(val_raw, encoding)
        if not desc:
            return None
        return desc, val
    except Exception:
        return None


def _parse_mp4_data_boxes(buf: bytes) -> list[tuple[int, bytes]]:
    """Extract ``(type_indicator, payload)`` pairs from MP4 ``data`` sub-boxes."""
    results: list[tuple[int, bytes]] = []
    pos = 0
    total = len(buf)
    while pos + 8 <= total:
        box_size, box_type = struct.unpack(">I4s", buf[pos : pos + 8])
        if box_size == 0:
            box_size = total - pos
        if box_size < 8 or pos + box_size > total:
            break
        if box_type == b"data" and box_size >= 16:
            type_ind = struct.unpack(">I", buf[pos + 8 : pos + 12])[0] & 0x00FFFFFF
            payload = buf[pos + 16 : pos + box_size]
            results.append((type_ind, payload))
        pos += box_size
    return results


def _decode_mp4_data_value(type_ind: int, payload: bytes) -> int | str | bytes | None:
    if not payload:
        return None
    if type_ind in (0, 21, 22):  # Implicit / signed int / unsigned int
        if len(payload) in (1, 2, 4, 8):
            return int.from_bytes(payload, byteorder="big", signed=(type_ind == 21))
        return payload
    if type_ind == 1:  # UTF-8 text
        return payload.decode("utf-8", errors="replace").replace("\x00", "").strip()
    if type_ind == 2:  # UTF-16BE text
        return payload.decode("utf-16-be", errors="replace").replace("\x00", "").strip()
    return payload


def parse_mp4_qt_atom(raw_atom: bytes) -> tuple[str, object] | None:
    """Parse a raw MP4/QuickTime atom from GStreamer's ``private-qt-tag`` sample.

    Supports:
    - Standard iTunes ``rtng`` atom -> ``("rtng", int_or_str)``
    - Freeform ``----`` atom (``mean`` + ``name`` + ``data``) -> ``(name, value)``
    """
    try:
        if not raw_atom or len(raw_atom) < 8:
            return None

        box_size, box_type = struct.unpack(">I4s", raw_atom[:8])
        end = min(len(raw_atom), box_size) if box_size >= 8 else len(raw_atom)
        inner = raw_atom[8:end]

        if box_type == b"rtng":
            data_boxes = _parse_mp4_data_boxes(inner)
            if data_boxes:
                for type_ind, payload in data_boxes:
                    val = _decode_mp4_data_value(type_ind, payload)
                    if val is not None:
                        return "rtng", val
                return None
            # Some stripped samples may contain only the raw payload byte(s)
            if inner:
                return "rtng", inner
            return None

        if box_type == b"----":
            # Freeform iTunes atom: contains `mean`, `name`, and `data` sub-boxes
            name_str = ""
            values: list[object] = []
            pos = 0
            total = len(inner)
            while pos + 8 <= total:
                sub_size, sub_type = struct.unpack(">I4s", inner[pos : pos + 8])
                if sub_size == 0:
                    sub_size = total - pos
                if sub_size < 8 or pos + sub_size > total:
                    break
                if sub_type == b"name" and sub_size >= 12:
                    name_str = (
                        inner[pos + 12 : pos + sub_size]
                        .decode("utf-8", errors="replace")
                        .replace("\x00", "")
                        .strip()
                    )
                elif sub_type == b"data" and sub_size >= 16:
                    type_ind = struct.unpack(">I", inner[pos + 8 : pos + 12])[0] & 0x00FFFFFF
                    val = _decode_mp4_data_value(type_ind, inner[pos + 16 : pos + sub_size])
                    if val is not None:
                        values.append(val)
                pos += sub_size
            if name_str and values:
                return name_str, values if len(values) > 1 else values[0]

        return None
    except Exception:
        return None


def _sample_to_bytes(sample: Gst.Sample | None) -> bytes:
    if sample is None:
        return b""
    buf = sample.get_buffer()
    if buf is None:
        return b""
    size = buf.get_size()
    if size <= 0:
        return b""
    return bytes(buf.extract_dup(0, size))


def extract_content_rating(tags: Gst.TagList | None) -> ContentRating:
    """Extract and normalize Explicit / Clean content rating from a GStreamer TagList.

    Priority order:
    1. Authoritative iTunes advisory tags (`rtng` atom in MP4/M4A/ALAC, `ITUNESADVISORY`
       in ID3v2 TXXX or Vorbis Comments).
    2. Secondary content rating tags (`CONTENTRATING`, `CONTENT RATING`, `CONTENT_RATING`,
       `EXPLICIT`, `CLEAN`).
    """
    if tags is None:
        return None

    primary_candidates: list[ContentRating] = []
    secondary_candidates: list[ContentRating] = []

    def _record(key: str, raw_val: object) -> None:
        nk = _normalize_key(key)
        if nk not in _ALL_KNOWN_KEYS:
            return
        rating = normalize_content_rating(raw_val, key=nk)
        if rating is None:
            return
        if nk in _ADVISORY_KEYS:
            primary_candidates.append(rating)
        else:
            secondary_candidates.append(rating)

    # 1. MP4 / M4A / ALAC QuickTime / iTunes atoms (`private-qt-tag`)
    try:
        qt_count = tags.get_tag_size("private-qt-tag")
        for idx in range(qt_count):
            ok, sample = tags.get_sample_index("private-qt-tag", idx)
            if not ok or sample is None:
                continue
            raw = _sample_to_bytes(sample)
            parsed = parse_mp4_qt_atom(raw)
            if parsed is not None:
                _record(parsed[0], parsed[1])
    except Exception:
        pass

    # 2. MP3 ID3v2 private frames (`private-id3v2-frame`) -> TXXX / TXX
    try:
        id3_count = tags.get_tag_size("private-id3v2-frame")
        for idx in range(id3_count):
            ok, sample = tags.get_sample_index("private-id3v2-frame", idx)
            if not ok or sample is None:
                continue
            raw = _sample_to_bytes(sample)
            parsed_txxx = parse_id3v2_txxx_frame(raw)
            if parsed_txxx is not None:
                _record(parsed_txxx[0], parsed_txxx[1])
    except Exception:
        pass

    # 3. FLAC / OGG Vorbis / Opus Vorbis Comments (and extended-comment fallback)
    try:
        ext_count = tags.get_tag_size(Gst.TAG_EXTENDED_COMMENT)
        for idx in range(ext_count):
            ok, comment = tags.get_string_index(Gst.TAG_EXTENDED_COMMENT, idx)
            if not ok or not comment or "=" not in comment:
                continue
            key_part, val_part = comment.split("=", 1)
            _record(key_part, val_part)
    except Exception:
        pass

    if primary_candidates:
        return primary_candidates[0]
    if secondary_candidates:
        return secondary_candidates[0]
    return None
