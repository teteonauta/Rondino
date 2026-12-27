"""Local music directory scanner using GStreamer Discoverer, artwork cache, and LRC parser."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
import os
import re
import threading
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("GLib", "2.0")
gi.require_version("Gst", "1.0")
gi.require_version("GstPbutils", "1.0")
from gi.repository import GLib, Gst, GstPbutils

from rondino.content_rating import extract_content_rating, normalize_content_rating
from rondino.models import Album, Track, natural_sort_key

logger = logging.getLogger(__name__)

INDEX_VERSION = 3
_THREAD_LOCAL = threading.local()

_LOSSLESS_CODECS: frozenset[str] = frozenset({"FLAC", "ALAC", "WAV", "AIFF", "WAVPACK", "APE"})
_LOSSLESS_EXTENSIONS: frozenset[str] = frozenset({".flac", ".wav", ".aiff", ".aif", ".wv", ".ape"})

AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".mp3",
        ".flac",
        ".ogg",
        ".oga",
        ".opus",
        ".m4a",
        ".m4b",
        ".mp4",
        ".aac",
        ".wav",
        ".aiff",
        ".aif",
        ".wma",
        ".wv",
        ".ape",
    }
)

COVER_FILENAMES: tuple[str, ...] = (
    "cover",
    "folder",
    "album",
    "front",
    "artwork",
    "albumart",
)
COVER_EXTENSIONS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp"})

_LRC_TIMESTAMP_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_LRC_OFFSET_RE = re.compile(r"^\s*\[offset:\s*([+-]?\d+)\s*\]\s*$", re.IGNORECASE)
_LRC_META_RE = re.compile(r"^\s*\[[a-zA-Z]{1,10}:[^\]]*\]\s*$")
_ENHANCED_WORD_TS_RE = re.compile(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>\s*")


@dataclass
class ScanResult:
    music_dirs: list[Path]
    albums: list[Album]
    tracks: list[Track]

    @property
    def music_dir(self) -> Path:
        return self.music_dirs[0] if self.music_dirs else get_music_directory()


def get_music_directory() -> Path:
    """Resolve the user's XDG Music directory on Linux/GNOME."""
    xdg_dir = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_MUSIC)
    if xdg_dir:
        return Path(xdg_dir)
    for fallback in ("Músicas", "Music"):
        candidate = Path.home() / fallback
        if candidate.is_dir():
            return candidate
    return Path.home() / "Music"


def get_rondino_library_dir() -> Path:
    """Return Rondino's own managed music library folder (`<Music>/Rondino/Músicas`)."""
    return get_music_directory() / "Rondino" / "Músicas"


def _get_cover_cache_dir() -> Path:
    cache_root = Path(GLib.get_user_cache_dir()) / "rondino" / "covers"
    cache_root.mkdir(parents=True, exist_ok=True)
    return cache_root


def parse_lrc_text(raw_text: str) -> tuple[list[tuple[float, str]], str]:
    """Parse LRC or plain lyrics text into (synced_lyrics, plain_lyrics).

    Supports:
    - Standard `[mm:ss.xx]`, `[mm:ss.xxx]`, `[mm:ss:xx]`, and `[mm:ss]` tags
    - Multiple timestamps on a single line (`[00:12.00][01:05.50]Chorus`)
    - `[offset:+/-ms]` timing adjustments
    - Enhanced LRC inline word timestamps (`<00:12.34>`)
    """
    cleaned = raw_text.strip()
    if not cleaned:
        return [], ""

    offset_sec = 0.0
    raw_synced: list[tuple[float, str]] = []
    plain_lines: list[str] = []

    for line in cleaned.splitlines():
        off_match = _LRC_OFFSET_RE.match(line)
        if off_match:
            try:
                offset_sec = int(off_match.group(1)) / 1000.0
            except ValueError:
                pass
            continue

        matches = list(_LRC_TIMESTAMP_RE.finditer(line))
        if matches:
            text = _LRC_TIMESTAMP_RE.sub("", line)
            text = _ENHANCED_WORD_TS_RE.sub("", text).strip()
            if not text:
                continue
            for m in matches:
                mins = int(m.group(1))
                secs = int(m.group(2))
                frac_str = m.group(3)
                frac = int(frac_str) / (10 ** len(frac_str)) if frac_str else 0.0
                raw_synced.append((mins * 60.0 + secs + frac, text))
        else:
            if _LRC_META_RE.match(line):
                continue
            plain_lines.append(line.rstrip())

    if raw_synced:
        synced = [(max(0.0, ts - offset_sec), text) for ts, text in raw_synced]
        synced.sort(key=lambda pair: pair[0])
        return synced, ""

    plain = "\n".join(plain_lines).strip()
    return [], plain


