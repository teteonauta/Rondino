"""On-demand synchronized lyrics fetcher using the open LRCLIB API (lrclib.net)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from rondino import VERSION
from rondino.models import Track

_USER_AGENT = f"Rondino/{VERSION} (https://github.com/teteonauta/Rondino)"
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


def fetch_lyrics_online(track: Track, timeout: float = 8.0) -> tuple[str, str, str]:
    """Fetch synced or plain lyrics from LRCLIB on explicit user request.

    Returns `(synced_lrc, plain_lyrics, status_message)`.
    """
    title = (track.title or "").strip()
    artist = (track.artist or "").strip()
    album = (track.album or "").strip()
    duration = int(track.duration or 0)

    if not title:
        return "", "", "A faixa precisa de título para buscar a letra."

    # 1. Exact metadata match via /api/get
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
            if synced or plain:
                kind = "sincronizada" if synced else "em texto"
                return synced, plain, f"Letra {kind} encontrada via LRCLIB."
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            return "", "", f"Serviço de letras indisponível (HTTP {exc.code})."
    except Exception:
        return "", "", "Sem conexão com o serviço de letras (LRCLIB)."

    # 2. Fallback fuzzy search via /api/search
    search_params: dict[str, str] = {"track_name": title}
    if artist:
        search_params["artist_name"] = artist
    try:
        results = _request_json(
            f"{_LRCLIB_SEARCH_URL}?{urllib.parse.urlencode(search_params)}",
            timeout=timeout,
        )
        if isinstance(results, list) and results:
            # Prefer results with synced lyrics and closest duration
            def _rank(item: dict) -> tuple[int, float]:
                has_sync = 1 if str(item.get("syncedLyrics") or "").strip() else 0
                item_dur = float(item.get("duration") or 0)
                dur_diff = abs(item_dur - duration) if (duration > 0 and item_dur > 0) else 0.0
                return (-has_sync, dur_diff)

            valid = [
                it
                for it in results
                if isinstance(it, dict)
                and (str(it.get("syncedLyrics") or "").strip() or str(it.get("plainLyrics") or "").strip())
            ]
            if valid:
                valid.sort(key=_rank)
                best = valid[0]
                synced = str(best.get("syncedLyrics") or "").strip()
                plain = str(best.get("plainLyrics") or "").strip()
                kind = "sincronizada" if synced else "em texto"
                return synced, plain, f"Letra {kind} encontrada via LRCLIB."
    except Exception:
        return "", "", "Não foi possível consultar o serviço de letras."

    return "", "", "Nenhuma letra encontrada para esta faixa no LRCLIB."
