"""Safe, lossless audio metadata tag writer (mutagen if available, else ffmpeg -c:a copy)."""

from __future__ import annotations

import io
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading

import gi
from PIL import Image

gi.require_version("Gio", "2.0")
from gi.repository import Gio

from rondino.i18n import _
from rondino.models import Track
from rondino.scanner import format_lrc_rich

logger = logging.getLogger(__name__)

# Serialize concurrent file tag writes so batch edits never race on the same file or spike CPU
_TAG_WRITE_SEMAPHORE = threading.Semaphore(2)
_PATH_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[Path, threading.Lock] = {}


def _get_path_lock(path: Path) -> threading.Lock:
    try:
        key = path.resolve()
    except OSError:
        key = path
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PATH_LOCKS[key] = lock
        return lock

# Formats where ffmpeg supports attached_pic cover streams reliably
_FFMPEG_COVER_EXTS: frozenset[str] = frozenset({".mp3", ".flac", ".m4a", ".m4b", ".mp4"})
# Formats where ffmpeg can safely remux/copy tags losslessly
_FFMPEG_TAG_EXTS: frozenset[str] = frozenset(
    {".mp3", ".flac", ".m4a", ".m4b", ".mp4", ".ogg", ".oga", ".opus", ".wav", ".aiff", ".aif"}
)


def uri_to_local_path(uri: str) -> Path | None:
    """Resolve a file:// URI to a local filesystem Path."""
    if not uri:
        return None
    try:
        gfile = Gio.File.new_for_uri(uri)
        p = gfile.get_path()
        return Path(p) if p else None
    except Exception:
        return None


def _format_lrc_content(
    synced_lyrics: list[tuple[float, str]],
    word_synced_lyrics: list[list[tuple[float, float, str]]] | None = None,
) -> str:
    content = format_lrc_rich(synced_lyrics, word_synced_lyrics)
    return (content + "\n") if content else ""


def _write_sidecar_lrc(
    audio_path: Path,
    synced_lyrics: list[tuple[float, str]],
    word_synced_lyrics: list[list[tuple[float, float, str]]] | None = None,
) -> None:
    """Write a matching .lrc sidecar atomically when synced/word-synced lyrics are edited."""
    lrc_path = audio_path.with_suffix(".lrc")
    if not synced_lyrics:
        return
    tmp = lrc_path.with_name(f".{lrc_path.name}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(_format_lrc_content(synced_lyrics, word_synced_lyrics), encoding="utf-8")
        os.replace(tmp, lrc_path)
    except OSError as exc:
        logger.warning("Falha ao salvar letra .lrc %s: %s", lrc_path, exc)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _prepare_jpeg_bytes(cover_path: str) -> bytes | None:
    """Convert any supported cover image into clean baseline JPEG bytes for embedding."""
    if not cover_path or not Path(cover_path).is_file():
        return None
    try:
        with Image.open(cover_path) as img:
            rgb = img.convert("RGB")
            if max(rgb.size) > 1200:
                rgb.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=92, subsampling=0)
            return buf.getvalue()
    except Exception as exc:
        logger.debug("Falha ao converter capa %s para JPEG: %s", cover_path, exc)
        return None


