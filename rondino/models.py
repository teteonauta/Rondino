"""GObject data models for Rondino's music library."""

from __future__ import annotations

from collections import OrderedDict
from functools import lru_cache
import json
import unicodedata
import zlib

import gi

gi.require_version("GObject", "2.0")
from gi.repository import GObject


@lru_cache(maxsize=32768)
def natural_sort_key(text: str) -> tuple[int, str, str]:
    """Natural alphabetical sort key: Symbols (0) -> Numbers (1) -> Letters A-Z (2).

    Accented letters (e.g. 'Água', 'Órbita') are normalized to their base letter
    and sorted together with plain A-Z letters.
    """
    stripped = text.strip()
    if not stripped:
        return (0, "", "")

    first = stripped[0]
    if first.isdigit():
        group = 1
    elif first.isalpha():
        group = 2
    else:
        group = 0

    base = "".join(
        ch
        for ch in unicodedata.normalize("NFD", stripped.casefold())
        if not unicodedata.combining(ch)
    )
    return (group, base, stripped.casefold())


def format_duration(seconds: float) -> str:
    """Format seconds as M:SS or H:MM:SS."""
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_remaining(position: float, duration: float) -> str:
    """Format remaining time as -M:SS."""
    remaining = max(0, int(round(duration - position)))
    return f"-{format_duration(remaining)}"


# Small LRU of recently decoded track lyrics so active playback & dialogs are O(1)
# while idle tracks store only a tiny zlib-compressed blob (~600 bytes vs ~120 KB of Python tuples).
_LYRICS_LRU: OrderedDict[
    int,
    tuple[
        list[tuple[float, str]],
        list[list[tuple[float, float, str]]],
        str,
    ],
] = OrderedDict()
_LYRICS_LRU_MAX = 8