def _read_text_file(path: Path) -> str:
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
        except OSError:
            return ""
    return ""


def _find_sidecar_lyrics(audio_path: Path, dir_entries: dict[str, Path]) -> tuple[list[tuple[float, str]], str]:
    """Look for a matching `.lrc` (or `.txt`) sidecar file next to `audio_path`."""
    stem_cf = audio_path.stem.casefold()
    for ext in (".lrc", ".txt"):
        candidate = dir_entries.get(f"{stem_cf}{ext}")
        if candidate is not None and candidate.is_file():
            raw = _read_text_file(candidate)
            if raw.strip():
                return parse_lrc_text(raw)
    return [], ""


def _find_folder_cover(dir_entries: dict[str, Path]) -> str:
    """Look for a standard folder cover image (cover.jpg, folder.png, etc.)."""
    for base in COVER_FILENAMES:
        for ext in COVER_EXTENSIONS:
            candidate = dir_entries.get(f"{base}{ext}")
            if candidate is not None and candidate.is_file():
                return str(candidate)
    return ""


def _cache_embedded_cover(sample: Gst.Sample | None, cache_dir: Path) -> str:
    """Extract embedded cover bytes from a Gst.Sample and cache on disk by content hash."""
    if sample is None:
        return ""
    buf = sample.get_buffer()
    if buf is None:
        return ""
    size = buf.get_size()
    if size <= 0:
        return ""
    data = buf.extract_dup(0, size)
    if not data:
        return ""

    digest = hashlib.sha256(data).hexdigest()[:16]
    dest = cache_dir / f"{digest}.img"
    if not dest.is_file():
        tmp = cache_dir / f".{digest}.{threading.get_ident()}.tmp"
        try:
            tmp.write_bytes(data)
            os.replace(tmp, dest)
        except OSError as exc:
            logger.debug("Falha ao gravar capa embutida %s: %s", dest, exc)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return ""
    return str(dest)


def _collect_tags(info: GstPbutils.DiscovererInfo) -> Gst.TagList:
    """Merge container and audio stream tag lists without using deprecated APIs."""
    merged = Gst.TagList.new_empty()
    sinfo = info.get_stream_info()
    if sinfo is not None:
        stags = sinfo.get_tags()
        if stags is not None:
            merged.insert(stags, Gst.TagMergeMode.KEEP)
    for stream in info.get_audio_streams():
        atags = stream.get_tags()
        if atags is not None:
            merged.insert(atags, Gst.TagMergeMode.KEEP)
    return merged


def cache_cover_file(source_path: str) -> str:
    """Copy an image file into Rondino's content-addressed cover cache for cover history."""
    if not source_path:
        return ""
    src = Path(source_path)
    if not src.is_file():
        return ""
    cache_dir = _get_cover_cache_dir()
    try:
        if src.parent.resolve() == cache_dir.resolve():
            return str(src)
        data = src.read_bytes()
    except OSError:
        return source_path
    if not data:
        return source_path
    digest = hashlib.sha256(data).hexdigest()[:16]
    dest = cache_dir / f"{digest}.img"
    if not dest.is_file():
        tmp = cache_dir / f".{digest}.{threading.get_ident()}.tmp"
        try:
            tmp.write_bytes(data)
            os.replace(tmp, dest)
        except OSError as exc:
            logger.debug("Falha ao copiar capa para cache %s: %s", dest, exc)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return source_path
    return str(dest)