def _write_with_mutagen(audio_path: Path, track: Track) -> tuple[bool, str]:
    """Write tags natively using mutagen if installed."""
    import mutagen  # type: ignore[import-not-found]
    from mutagen.flac import FLAC, Picture  # type: ignore[import-not-found]
    from mutagen.id3 import (  # type: ignore[import-not-found]
        APIC,
        ID3,
        ID3NoHeaderError,
        POPM,
        TALB,
        TCMP,
        TCOM,
        TCON,
        TDRC,
        TIT2,
        TPE1,
        TPE2,
        TPOS,
        TRCK,
        TXXX,
        USLT,
    )
    from mutagen.mp4 import MP4, MP4Cover  # type: ignore[import-not-found]

    ext = audio_path.suffix.lower()
    jpeg_bytes = _prepare_jpeg_bytes(track.cover_path) if track.cover_path else None
    lyrics_text = (
        _format_lrc_content(track.synced_lyrics, track.word_synced_lyrics)
        if track.synced_lyrics
        else track.plain_lyrics.strip()
    )

    if ext == ".mp3":
        try:
            tags = ID3(str(audio_path))
        except ID3NoHeaderError:
            tags = ID3()
        tags.setall("TIT2", [TIT2(encoding=3, text=track.title)])
        tags.setall("TPE1", [TPE1(encoding=3, text=track.artist)])
        tags.setall("TALB", [TALB(encoding=3, text=track.album)])
        if track.album_artist:
            tags.setall("TPE2", [TPE2(encoding=3, text=track.album_artist)])
        else:
            tags.delall("TPE2")
        if track.composer:
            tags.setall("TCOM", [TCOM(encoding=3, text=track.composer)])
        else:
            tags.delall("TCOM")
        if track.genre:
            tags.setall("TCON", [TCON(encoding=3, text=track.genre)])
        else:
            tags.delall("TCON")
        if track.year > 0:
            tags.setall("TDRC", [TDRC(encoding=3, text=str(track.year))])
        else:
            tags.delall("TDRC")
        tags.setall("TRCK", [TRCK(encoding=3, text=str(max(1, track.track_number)))])
        tags.setall("TPOS", [TPOS(encoding=3, text=str(max(1, track.disc_number)))])
        tags.setall("TCMP", [TCMP(encoding=3, text="1" if track.is_compilation else "0")])
        if track.rating > 0:
            popm_map = {1: 1, 2: 64, 3: 128, 4: 196, 5: 255}
            tags.setall("POPM", [POPM(email="rondino", rating=popm_map.get(track.rating, 0), count=track.play_count)])
        # Remove any existing advisory TXXX frames before writing (or clearing) rating
        advisory_descs = {"itunesadvisory", "explicit", "content_advisory", "content advisory", "rating"}
        for key in list(tags.keys()):
            if key.startswith("TXXX:"):
                frame = tags.get(key)
                desc = str(getattr(frame, "desc", "") or "").strip().casefold()
                if desc in advisory_descs:
                    del tags[key]
        if track.content_rating in ("explicit", "clean"):
            adv = "1" if track.content_rating == "explicit" else "2"
            tags.add(TXXX(encoding=3, desc="ITUNESADVISORY", text=adv))
        if lyrics_text:
            tags.setall("USLT", [USLT(encoding=3, lang="und", desc="", text=lyrics_text)])
        else:
            tags.delall("USLT")
        if jpeg_bytes:
            tags.delall("APIC")
            tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=jpeg_bytes))
        elif not track.cover_path:
            tags.delall("APIC")
        tags.save(str(audio_path))
        return True, _("MP3 tags saved")

    if ext in (".m4a", ".m4b", ".mp4"):
        mp4 = MP4(str(audio_path))
        mp4["\xa9nam"] = [track.title]
        mp4["\xa9ART"] = [track.artist]
        mp4["\xa9alb"] = [track.album]
        if track.album_artist:
            mp4["aART"] = [track.album_artist]
        else:
            mp4.pop("aART", None)
        if track.composer:
            mp4["\xa9wrt"] = [track.composer]
        else:
            mp4.pop("\xa9wrt", None)
        if track.genre:
            mp4["\xa9gen"] = [track.genre]
        else:
            mp4.pop("\xa9gen", None)
        if track.year > 0:
            mp4["\xa9day"] = [str(track.year)]
        else:
            mp4.pop("\xa9day", None)
        mp4["trkn"] = [(max(1, track.track_number), 0)]
        mp4["disk"] = [(max(1, track.disc_number), 0)]
        mp4["cpil"] = bool(track.is_compilation)
        if track.content_rating == "explicit":
            mp4["rtng"] = [1]
        elif track.content_rating == "clean":
            mp4["rtng"] = [2]
        else:
            mp4.pop("rtng", None)
        if lyrics_text:
            mp4["\xa9lyr"] = [lyrics_text]
        else:
            mp4.pop("\xa9lyr", None)
        if jpeg_bytes:
            mp4["covr"] = [MP4Cover(jpeg_bytes, imageformat=MP4Cover.FORMAT_JPEG)]
        elif not track.cover_path:
            mp4.pop("covr", None)
        mp4.save()
        return True, _("MP4/M4A tags saved")

    if ext == ".flac":
        fl = FLAC(str(audio_path))
        fl["title"] = [track.title]
        fl["artist"] = [track.artist]
        fl["album"] = [track.album]
        if track.album_artist:
            fl["albumartist"] = [track.album_artist]
        else:
            fl.pop("albumartist", None)
        if track.composer:
            fl["composer"] = [track.composer]
        else:
            fl.pop("composer", None)
        if track.genre:
            fl["genre"] = [track.genre]
        else:
            fl.pop("genre", None)
        if track.year > 0:
            fl["date"] = [str(track.year)]
        else:
            fl.pop("date", None)
        fl["tracknumber"] = [str(max(1, track.track_number))]
        fl["discnumber"] = [str(max(1, track.disc_number))]
        fl["compilation"] = ["1" if track.is_compilation else "0"]
        if track.rating > 0:
            fl["rating"] = [str(track.rating * 20)]
        for adv_key in ("ITUNESADVISORY", "itunesadvisory", "EXPLICIT", "explicit", "CONTENT_ADVISORY"):
            fl.pop(adv_key, None)
        if track.content_rating in ("explicit", "clean"):
            fl["ITUNESADVISORY"] = ["1" if track.content_rating == "explicit" else "2"]
        if lyrics_text:
            fl["lyrics"] = [lyrics_text]
        else:
            fl.pop("lyrics", None)
        if jpeg_bytes:
            fl.clear_pictures()
            pic = Picture()
            pic.type = 3
            pic.mime = "image/jpeg"
            pic.data = jpeg_bytes
            fl.add_picture(pic)
        elif not track.cover_path:
            fl.clear_pictures()
        fl.save()
        return True, _("FLAC tags saved")

    mf = mutagen.File(str(audio_path), easy=True)
    if mf is None:
        return False, _("Format not supported by mutagen")
    mf["title"] = [track.title]
    mf["artist"] = [track.artist]
    mf["album"] = [track.album]
    if track.album_artist:
        mf["albumartist"] = [track.album_artist]
    if track.composer:
        mf["composer"] = [track.composer]
    if track.genre:
        mf["genre"] = [track.genre]
    if track.year > 0:
        mf["date"] = [str(track.year)]
    mf["tracknumber"] = [str(max(1, track.track_number))]
    mf["discnumber"] = [str(max(1, track.disc_number))]
    mf.save()
    return True, _("Tags saved")