def _encode_lyrics_blob(
    synced: list[tuple[float, str]],
    word_synced: list[list[tuple[float, float, str]]],
    plain: str,
) -> bytes:
    if not synced and not word_synced and not plain:
        return b""
    payload = json.dumps(
        [synced, word_synced, plain],
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return zlib.compress(payload, level=1)


def _decode_lyrics_blob(
    blob: bytes,
) -> tuple[
    list[tuple[float, str]],
    list[list[tuple[float, float, str]]],
    str,
]:
    if not blob:
        return [], [], ""
    raw_synced, raw_words, raw_plain = json.loads(zlib.decompress(blob).decode("utf-8"))
    synced = [(float(p[0]), str(p[1])) for p in raw_synced] if raw_synced else []
    words = (
        [
            [(float(s[0]), float(s[1]), str(s[2])) for s in line]
            for line in raw_words
        ]
        if raw_words
        else []
    )
    return synced, words, str(raw_plain or "")


class Track(GObject.Object):
    """Represents a single audio track in the library."""

    track_id = GObject.Property(type=str, default="")
    title = GObject.Property(type=str, default="")
    artist = GObject.Property(type=str, default="")
    album_artist = GObject.Property(type=str, default="")
    album = GObject.Property(type=str, default="")
    album_id = GObject.Property(type=str, default="")
    composer = GObject.Property(type=str, default="")
    track_number = GObject.Property(type=int, default=1)
    disc_number = GObject.Property(type=int, default=1)
    is_compilation = GObject.Property(type=bool, default=False)
    duration = GObject.Property(type=int, default=0)  # seconds
    year = GObject.Property(type=int, default=0)
    genre = GObject.Property(type=str, default="")
    uri = GObject.Property(type=str, default="")
    cover_id = GObject.Property(type=str, default="")
    cover_path = GObject.Property(type=str, default="")
    added_order = GObject.Property(type=int, default=0)
    is_favorite = GObject.Property(type=bool, default=False)
    play_count = GObject.Property(type=int, default=0)
    skip_count = GObject.Property(type=int, default=0)
    rating = GObject.Property(type=int, default=0)  # 0..5 stars
    last_played_at = GObject.Property(type=int, default=0)
    start_time = GObject.Property(type=float, default=0.0)  # seconds (0 = beginning)
    end_time = GObject.Property(type=float, default=0.0)  # seconds (0 = full duration)
    remember_position = GObject.Property(type=bool, default=False)
    saved_position = GObject.Property(type=float, default=0.0)
    skip_when_shuffling = GObject.Property(type=bool, default=False)
    content_rating = GObject.Property(type=object, default=None)  # "explicit" | "clean" | None
    audio_codec = GObject.Property(type=str, default="")
    sample_rate = GObject.Property(type=int, default=0)  # Hz
    bit_depth = GObject.Property(type=int, default=0)  # bits
    bitrate = GObject.Property(type=int, default=0)  # bps
    is_lossless = GObject.Property(type=bool, default=False)

    def __init__(
        self,
        track_id: str,
        title: str,
        artist: str,
        album: str,
        album_id: str,
        duration: int,
        track_number: int = 1,
        disc_number: int = 1,
        album_artist: str = "",
        composer: str = "",
        is_compilation: bool = False,
        year: int = 0,
        genre: str = "",
        uri: str = "",
        cover_id: str = "",
        cover_path: str = "",
        added_order: int = 0,
        is_favorite: bool = False,
        play_count: int = 0,
        skip_count: int = 0,
        rating: int = 0,
        last_played_at: int = 0,
        start_time: float = 0.0,
        end_time: float = 0.0,
        remember_position: bool = False,
        saved_position: float = 0.0,
        skip_when_shuffling: bool = False,
        content_rating: str | None = None,
        audio_codec: str = "",
        sample_rate: int = 0,
        bit_depth: int = 0,
        bitrate: int = 0,
        is_lossless: bool = False,
        synced_lyrics: list[tuple[float, str]] | None = None,
        plain_lyrics: str = "",
        word_synced_lyrics: list[list[tuple[float, float, str]]] | None = None,
    ) -> None:
        normalized_rating = content_rating if content_rating in ("explicit", "clean") else None
        super().__init__(
            track_id=track_id,
            title=title,
            artist=artist,
            album_artist=album_artist,
            album=album,
            album_id=album_id,
            composer=composer,
            track_number=track_number,
            disc_number=max(1, disc_number),
            is_compilation=is_compilation,
            duration=duration,
            year=year,
            genre=genre,
            uri=uri,
            cover_id=cover_id or album_id,
            cover_path=cover_path,
            added_order=added_order,
            is_favorite=is_favorite,
            play_count=max(0, play_count),
            skip_count=max(0, skip_count),
            rating=max(0, min(5, int(rating))),
            last_played_at=max(0, last_played_at),
            start_time=max(0.0, float(start_time)),
            end_time=max(0.0, float(end_time)),
            remember_position=bool(remember_position),
            saved_position=max(0.0, float(saved_position)),
            skip_when_shuffling=bool(skip_when_shuffling),
            content_rating=normalized_rating,
            audio_codec=str(audio_codec or ""),
            sample_rate=max(0, int(sample_rate)),
            bit_depth=max(0, int(bit_depth)),
            bitrate=max(0, int(bitrate)),
            is_lossless=bool(is_lossless),
        )
        synced_list = list(synced_lyrics) if synced_lyrics else []
        word_list = [list(line) for line in word_synced_lyrics] if word_synced_lyrics else []
        plain_str = plain_lyrics or ""
        self._lyrics_blob: bytes = b""
        self._has_lyrics_flag: bool = False
        self._has_word_synced_flag: bool = False
        self._set_lyrics_data(synced_list, word_list, plain_str)

    def _set_lyrics_data(
        self,
        synced: list[tuple[float, str]],
        word_synced: list[list[tuple[float, float, str]]],
        plain: str,
    ) -> None:
        self._has_lyrics_flag = bool(synced or plain.strip())
        self._has_word_synced_flag = any(bool(line) for line in word_synced)
        self._lyrics_blob = _encode_lyrics_blob(synced, word_synced, plain)
        _LYRICS_LRU.pop(id(self), None)

    def _get_lyrics_data(
        self,
    ) -> tuple[
        list[tuple[float, str]],
        list[list[tuple[float, float, str]]],
        str,
    ]:
        if not self._lyrics_blob:
            return [], [], ""
        key = id(self)
        hit = _LYRICS_LRU.get(key)
        if hit is not None:
            _LYRICS_LRU.move_to_end(key)
            return hit
        decoded = _decode_lyrics_blob(self._lyrics_blob)
        _LYRICS_LRU[key] = decoded
        if len(_LYRICS_LRU) > _LYRICS_LRU_MAX:
            _LYRICS_LRU.popitem(last=False)
        return decoded

    @property
    def synced_lyrics(self) -> list[tuple[float, str]]:
        return self._get_lyrics_data()[0]

    @synced_lyrics.setter
    def synced_lyrics(self, value: list[tuple[float, str]] | None) -> None:
        _, words, plain = self._get_lyrics_data()
        self._set_lyrics_data(list(value) if value else [], words, plain)

    @property
    def word_synced_lyrics(self) -> list[list[tuple[float, float, str]]]:
        return self._get_lyrics_data()[1]

    @word_synced_lyrics.setter
    def word_synced_lyrics(self, value: list[list[tuple[float, float, str]]] | None) -> None:
        synced, _, plain = self._get_lyrics_data()
        word_list = [list(line) for line in value] if value else []
        self._set_lyrics_data(synced, word_list, plain)

    @property
    def plain_lyrics(self) -> str:
        return self._get_lyrics_data()[2]

    @plain_lyrics.setter
    def plain_lyrics(self, value: str) -> None:
        synced, words, _ = self._get_lyrics_data()
        self._set_lyrics_data(synced, words, str(value or ""))

    @property
    def has_lyrics(self) -> bool:
        return self._has_lyrics_flag

    @property
    def has_word_synced_lyrics(self) -> bool:
        return self._has_word_synced_flag

    @property
    def duration_str(self) -> str:
        return format_duration(self.duration)

    @property
    def subtitle(self) -> str:
        return f"{self.artist} — {self.album}"

    @property
    def quality_tier(self) -> str:
        """Return 'hi-res', 'lossless', or '' according to Apple Music audio quality tiers."""
        if not self.is_lossless:
            return ""
        if self.bit_depth >= 24 or self.sample_rate > 48000:
            return "hi-res"
        return "lossless"

    @property
    def quality_detail_str(self) -> str:
        """Return human-readable technical quality string (e.g. 'FLAC • 24-bit / 96 kHz')."""
        parts: list[str] = []
        if self.audio_codec:
            parts.append(self.audio_codec)
        if self.is_lossless:
            spec: list[str] = []
            if self.bit_depth > 0:
                spec.append(f"{self.bit_depth}-bit")
            if self.sample_rate > 0:
                khz = self.sample_rate / 1000.0
                khz_str = f"{int(khz)}" if abs(khz - round(khz)) < 0.05 else f"{khz:.1f}"
                spec.append(f"{khz_str} kHz")
            if spec:
                parts.append(" / ".join(spec))
        else:
            if self.bitrate >= 1000:
                parts.append(f"{int(round(self.bitrate / 1000.0))} kbps")
            if self.sample_rate > 0:
                khz = self.sample_rate / 1000.0
                khz_str = f"{int(khz)}" if abs(khz - round(khz)) < 0.05 else f"{khz:.1f}"
                parts.append(f"{khz_str} kHz")
        return " • ".join(parts)


class Album(GObject.Object):
    """Represents an album containing one or more tracks."""

    album_id = GObject.Property(type=str, default="")
    title = GObject.Property(type=str, default="")
    artist = GObject.Property(type=str, default="")
    year = GObject.Property(type=int, default=0)
    genre = GObject.Property(type=str, default="")
    cover_id = GObject.Property(type=str, default="")
    cover_path = GObject.Property(type=str, default="")
    added_order = GObject.Property(type=int, default=0)
    is_compilation = GObject.Property(type=bool, default=False)

    def __init__(
        self,
        album_id: str,
        title: str,
        artist: str,
        year: int,
        genre: str = "",
        cover_id: str = "",
        cover_path: str = "",
        added_order: int = 0,
        is_compilation: bool = False,
        tracks: list[Track] | None = None,
    ) -> None:
        super().__init__(
            album_id=album_id,
            title=title,
            artist=artist,
            year=year,
            genre=genre,
            cover_id=cover_id or album_id,
            cover_path=cover_path,
            added_order=added_order,
            is_compilation=is_compilation,
        )
        self.tracks: list[Track] = list(tracks) if tracks else []

    @property
    def total_duration(self) -> int:
        return sum(t.duration for t in self.tracks)

    @property
    def content_rating(self) -> str | None:
        """Return 'explicit' if any track is explicit, 'clean' if any is clean, else None."""
        has_clean = False
        for t in self.tracks:
            if t.content_rating == "explicit":
                return "explicit"
            if t.content_rating == "clean":
                has_clean = True
        return "clean" if has_clean else None

    @property
    def quality_tier(self) -> str:
        """Return highest lossless tier present in this album ('hi-res', 'lossless', or '')."""
        has_lossless = False
        for t in self.tracks:
            tier = t.quality_tier
            if tier == "hi-res":
                return "hi-res"
            if tier == "lossless":
                has_lossless = True
        return "lossless" if has_lossless else ""

    @property
    def quality_detail_str(self) -> str:
        best = next((t for t in self.tracks if t.quality_tier == "hi-res"), None)
        if best is None:
            best = next((t for t in self.tracks if t.quality_tier == "lossless"), None)
        return best.quality_detail_str if best is not None else ""

    @property
    def disc_numbers(self) -> list[int]:
        return sorted({max(1, t.disc_number) for t in self.tracks})

    @property
    def has_multiple_discs(self) -> bool:
        return len(self.disc_numbers) > 1

    def tracks_by_disc(self) -> list[tuple[int, list[Track]]]:
        """Return [(disc_num, [tracks...]), ...] ordered by disc and track number."""
        grouped: dict[int, list[Track]] = {}
        for t in self.tracks:
            d = max(1, t.disc_number)
            grouped.setdefault(d, []).append(t)
        return [
            (d, sorted(trks, key=lambda t: (t.track_number, natural_sort_key(t.title))))
            for d, trks in sorted(grouped.items())
        ]


class PlaylistFolder(GObject.Object):
    """Represents a user-created folder for grouping playlists in the sidebar."""

    folder_id = GObject.Property(type=str, default="")
    name = GObject.Property(type=str, default="")
    expanded = GObject.Property(type=bool, default=True)

    def __init__(
        self,
        folder_id: str,
        name: str,
        expanded: bool = True,
    ) -> None:
        super().__init__(
            folder_id=folder_id,
            name=name,
            expanded=bool(expanded),
        )


class Playlist(GObject.Object):
    """Represents a user playlist, Smart Playlist, or the dynamic Favorites playlist."""

    playlist_id = GObject.Property(type=str, default="")
    name = GObject.Property(type=str, default="")
    description = GObject.Property(type=str, default="")
    cover_id = GObject.Property(type=str, default="")
    cover_path = GObject.Property(type=str, default="")
    folder_id = GObject.Property(type=str, default="")
    is_favorites = GObject.Property(type=bool, default=False)
    is_smart = GObject.Property(type=bool, default=False)

    def __init__(
        self,
        playlist_id: str,
        name: str,
        description: str = "",
        cover_id: str = "",
        cover_path: str = "",
        folder_id: str = "",
        is_favorites: bool = False,
        is_smart: bool = False,
        smart_spec: object | None = None,
        tracks: list[Track] | None = None,
    ) -> None:
        super().__init__(
            playlist_id=playlist_id,
            name=name,
            description=description,
            cover_id=cover_id or playlist_id,
            cover_path=cover_path,
            folder_id="" if is_favorites else folder_id,
            is_favorites=is_favorites,
            is_smart=is_smart,
        )
        self.smart_spec = smart_spec
        self.tracks: list[Track] = list(tracks) if tracks else []

    @property
    def total_duration(self) -> int:
        return sum(t.duration for t in self.tracks)

    @property
    def content_rating(self) -> str | None:
        """Return 'explicit' if any track is explicit, 'clean' if any is clean, else None."""
        has_clean = False
        for t in self.tracks:
            if t.content_rating == "explicit":
                return "explicit"
            if t.content_rating == "clean":
                has_clean = True
        return "clean" if has_clean else None

    @property
    def quality_tier(self) -> str:
        """Return highest lossless tier present in this album ('hi-res', 'lossless', or '')."""
        has_lossless = False
        for t in self.tracks:
            tier = t.quality_tier
            if tier == "hi-res":
                return "hi-res"
            if tier == "lossless":
                has_lossless = True
        return "lossless" if has_lossless else ""

    @property
    def quality_detail_str(self) -> str:
        best = next((t for t in self.tracks if t.quality_tier == "hi-res"), None)
        if best is None:
            best = next((t for t in self.tracks if t.quality_tier == "lossless"), None)
        return best.quality_detail_str if best is not None else ""
