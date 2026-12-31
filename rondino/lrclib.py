"""On-demand word/syllable & line-synced lyrics fetchers (BetterLyrics, Unison, LRCMUX, LRCLIB)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import logging
import urllib.error
import urllib.parse
import urllib.request

from rondino import VERSION
from rondino.i18n import _
from rondino.models import Track
from rondino.scanner import format_lrc_rich, parse_lrc_rich, parse_ttml_lyrics


@dataclass
class LyricsCandidate:
    """Single lyrics result returned by an online provider for user selection."""

    source: str  # "BetterLyrics" | "Unison" | "LRCMUX" | "LRCLIB"
    title: str
    artist: str
    album: str
    synced_lrc: str = ""
    plain_lyrics: str = ""
    is_word_synced: bool = False
    preview_text: str = ""
    line_count: int = 0

    @property
    def raw_text(self) -> str:
        return self.synced_lrc if self.synced_lrc else self.plain_lyrics

    @property
    def sync_label(self) -> str:
        if self.synced_lrc and self.is_word_synced:
            return _("Word-by-word")
        if self.synced_lrc:
            return _("Synced")
        return _("Plain text")

logger = logging.getLogger(__name__)

_USER_AGENT = f"Rondino/{VERSION} (https://github.com/teteonauta/Rondino)"
_BETTERLYRICS_URLS = (
    "https://api.betterlyrics.org/getLyrics",
    "https://lyrics-api.boidu.dev/getLyrics",
)
_UNISON_URL = "https://unison.betterlyrics.org/lyrics"
_LRCMUX_URL = "https://api.lrcmux.dev/get"
_LRCLIB_GET_URL = "https://lrclib.net/api/get"
_LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"


def _request_json(url: str, timeout: float = 8.0) -> object:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read().decode("utf-8", errors="replace")
        return json.loads(data)


def _fetch_betterlyrics(
    title: str, artist: str, album: str, duration: int, timeout: float
) -> tuple[str, str, bool]:
    """Fetch syllable/word-synced TTML lyrics from BetterLyrics -> (lrc_text, plain, is_word)."""
    if not title or not artist:
        return "", "", False
    params: dict[str, str] = {"s": title, "a": artist}
    if album:
        params["al"] = album
    if duration > 0:
        params["d"] = str(duration)
    qs = urllib.parse.urlencode(params)

    for base in _BETTERLYRICS_URLS:
        try:
            payload = _request_json(f"{base}?{qs}", timeout=timeout)
        except Exception as exc:
            logger.debug("BetterLyrics (%s) failed: %s", base, exc)
            continue
        if not isinstance(payload, dict):
            continue
        ttml = str(payload.get("ttml") or "").strip()
        if not ttml:
            continue
        synced, words, plain = parse_ttml_lyrics(ttml)
        if synced:
            return format_lrc_rich(synced, words), "", any(bool(w) for w in words)
        if plain:
            return "", plain, False
    return "", "", False


def _fetch_unison(
    title: str, artist: str, timeout: float
) -> tuple[str, str, bool]:
    """Fetch community-curated syllable/word-synced TTML/LRC from unison.betterlyrics.org."""
    if not title or not artist:
        return "", "", False
    qs = urllib.parse.urlencode({"song": title, "artist": artist})
    try:
        payload = _request_json(f"{_UNISON_URL}?{qs}", timeout=timeout)
    except Exception as exc:
        logger.debug("Unison lyrics lookup failed: %s", exc)
        return "", "", False

    if not isinstance(payload, dict) or not payload.get("success"):
        return "", "", False
    data = payload.get("data")
    if not isinstance(data, dict):
        return "", "", False
    raw = str(data.get("lyrics") or "").strip()
    if not raw:
        return "", "", False

    synced, words, plain = parse_lrc_rich(raw)
    if synced:
        return format_lrc_rich(synced, words), "", any(bool(w) for w in words)
    if plain:
        return "", plain, False
    return "", "", False


def _parse_lrcmux_payload(payload: object) -> tuple[str, str, bool]:
    """Convert an LRCMUX JSON payload into Enhanced LRC or plain lyrics."""
    if not isinstance(payload, dict):
        return "", "", False
    lines_raw = payload.get("lines")
    if not isinstance(lines_raw, list) or not lines_raw:
        return "", "", False

    synced: list[tuple[float, str]] = []
    word_lines: list[list[tuple[float, float, str]]] = []
    plain_lines: list[str] = []

    for item in lines_raw:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        start_ms = item.get("start")
        words_raw = item.get("words")

        if isinstance(words_raw, list) and words_raw:
            segs: list[tuple[float, float, str]] = []
            for w in words_raw:
                if not isinstance(w, dict):
                    continue
                wtxt = str(w.get("text") or "")
                ws = w.get("start")
                we = w.get("end")
                if not wtxt or not isinstance(ws, (int, float)):
                    continue
                s_sec = max(0.0, float(ws) / 1000.0)
                e_sec = (
                    max(s_sec + 0.04, float(we) / 1000.0)
                    if isinstance(we, (int, float))
                    else s_sec + 0.30
                )
                segs.append((s_sec, e_sec, wtxt))
            if segs:
                # Trim outer whitespace while preserving internal spacing between words/syllables
                s0, e0, t0 = segs[0]
                segs[0] = (s0, e0, t0.lstrip())
                sl, el, tl = segs[-1]
                segs[-1] = (sl, el, tl.rstrip())
                segs = [seg for seg in segs if seg[2]]
                if segs:
                    joined = "".join(seg[2] for seg in segs)
                    line_start = (
                        max(0.0, float(start_ms) / 1000.0)
                        if isinstance(start_ms, (int, float))
                        else segs[0][0]
                    )
                    synced.append((line_start, joined))
                    word_lines.append(segs)
                    continue

        if text:
            if isinstance(start_ms, (int, float)):
                synced.append((max(0.0, float(start_ms) / 1000.0), text))
                word_lines.append([])
            else:
                plain_lines.append(text)

    if synced:
        has_words = any(bool(w) for w in word_lines)
        return format_lrc_rich(synced, word_lines if has_words else []), "", has_words
    if plain_lines:
        return "", "\n".join(plain_lines).strip(), False
    return "", "", False


def _fetch_lrcmux(
    title: str, artist: str, album: str, duration: int, timeout: float
) -> tuple[str, str, bool]:
    """Fetch word-synced or line-synced lyrics from api.lrcmux.dev."""
    if not title or not artist:
        return "", "", False
    params: dict[str, str] = {"artist": artist, "title": title}
    if album:
        params["album"] = album
    if duration > 0:
        params["duration"] = str(duration)
    qs = urllib.parse.urlencode(params)
    try:
        payload = _request_json(f"{_LRCMUX_URL}?{qs}", timeout=timeout)
    except Exception as exc:
        logger.debug("LRCMUX lyrics lookup failed: %s", exc)
        return "", "", False
    return _parse_lrcmux_payload(payload)


def _fetch_lrclib(
    title: str, artist: str, album: str, duration: int, timeout: float
) -> tuple[str, str, bool]:
    """Fetch line-synced or plain lyrics from lrclib.net (exact match + fuzzy search)."""
    params: dict[str, str] = {"track_name": title}
    if artist:
        params["artist_name"] = artist
    if album:
        params["album_name"] = album
    if duration > 0:
        params["duration"] = str(duration)

    try:
        payload = _request_json(
            f"{_LRCLIB_GET_URL}?{urllib.parse.urlencode(params)}",
            timeout=timeout,
        )
        if isinstance(payload, dict):
            synced = str(payload.get("syncedLyrics") or "").strip()
            plain = str(payload.get("plainLyrics") or "").strip()
            if synced:
                s_lines, w_lines, _p = parse_lrc_rich(synced)
                return (
                    format_lrc_rich(s_lines, w_lines) if s_lines else synced,
                    "",
                    any(bool(w) for w in w_lines),
                )
            if plain:
                return "", plain, False
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            logger.debug("LRCLIB /api/get HTTP %d", exc.code)
            return "", "", False
    except Exception as exc:
        logger.debug("LRCLIB /api/get failed: %s", exc)
        return "", "", False

    search_params: dict[str, str] = {"track_name": title}
    if artist:
        search_params["artist_name"] = artist
    try:
        results = _request_json(
            f"{_LRCLIB_SEARCH_URL}?{urllib.parse.urlencode(search_params)}",
            timeout=timeout,
        )
        if isinstance(results, list) and results:
            def _rank(item: dict) -> tuple[int, float]:
                has_sync = 1 if str(item.get("syncedLyrics") or "").strip() else 0
                item_dur = float(item.get("duration") or 0)
                dur_diff = abs(item_dur - duration) if (duration > 0 and item_dur > 0) else 0.0
                return (-has_sync, dur_diff)

            valid = [
                it
                for it in results
                if isinstance(it, dict)
                and (
                    str(it.get("syncedLyrics") or "").strip()
                    or str(it.get("plainLyrics") or "").strip()
                )
            ]
            if valid:
                valid.sort(key=_rank)
                best = valid[0]
                synced = str(best.get("syncedLyrics") or "").strip()
                plain = str(best.get("plainLyrics") or "").strip()
                if synced:
                    s_lines, w_lines, _p = parse_lrc_rich(synced)
                    return (
                        format_lrc_rich(s_lines, w_lines) if s_lines else synced,
                        "",
                        any(bool(w) for w in w_lines),
                    )
                if plain:
                    return "", plain, False
    except Exception as exc:
        logger.debug("LRCLIB /api/search failed: %s", exc)
    return "", "", False


def fetch_lyrics_online_detailed(
    track: Track,
    timeout: float = 8.0,
    *,
    use_betterlyrics: bool = True,
    use_unison: bool = True,
    use_lrcmux: bool = True,
    use_lrclib: bool = True,
) -> tuple[str, str, str, bool, str]:
    """Fetch the richest available lyrics across enabled keyless providers.

    Priority: word/syllable-synced (BetterLyrics -> Unison -> LRCMUX) -> line-synced -> plain.
    Returns `(synced_lrc, plain_lyrics, source_name, is_word_synced, status_message)`.
    """
    title = (track.title or "").strip()
    artist = (track.artist or "").strip()
    album = (track.album or "").strip()
    duration = int(track.duration or 0)

    if not title:
        return "", "", "", False, _("Track needs a title to search for lyrics.")

    if not (use_betterlyrics or use_unison or use_lrcmux or use_lrclib):
        return "", "", "", False, _("Enable a lyrics source in Preferences → Services.")

    best_line: tuple[str, str] | None = None  # (synced_lrc, source_name)
    best_plain: tuple[str, str] | None = None  # (plain_text, source_name)

    providers: list[tuple[str, bool, object]] = [
        ("BetterLyrics", use_betterlyrics, lambda: _fetch_betterlyrics(title, artist, album, duration, timeout)),
        ("Unison", use_unison, lambda: _fetch_unison(title, artist, timeout)),
        ("LRCMUX", use_lrcmux, lambda: _fetch_lrcmux(title, artist, album, duration, timeout)),
        ("LRCLIB", use_lrclib, lambda: _fetch_lrclib(title, artist, album, duration, timeout)),
    ]

    for source_name, enabled, fetcher in providers:
        if not enabled:
            continue
        synced, plain, is_word = fetcher()  # type: ignore[operator]
        if synced and is_word:
            return (
                synced,
                "",
                source_name,
                True,
                _("Word-synced lyrics found via {source}.").format(source=source_name),
            )
        if synced and best_line is None:
            best_line = (synced, source_name)
        if plain and best_plain is None:
            best_plain = (plain, source_name)

    if best_line is not None:
        synced_txt, src = best_line
        return (
            synced_txt,
            "",
            src,
            False,
            _("Synced lyrics found via {source}.").format(source=src),
        )

    if best_plain is not None:
        plain_txt, src = best_plain
        return (
            "",
            plain_txt,
            src,
            False,
            _("Plain lyrics found via {source}.").format(source=src),
        )

    return "", "", "", False, _("No lyrics found for this track.")


def _build_lyrics_preview(synced_lrc: str, plain_lyrics: str) -> tuple[str, int]:
    """Return a clean human-readable multi-line preview and total line count."""
    if synced_lrc:
        s_lines, _w_lines, _p = parse_lrc_rich(synced_lrc)
        clean_lines = [txt.strip() for _ts, txt in s_lines if txt.strip()]
    else:
        clean_lines = [ln.strip() for ln in plain_lyrics.splitlines() if ln.strip()]
    return "\n".join(clean_lines), len(clean_lines)


def _fetch_lrclib_candidates(
    title: str, artist: str, album: str, duration: int, timeout: float, limit: int = 4
) -> list[LyricsCandidate]:
    """Fetch multiple distinct candidates from LRCLIB (/api/get + /api/search)."""
    out: list[LyricsCandidate] = []
    seen_sigs: set[str] = set()

    def _add(item: dict) -> None:
        synced = str(item.get("syncedLyrics") or "").strip()
        plain = str(item.get("plainLyrics") or "").strip()
        if not synced and not plain:
            return
        is_word = False
        if synced:
            s_lines, w_lines, _p = parse_lrc_rich(synced)
            synced = format_lrc_rich(s_lines, w_lines) if s_lines else synced
            is_word = any(bool(w) for w in w_lines)
            plain = ""
        preview, count = _build_lyrics_preview(synced, plain)
        sig = f"{bool(synced)}|{preview[:160].casefold()}"
        if not preview or sig in seen_sigs:
            return
        seen_sigs.add(sig)
        out.append(
            LyricsCandidate(
                source="LRCLIB",
                title=str(item.get("trackName") or title).strip() or title,
                artist=str(item.get("artistName") or artist).strip() or artist,
                album=str(item.get("albumName") or album).strip(),
                synced_lrc=synced,
                plain_lyrics=plain,
                is_word_synced=is_word,
                preview_text=preview,
                line_count=count,
            )
        )

    if artist:
        params: dict[str, str] = {"track_name": title, "artist_name": artist}
        if album:
            params["album_name"] = album
        if duration > 0:
            params["duration"] = str(duration)
        try:
            payload = _request_json(
                f"{_LRCLIB_GET_URL}?{urllib.parse.urlencode(params)}", timeout=timeout
            )
            if isinstance(payload, dict):
                _add(payload)
        except Exception:
            pass

    search_params: dict[str, str] = {"track_name": title}
    if artist:
        search_params["artist_name"] = artist
    try:
        results = _request_json(
            f"{_LRCLIB_SEARCH_URL}?{urllib.parse.urlencode(search_params)}",
            timeout=timeout,
        )
        if isinstance(results, list):
            valid = [
                it
                for it in results
                if isinstance(it, dict)
                and (
                    str(it.get("syncedLyrics") or "").strip()
                    or str(it.get("plainLyrics") or "").strip()
                )
            ]
            valid.sort(
                key=lambda item: (
                    0 if str(item.get("syncedLyrics") or "").strip() else 1,
                    abs(float(item.get("duration") or 0) - duration)
                    if (duration > 0 and float(item.get("duration") or 0) > 0)
                    else 0.0,
                )
            )
            for it in valid:
                _add(it)
                if len(out) >= limit:
                    break
    except Exception as exc:
        logger.debug("LRCLIB candidate search failed: %s", exc)
    return out


def search_lyrics_online_candidates(
    track: Track,
    timeout: float = 8.0,
    *,
    use_betterlyrics: bool = True,
    use_unison: bool = True,
    use_lrcmux: bool = True,
    use_lrclib: bool = True,
) -> list[LyricsCandidate]:
    """Query all enabled lyrics providers in parallel and return all available candidates."""
    title = (track.title or "").strip()
    artist = (track.artist or "").strip()
    album = (track.album or "").strip()
    duration = int(track.duration or 0)

    if not title or not (use_betterlyrics or use_unison or use_lrcmux or use_lrclib):
        return []

    def _wrap_single(src: str, fn) -> list[LyricsCandidate]:
        synced, plain, is_word = fn()
        if not synced and not plain:
            return []
        preview, count = _build_lyrics_preview(synced, plain)
        if not preview:
            return []
        return [
            LyricsCandidate(
                source=src,
                title=title,
                artist=artist,
                album=album,
                synced_lrc=synced,
                plain_lyrics=plain,
                is_word_synced=is_word,
                preview_text=preview,
                line_count=count,
            )
        ]

    tasks: list[tuple[int, object]] = []
    if use_betterlyrics:
        tasks.append(
            (0, lambda: _wrap_single("BetterLyrics", lambda: _fetch_betterlyrics(title, artist, album, duration, timeout)))
        )
    if use_unison:
        tasks.append(
            (1, lambda: _wrap_single("Unison", lambda: _fetch_unison(title, artist, timeout)))
        )
    if use_lrcmux:
        tasks.append(
            (2, lambda: _wrap_single("LRCMUX", lambda: _fetch_lrcmux(title, artist, album, duration, timeout)))
        )
    if use_lrclib:
        tasks.append(
            (3, lambda: _fetch_lrclib_candidates(title, artist, album, duration, timeout))
        )

    ordered: list[tuple[int, list[LyricsCandidate]]] = []
    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futs = [(prio, pool.submit(fn)) for prio, fn in tasks]  # type: ignore[arg-type]
        for prio, fut in futs:
            try:
                ordered.append((prio, fut.result()))
            except Exception as exc:
                logger.debug("Lyrics provider task failed: %s", exc)

    ordered.sort(key=lambda pair: pair[0])
    all_cands: list[LyricsCandidate] = []
    for _prio, cands in ordered:
        all_cands.extend(cands)

    # Sort richest sync type first while preserving provider order within each tier
    all_cands.sort(
        key=lambda c: (
            0 if (c.synced_lrc and c.is_word_synced) else (1 if c.synced_lrc else 2)
        )
    )
    return all_cands


def fetch_lyrics_online(
    track: Track,
    timeout: float = 8.0,
    *,
    use_betterlyrics: bool = True,
    use_unison: bool = True,
    use_lrcmux: bool = True,
    use_lrclib: bool = True,
) -> tuple[str, str, str]:
    """Fetch word-synced, line-synced, or plain lyrics from enabled online providers.

    Returns `(synced_lrc, plain_lyrics, status_message)`.
    """
    synced, plain, _src, _is_word, status = fetch_lyrics_online_detailed(
        track,
        timeout=timeout,
        use_betterlyrics=use_betterlyrics,
        use_unison=use_unison,
        use_lrcmux=use_lrcmux,
        use_lrclib=use_lrclib,
    )
    return synced, plain, status