def _write_with_ffmpeg(audio_path: Path, track: Track) -> tuple[bool, str]:
    """Losslessly rewrite audio file tags (and cover when supported) via ffmpeg -c:a copy."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return False, _("ffmpeg not found on the system")

    ext = audio_path.suffix.lower()
    if ext not in _FFMPEG_TAG_EXTS:
        fmt = ext or _("no extension")
        return False, _("Format {ext} not supported for writing tags").format(ext=fmt)

    cover_tmp: Path | None = None
    embed_cover = False
    if ext in _FFMPEG_COVER_EXTS and track.cover_path:
        jpeg_bytes = _prepare_jpeg_bytes(track.cover_path)
        if jpeg_bytes:
            fd, cover_tmp_str = tempfile.mkstemp(prefix="rondino-cov-", suffix=".jpg")
            try:
                os.write(fd, jpeg_bytes)
                cover_tmp = Path(cover_tmp_str)
                embed_cover = True
            finally:
                os.close(fd)

    out_tmp = audio_path.with_name(f".{audio_path.stem}.{threading.get_ident()}.tmp{ext}")
    cmd: list[str] = [
        ffmpeg_bin,
        "-y",
        "-v",
        "error",
        "-i",
        str(audio_path),
    ]
    if embed_cover and cover_tmp is not None:
        cmd.extend(["-i", str(cover_tmp), "-map", "0:a", "-map", "1:0"])
        cmd.extend(["-c:a", "copy", "-c:v", "copy", "-disposition:v:0", "attached_pic"])
    else:
        cmd.extend(["-map", "0:a", "-c:a", "copy"])

    # Preserve existing metadata while updating edited fields
    cmd.extend(["-map_metadata", "0"])
    meta_pairs: list[tuple[str, str]] = [
        ("title", track.title),
        ("artist", track.artist),
        ("album", track.album),
        ("album_artist", track.album_artist),
        ("composer", track.composer),
        ("genre", track.genre),
        ("date", str(track.year) if track.year > 0 else ""),
        ("track", str(max(1, track.track_number))),
        ("disc", str(max(1, track.disc_number))),
        ("compilation", "1" if track.is_compilation else "0"),
    ]
    if track.content_rating == "explicit":
        meta_pairs.append(("ITUNESADVISORY", "1"))
        meta_pairs.append(("EXPLICIT", ""))
        meta_pairs.append(("CONTENT_ADVISORY", ""))
    elif track.content_rating == "clean":
        meta_pairs.append(("ITUNESADVISORY", "2"))
        meta_pairs.append(("EXPLICIT", ""))
        meta_pairs.append(("CONTENT_ADVISORY", ""))
    else:
        meta_pairs.append(("ITUNESADVISORY", ""))
        meta_pairs.append(("EXPLICIT", ""))
        meta_pairs.append(("CONTENT_ADVISORY", ""))
    if track.rating > 0:
        meta_pairs.append(("rating", str(track.rating * 20)))

    lyrics_text = (
        _format_lrc_content(track.synced_lyrics, track.word_synced_lyrics)
        if track.synced_lyrics
        else track.plain_lyrics.strip()
    )
    meta_pairs.append(("lyrics", lyrics_text))

    for k, v in meta_pairs:
        cmd.extend(["-metadata", f"{k}={v}"])

    if ext == ".mp3":
        cmd.extend(["-id3v2_version", "3"])

    cmd.append(str(out_tmp))

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        if proc.returncode != 0 or not out_tmp.is_file() or out_tmp.stat().st_size == 0:
            err = (proc.stderr or "").strip() or _("exit code {code}").format(code=proc.returncode)
            logger.warning("ffmpeg falhou ao gravar tags em %s: %s", audio_path, err)
            try:
                out_tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False, _("Failed to write to file ({error})").format(error=err)

        os.replace(out_tmp, audio_path)
        return True, _("Tags written to file")
    except Exception as exc:
        logger.warning("Erro ao gravar tags via ffmpeg em %s: %s", audio_path, exc)
        try:
            out_tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False, str(exc)
    finally:
        if cover_tmp is not None:
            try:
                cover_tmp.unlink(missing_ok=True)
            except OSError:
                pass


def write_track_tags_to_file(track: Track) -> tuple[bool, str]:
    """Write a Track's metadata, lyrics, and cover back to its real audio file on disk.

    Also writes a matching `.lrc` sidecar file when synced lyrics are present.
    Never modifies audio samples (lossless copy/in-place tag update).
    """
    audio_path = uri_to_local_path(track.uri)
    if audio_path is None or not audio_path.is_file():
        return False, _("Audio file not found on disk")

    path_lock = _get_path_lock(audio_path)
    with _TAG_WRITE_SEMAPHORE, path_lock:
        if not audio_path.is_file():
            return False, _("Audio file not found on disk")

        if track.synced_lyrics:
            _write_sidecar_lrc(audio_path, track.synced_lyrics, track.word_synced_lyrics)

        try:
            import mutagen as _mutagen  # noqa: F401  # type: ignore[import-not-found]
            has_mutagen = True
        except ImportError:
            has_mutagen = False

        if has_mutagen:
            try:
                ok, msg = _write_with_mutagen(audio_path, track)
                if ok:
                    return True, msg
            except Exception as exc:
                logger.debug("Fallback do mutagen para ffmpeg em %s: %s", audio_path, exc)

        return _write_with_ffmpeg(audio_path, track)