def _extract_is_compilation(tags: Gst.TagList, album_artist: str) -> bool:
    """Detect compilation flag from tags or standard 'Various Artists' album-artist."""
    if album_artist.strip().casefold() in (
        "various artists",
        "vários artistas",
        "varios artistas",
        "coletânea",
        "coletanea",
    ):
        return True
    count = tags.get_tag_size(Gst.TAG_EXTENDED_COMMENT)
    for idx in range(count):
        ok_ext, comment = tags.get_string_index(Gst.TAG_EXTENDED_COMMENT, idx)
        if not ok_ext or not comment or "=" not in comment:
            continue
        key, val = comment.split("=", 1)
        if key.strip().upper() in ("COMPILATION", "TCMP", "CPIL"):
            if val.strip().lower() in ("1", "true", "yes"):
                return True
    return False


def group_tracks_into_albums(tracks: list[Track]) -> list[Album]:
    """Group tracks into Album objects respecting compilations and multi-disc ordering."""
    grouped: dict[str, list[Track]] = defaultdict(list)

    for track in tracks:
        album_title = (track.album or "Álbum Desconhecido").strip()
        if track.is_compilation:
            key_str = f"comp||{album_title.casefold()}"
        else:
            group_artist = (track.album_artist or track.artist or "Artista Desconhecido").strip()
            key_str = f"{album_title.casefold()}||{group_artist.casefold()}"
        album_id = f"alb-{hashlib.sha256(key_str.encode('utf-8')).hexdigest()[:12]}"
        track.album_id = album_id
        if not track.cover_id or track.cover_id.startswith("alb-"):
            track.cover_id = album_id
        grouped[album_id].append(track)

    albums: list[Album] = []
    for album_id, album_tracks in grouped.items():
        album_tracks.sort(
            key=lambda t: (max(1, t.disc_number), t.track_number, natural_sort_key(t.title))
        )

        is_comp = any(t.is_compilation for t in album_tracks)
        unique_artists = {t.artist for t in album_tracks if t.artist}
        unique_album_artists = {t.album_artist for t in album_tracks if t.album_artist}

        if is_comp:
            if len(unique_album_artists) == 1:
                album_artist = next(iter(unique_album_artists))
            else:
                album_artist = "Vários Artistas"
        elif len(unique_artists) == 1:
            album_artist = next(iter(unique_artists))
        elif unique_album_artists:
            album_artist = next(iter(unique_album_artists))
        else:
            is_comp = True
            album_artist = "Vários Artistas"

        album_cover = next((t.cover_path for t in album_tracks if t.cover_path), "")
        album_cover_id = (
            "no-cover"
            if (not album_cover and all(t.cover_id == "no-cover" for t in album_tracks))
            else album_id
        )
        album_year = max((t.year for t in album_tracks if t.year > 0), default=0)
        album_genre = next((t.genre for t in album_tracks if t.genre), "")
        album_added = max((t.added_order for t in album_tracks), default=0)

        album = Album(
            album_id=album_id,
            title=album_tracks[0].album,
            artist=album_artist,
            year=album_year,
            genre=album_genre,
            cover_id=album_cover_id,
            cover_path=album_cover,
            added_order=album_added,
            is_compilation=is_comp,
            tracks=album_tracks,
        )
        albums.append(album)

    albums.sort(key=lambda a: natural_sort_key(a.title))
    return albums


def _extract_embedded_lyrics(tags: Gst.TagList) -> str:
    """Extract embedded lyrics from standard GStreamer tags or Vorbis/ID3 extended comments."""
    ok, lyrics = tags.get_string(Gst.TAG_LYRICS)
    if ok and lyrics and lyrics.strip():
        return lyrics

    count = tags.get_tag_size(Gst.TAG_EXTENDED_COMMENT)
    for idx in range(count):
        ok_ext, comment = tags.get_string_index(Gst.TAG_EXTENDED_COMMENT, idx)
        if not ok_ext or not comment or "=" not in comment:
            continue
        key, val = comment.split("=", 1)
        if key.strip().upper() in ("LYRICS", "UNSYNCEDLYRICS", "SYNCEDLYRICS") and val.strip():
            return val
    return ""


