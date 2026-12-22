"""GObject data models for Rondino's music library."""

from __future__ import annotations

from functools import lru_cache
import unicodedata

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
        synced_lyrics: list[tuple[float, str]] | None = None,
        plain_lyrics: str = "",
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
        )
        self.synced_lyrics: list[tuple[float, str]] = list(synced_lyrics) if synced_lyrics else []
        self.plain_lyrics: str = plain_lyrics

    @property
    def has_lyrics(self) -> bool:
        return bool(self.synced_lyrics or self.plain_lyrics.strip())

    @property
    def duration_str(self) -> str:
        return format_duration(self.duration)

    @property
    def subtitle(self) -> str:
        return f"{self.artist} — {self.album}"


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