def _fallback_title_artist(audio_path: Path) -> tuple[str, str]:
    stem = audio_path.stem.strip()
    if " - " in stem:
        left, right = stem.split(" - ", 1)
        if left.strip() and right.strip():
            return right.strip(), left.strip()
    return stem or audio_path.name, "Artista Desconhecido"


def _get_library_index_path() -> Path:
    cache_root = Path(GLib.get_user_cache_dir()) / "rondino"
    cache_root.mkdir(parents=True, exist_ok=True)
    return cache_root / "library_index.json"


def _read_library_index() -> dict[str, dict]:
    idx_path = _get_library_index_path()
    if not idx_path.is_file():
        return {}
    try:
        raw = json.loads(idx_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and raw.get("version") == INDEX_VERSION:
            entries = raw.get("entries")
            if isinstance(entries, dict):
                return entries
    except Exception:
        pass
    return {}


def _write_library_index(entries: dict[str, dict]) -> None:
    idx_path = _get_library_index_path()
    tmp_path = idx_path.with_name(f".{idx_path.name}.{threading.get_ident()}.tmp")
    payload = {"version": INDEX_VERSION, "entries": entries}
    try:
        idx_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(
            json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp_path, idx_path)
    except OSError as exc:
        logger.warning("Falha ao salvar índice da biblioteca: %s", exc)
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _sidecar_signature(audio_path: Path, dir_entries: dict[str, Path]) -> str:
    """Return a compact mtime signature for matching non-empty .lrc/.txt sidecars."""
    stem_cf = audio_path.stem.casefold()
    for ext in (".lrc", ".txt"):
        candidate = dir_entries.get(f"{stem_cf}{ext}")
        if candidate is not None and candidate.is_file():
            try:
                st = candidate.stat()
                if st.st_size == 0:
                    continue
                return f"{ext}:{st.st_mtime_ns}:{st.st_size}"
            except OSError:
                continue
    return ""


def _entry_to_track(entry: dict) -> Track:
    synced_raw = entry.get("synced_lyrics") or []
    synced = [
        (float(p[0]), str(p[1]))
        for p in synced_raw
        if isinstance(p, (list, tuple)) and len(p) == 2
    ]
    return Track(
        track_id=str(entry.get("track_id") or ""),
        title=str(entry.get("title") or ""),
        artist=str(entry.get("artist") or "Artista Desconhecido"),
        album_artist=str(entry.get("album_artist") or ""),
        album=str(entry.get("album") or "Álbum Desconhecido"),
        album_id="",
        composer=str(entry.get("composer") or ""),
        duration=int(entry.get("duration") or 0),
        track_number=int(entry.get("track_number") or 1),
        disc_number=int(entry.get("disc_number") or 1),
        is_compilation=bool(entry.get("is_compilation") or False),
        year=int(entry.get("year") or 0),
        genre=str(entry.get("genre") or ""),
        uri=str(entry.get("uri") or ""),
        cover_id="",
        cover_path=str(entry.get("cover_path") or ""),
        added_order=int(entry.get("added_order") or 0),
        is_favorite=False,
        play_count=0,
        content_rating=normalize_content_rating(entry.get("content_rating")),
        audio_codec=str(entry.get("audio_codec") or ""),
        sample_rate=int(entry.get("sample_rate") or 0),
        bit_depth=int(entry.get("bit_depth") or 0),
        bitrate=int(entry.get("bitrate") or 0),
        is_lossless=bool(entry.get("is_lossless") or False),
        synced_lyrics=synced,
        plain_lyrics=str(entry.get("plain_lyrics") or ""),
    )


def _track_to_entry(
    track: Track,
    mtime_ns: int,
    file_size: int,
    sidecar_sig: str,
    folder_cover: str,
) -> dict:
    return {
        "mtime_ns": mtime_ns,
        "size": file_size,
        "sidecar_sig": sidecar_sig,
        "folder_cover": folder_cover,
        "track_id": track.track_id,
        "title": track.title,
        "artist": track.artist,
        "album_artist": track.album_artist,
        "album": track.album,
        "composer": track.composer,
        "duration": track.duration,
        "track_number": track.track_number,
        "disc_number": track.disc_number,
        "is_compilation": track.is_compilation,
        "year": track.year,
        "genre": track.genre,
        "uri": track.uri,
        "cover_path": track.cover_path,
        "added_order": track.added_order,
        "content_rating": track.content_rating,
        "audio_codec": track.audio_codec,
        "sample_rate": track.sample_rate,
        "bit_depth": track.bit_depth,
        "bitrate": track.bitrate,
        "is_lossless": track.is_lossless,
        "synced_lyrics": [[ts, txt] for ts, txt in track.synced_lyrics],
        "plain_lyrics": track.plain_lyrics,
    }


def _get_thread_discoverer() -> GstPbutils.Discoverer:
    disc = getattr(_THREAD_LOCAL, "discoverer", None)
    if disc is None:
        disc = GstPbutils.Discoverer.new(5 * Gst.SECOND)
        _THREAD_LOCAL.discoverer = disc
    return disc


def _path_under_any_root(path_str: str, root_prefixes: tuple[str, ...]) -> bool:
    for prefix in root_prefixes:
        if path_str == prefix or path_str.startswith(prefix + os.sep):
            return True
    return False


def load_cached_library(music_dirs: list[Path]) -> ScanResult | None:
    """Load the last scanned library instantly from disk cache without running GStreamer."""
    roots = [Path(d).expanduser() for d in music_dirs]
    existing_roots = [r for r in roots if r.is_dir()]
    if not existing_roots:
        return ScanResult(music_dirs=roots, albums=[], tracks=[])

    entries = _read_library_index()
    if not entries:
        return None

    root_prefixes = tuple(str(r.resolve()) for r in existing_roots)
    tracks: list[Track] = []
    for key, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        if _path_under_any_root(key, root_prefixes):
            tracks.append(_entry_to_track(entry))

    if not tracks:
        return None

    albums = group_tracks_into_albums(tracks)
    tracks.sort(key=lambda t: natural_sort_key(t.title))
    return ScanResult(music_dirs=roots, albums=albums, tracks=tracks)


def _extract_audio_quality(
    audio_path: Path,
    info: GstPbutils.DiscovererInfo,
    tags: Gst.TagList,
) -> tuple[str, int, int, int, bool]:
    """Return (codec_label, sample_rate_hz, bit_depth, bitrate_bps, is_lossless)."""
    streams = info.get_audio_streams()
    stream = streams[0] if streams else None

    sample_rate = int(stream.get_sample_rate()) if stream is not None else 0
    bit_depth = int(stream.get_depth()) if stream is not None else 0
    bitrate = int(stream.get_bitrate()) if stream is not None else 0
    if bitrate <= 0:
        ok_br, tag_br = tags.get_uint(Gst.TAG_BITRATE)
        if ok_br and tag_br > 0:
            bitrate = int(tag_br)

    caps_str = ""
    if stream is not None:
        caps = stream.get_caps()
        if caps is not None:
            caps_str = caps.to_string().lower()
    ok_c, tag_codec = tags.get_string(Gst.TAG_AUDIO_CODEC)
    codec_hint = (tag_codec or "").lower() if ok_c else ""
    ext = audio_path.suffix.lower()

    if "flac" in caps_str or "flac" in codec_hint or ext == ".flac":
        codec = "FLAC"
    elif "alac" in caps_str or "apple lossless" in codec_hint or "alac" in codec_hint:
        codec = "ALAC"
    elif "wavpack" in caps_str or ext == ".wv":
        codec = "WAVPACK"
    elif "ape" in caps_str or "monkey" in codec_hint or ext == ".ape":
        codec = "APE"
    elif "x-raw" in caps_str or "pcm" in codec_hint or ext in (".wav", ".aiff", ".aif"):
        codec = "AIFF" if ext in (".aiff", ".aif") else "WAV"
    elif "opus" in caps_str or "opus" in codec_hint or ext == ".opus":
        codec = "Opus"
    elif "vorbis" in caps_str or "vorbis" in codec_hint or ext in (".ogg", ".oga"):
        codec = "Vorbis"
    elif "mpeg" in caps_str and ("layer=(int)3" in caps_str or "mp3" in codec_hint or ext == ".mp3"):
        codec = "MP3"
    elif "aac" in caps_str or "aac" in codec_hint or ext in (".m4a", ".m4b", ".aac", ".mp4"):
        codec = "AAC"
    elif "wma" in caps_str or ext == ".wma":
        codec = "WMA"
    else:
        codec = ext.lstrip(".").upper()

    is_lossless = codec.upper() in _LOSSLESS_CODECS or (
        ext in _LOSSLESS_EXTENSIONS and codec.upper() not in ("MP3", "AAC", "OPUS", "VORBIS")
    )
    if is_lossless and bit_depth <= 0:
        bit_depth = 16
    return codec, sample_rate, bit_depth, bitrate, is_lossless


def _discover_single_file(
    audio_path: Path,
    owning_root: Path,
    dir_entries: dict[str, Path],
    folder_cover: str,
    cache_dir: Path,
    mtime_ns: int,
    file_size: int,
    sidecar_sig: str,
) -> tuple[Track, dict] | None:
    discoverer = _get_thread_discoverer()
    try:
        uri = audio_path.as_uri()
        info = discoverer.discover_uri(uri)
    except Exception:
        return None

    if not info.get_audio_streams():
        return None
    # Skip real video files (e.g. .mp4 movies) while allowing audio containers with embedded cover images
    if any(not vs.is_image() for vs in info.get_video_streams()):
        return None

    tags = _collect_tags(info)
    fallback_title, fallback_artist = _fallback_title_artist(audio_path)

    ok_t, tag_title = tags.get_string(Gst.TAG_TITLE)
    title = tag_title.strip() if (ok_t and tag_title and tag_title.strip()) else fallback_title

    ok_a, tag_artist = tags.get_string(Gst.TAG_ARTIST)
    artist = (
        tag_artist.strip() if (ok_a and tag_artist and tag_artist.strip()) else fallback_artist
    )

    ok_aa, tag_album_artist = tags.get_string(Gst.TAG_ALBUM_ARTIST)
    album_artist = (
        tag_album_artist.strip()
        if (ok_aa and tag_album_artist and tag_album_artist.strip())
        else ""
    )

    ok_c, tag_composer = tags.get_string(Gst.TAG_COMPOSER)
    composer = tag_composer.strip() if (ok_c and tag_composer) else ""

    ok_al, tag_album = tags.get_string(Gst.TAG_ALBUM)
    if ok_al and tag_album and tag_album.strip():
        album_title = tag_album.strip()
    elif audio_path.parent != owning_root:
        album_title = audio_path.parent.name
    else:
        album_title = "Álbum Desconhecido"

    ok_g, tag_genre = tags.get_string(Gst.TAG_GENRE)
    genre = tag_genre.strip() if (ok_g and tag_genre) else ""

    ok_tn, tag_track_num = tags.get_uint(Gst.TAG_TRACK_NUMBER)
    track_number = int(tag_track_num) if (ok_tn and tag_track_num > 0) else 1

    ok_dn, tag_disc_num = tags.get_uint(Gst.TAG_ALBUM_VOLUME_NUMBER)
    disc_number = int(tag_disc_num) if (ok_dn and tag_disc_num > 0) else 1

    is_compilation = _extract_is_compilation(tags, album_artist)
    content_rating = extract_content_rating(tags)
    audio_codec, sample_rate, bit_depth, bitrate, is_lossless = _extract_audio_quality(
        audio_path, info, tags
    )

    year = 0
    ok_dt, dt = tags.get_date_time(Gst.TAG_DATE_TIME)
    if ok_dt and dt is not None and dt.has_year():
        year = int(dt.get_year())

    dur_ns = info.get_duration()
    duration = max(1, int(round(dur_ns / Gst.SECOND))) if dur_ns > 0 else 0
    added_order = int(mtime_ns // 1_000_000_000)

    # Cover art priority: embedded TAG_IMAGE -> TAG_PREVIEW_IMAGE -> folder image
    cover_path = ""
    ok_img, sample = tags.get_sample(Gst.TAG_IMAGE)
    if ok_img and sample is not None:
        cover_path = _cache_embedded_cover(sample, cache_dir)
    if not cover_path:
        ok_prev, prev_sample = tags.get_sample(Gst.TAG_PREVIEW_IMAGE)
        if ok_prev and prev_sample is not None:
            cover_path = _cache_embedded_cover(prev_sample, cache_dir)
    if not cover_path:
        cover_path = folder_cover

    # Lyrics priority: sidecar .lrc/.txt -> embedded lyrics tag
    synced_lyrics, plain_lyrics = _find_sidecar_lyrics(audio_path, dir_entries)
    if not synced_lyrics and not plain_lyrics:
        embedded = _extract_embedded_lyrics(tags)
        if embedded:
            synced_lyrics, plain_lyrics = parse_lrc_text(embedded)

    track_id = f"trk-{hashlib.sha256(str(audio_path).encode('utf-8')).hexdigest()[:12]}"

    track = Track(
        track_id=track_id,
        title=title,
        artist=artist,
        album_artist=album_artist,
        album=album_title,
        album_id="",
        composer=composer,
        duration=duration,
        track_number=track_number,
        disc_number=disc_number,
        is_compilation=is_compilation,
        year=year,
        genre=genre,
        uri=uri,
        cover_id="",
        cover_path=cover_path,
        added_order=added_order,
        is_favorite=False,
        play_count=0,
        content_rating=content_rating,
        audio_codec=audio_codec,
        sample_rate=sample_rate,
        bit_depth=bit_depth,
        bitrate=bitrate,
        is_lossless=is_lossless,
        synced_lyrics=synced_lyrics,
        plain_lyrics=plain_lyrics,
    )
    entry = _track_to_entry(track, mtime_ns, file_size, sidecar_sig, folder_cover)
    return track, entry


def discover_audio_file(audio_path: Path) -> Track | None:
    """Discover a single external audio file (used for Open-With, drag-and-drop, and M3U)."""
    try:
        resolved = audio_path.resolve()
        if not resolved.is_file():
            return None
        if resolved.suffix.lower() not in AUDIO_EXTENSIONS:
            return None
        st = resolved.stat()
    except OSError:
        return None

    parent = resolved.parent
    dir_entries: dict[str, Path] = {}
    try:
        for entry in parent.iterdir():
            if entry.is_file():
                dir_entries[entry.name.lower()] = entry
    except OSError:
        pass
    folder_cover = _find_folder_cover(dir_entries)
    cache_dir = _get_cover_cache_dir()
    sidecar_sig = _sidecar_signature(resolved, dir_entries)
    res = _discover_single_file(
        resolved,
        parent,
        dir_entries,
        folder_cover,
        cache_dir,
        st.st_mtime_ns,
        st.st_size,
        sidecar_sig,
    )
    return res[0] if res is not None else None


def scan_music_directory(music_dir: Path | None = None) -> ScanResult:
    """Scan a single Music directory and build Track & Album models."""
    root = music_dir if music_dir is not None else get_music_directory()
    return scan_music_directories([root])


def scan_music_directories_incremental(
    music_dirs: list[Path],
) -> tuple[ScanResult, bool]:
    """Incrementally scan music directories using the disk index; returns (result, changed)."""
    if not Gst.is_initialized():
        Gst.init(None)
    roots = [Path(d).expanduser() for d in music_dirs]
    existing_roots = [r for r in roots if r.is_dir()]
    if not existing_roots:
        return ScanResult(music_dirs=roots, albums=[], tracks=[]), False

    cache_dir = _get_cover_cache_dir()
    old_index = _read_library_index()
    root_prefixes = tuple(str(r.resolve()) for r in existing_roots)

    # Collect audio files across all roots, deduplicating by canonical resolved path
    # while indexing under the logical path inside owning_root.resolve() so symlinks work cleanly
    audio_files: list[tuple[Path, Path, str, int, int]] = []
    seen_resolved: set[str] = set()
    seen_index_keys: set[str] = set()
    dir_entry_maps: dict[Path, dict[str, Path]] = {}

    for root in existing_roots:
        root_resolved = root.resolve()
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            current_dir = Path(dirpath)
            entries: dict[str, Path] = {}
            for fname in sorted(filenames):
                if fname.startswith("."):
                    continue
                fpath = current_dir / fname
                entries[fname.casefold()] = fpath
                if fpath.suffix.lower() in AUDIO_EXTENSIONS:
                    try:
                        resolved_str = str(fpath.resolve())
                        st = fpath.stat()
                        rel = fpath.relative_to(root)
                        index_key = str(root_resolved / rel)
                    except OSError:
                        continue
                    if resolved_str not in seen_resolved:
                        seen_resolved.add(resolved_str)
                        seen_index_keys.add(index_key)
                        audio_files.append((fpath, root, index_key, st.st_mtime_ns, st.st_size))
            dir_entry_maps[current_dir] = entries

    all_tracks: list[Track] = []
    folder_cover_cache: dict[Path, str] = {}
    new_index: dict[str, dict] = {
        k: v
        for k, v in old_index.items()
        if isinstance(v, dict) and not _path_under_any_root(k, root_prefixes)
    }

    old_keys_in_roots = {
        k for k in old_index if _path_under_any_root(k, root_prefixes)
    }
    to_discover: list[tuple[Path, Path, str, dict[str, Path], str, int, int, str]] = []
    index_changed = False

    for audio_path, owning_root, index_key, mtime_ns, file_size in audio_files:
        parent_dir = audio_path.parent
        dir_entries = dir_entry_maps.get(parent_dir, {})
        if parent_dir not in folder_cover_cache:
            folder_cover_cache[parent_dir] = _find_folder_cover(dir_entries)
        folder_cover = folder_cover_cache[parent_dir]
        sidecar_sig = _sidecar_signature(audio_path, dir_entries)

        cached = old_index.get(index_key)
        if (
            isinstance(cached, dict)
            and cached.get("mtime_ns") == mtime_ns
            and cached.get("size") == file_size
            and cached.get("sidecar_sig", "") == sidecar_sig
            and cached.get("folder_cover", "") == folder_cover
        ):
            cover_p = str(cached.get("cover_path") or "")
            if not cover_p or os.path.isfile(cover_p):
                all_tracks.append(_entry_to_track(cached))
                new_index[index_key] = cached
                continue

        index_changed = True
        to_discover.append(
            (
                audio_path,
                owning_root,
                index_key,
                dir_entries,
                folder_cover,
                mtime_ns,
                file_size,
                sidecar_sig,
            )
        )

    if len(seen_index_keys) != len(old_keys_in_roots) or seen_index_keys != old_keys_in_roots:
        index_changed = True

    if to_discover:
        max_workers = min(4, max(1, os.cpu_count() or 2), len(to_discover))
        if max_workers <= 1 or len(to_discover) <= 2:
            for item in to_discover:
                ap, root, res_str, d_entries, fcov, mtime_ns, fsize, ssig = item
                res = _discover_single_file(
                    ap, root, d_entries, fcov, cache_dir, mtime_ns, fsize, ssig
                )
                if res is not None:
                    trk, entry = res
                    all_tracks.append(trk)
                    new_index[res_str] = entry
        else:
            def _run_item(item):
                ap, root, res_str, d_entries, fcov, mtime_ns, fsize, ssig = item
                return res_str, _discover_single_file(
                    ap, root, d_entries, fcov, cache_dir, mtime_ns, fsize, ssig
                )

            with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="rondino-scan") as pool:
                for res_str, res in pool.map(_run_item, to_discover):
                    if res is not None:
                        trk, entry = res
                        all_tracks.append(trk)
                        new_index[res_str] = entry

    if index_changed or not _get_library_index_path().is_file():
        _write_library_index(new_index)

    albums = group_tracks_into_albums(all_tracks)
    all_tracks.sort(key=lambda t: natural_sort_key(t.title))
    return ScanResult(music_dirs=roots, albums=albums, tracks=all_tracks), index_changed


def scan_music_directories(music_dirs: list[Path]) -> ScanResult:
    """Scan one or more Music directories (deduplicating overlapping paths)."""
    result, _changed = scan_music_directories_incremental(music_dirs)
    return result
