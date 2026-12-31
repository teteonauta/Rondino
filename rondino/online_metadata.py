"""On-demand online metadata, cover art & artist info providers (keyless free APIs).

Supported providers (all optional and toggleable live in Configurações -> Serviços):
- Deezer Public API (HD artist photos 1000x1000, HD album covers, track/album metadata)
- iTunes Search API (HD album covers 1000x1000, genres, years, track/disc numbers, E/C ratings)
- MusicBrainz + Cover Art Archive (open encyclopedia metadata, composers & official covers)
- Wikipédia PT (clean Portuguese artist biographies)
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
from pathlib import Path
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib

from rondino import APP_NAME, VERSION
from rondino.i18n import _, is_portuguese

logger = logging.getLogger(__name__)

_USER_AGENT = f"{APP_NAME}/{VERSION} (https://github.com/teteonauta/Rondino)"
_HTTP_TIMEOUT = 10
_MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB safety cap

# Respect MusicBrainz's 1 request/second rate-limit policy across threads
_MB_LOCK = threading.Lock()
_MB_LAST_REQ = 0.0


@dataclass
class TrackMetadataCandidate:
    """Candidate track or album metadata returned by an online provider."""

    source: str  # "iTunes" | "Deezer" | "MusicBrainz"
    title: str = ""
    artist: str = ""
    album: str = ""
    album_artist: str = ""
    composer: str = ""
    genre: str = ""
    year: int = 0
    track_number: int = 0
    disc_number: int = 0
    content_rating: str | None = None  # "explicit" | "clean" | None
    cover_url: str = ""
    duration: int = 0
    score: float = 0.0


@dataclass
class ArtistInfoCandidate:
    """Candidate artist photo and/or Portuguese biography from online providers."""

    source: str  # "Deezer" | "Wikipédia" | "Deezer + Wikipédia"
    name: str = ""
    photo_url: str = ""
    bio: str = ""
    fans: int = 0
    score: float = 0.0


def _norm(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", (text or "").casefold())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", stripped)).strip()


def _similarity(query: str, candidate: str) -> float:
    nq, nc = _norm(query), _norm(candidate)
    if not nq or not nc:
        return 0.0
    if nq == nc:
        return 1.0
    if nq in nc or nc in nq:
        return 0.75
    q_words = set(nq.split())
    c_words = set(nc.split())
    if not q_words or not c_words:
        return 0.0
    inter = len(q_words & c_words)
    union = len(q_words | c_words)
    return inter / max(1, union)


def _http_get_json(url: str, *, timeout: int = _HTTP_TIMEOUT) -> object | None:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        logger.debug("Online metadata GET failed (%s): %s", url, exc)
        return None


def _mb_get_json(url: str) -> object | None:
    """Rate-limited GET for MusicBrainz (max 1 req/s, with 1 retry on transient HTTP 503)."""
    global _MB_LAST_REQ
    for attempt in range(2):
        with _MB_LOCK:
            wait = 1.15 - (time.monotonic() - _MB_LAST_REQ)
            if wait > 0:
                time.sleep(wait)
            _MB_LAST_REQ = time.monotonic()
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": _USER_AGENT,
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                if resp.status != 200:
                    return None
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code == 503 and attempt == 0:
                time.sleep(1.25)
                continue
            logger.debug("MusicBrainz HTTP %s (%s)", exc.code, url)
            return None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            logger.debug("MusicBrainz GET failed (%s): %s", url, exc)
            return None
    return None


def _extract_year(date_str: str | None) -> int:
    if not date_str:
        return 0
    m = re.match(r"(\d{4})", str(date_str).strip())
    if not m:
        return 0
    yr = int(m.group(1))
    return yr if 1900 <= yr <= 2100 else 0


def _upgrade_itunes_artwork(url: str) -> str:
    """Upgrade iTunes 100x100 thumbnail URL to crisp 1000x1000 artwork."""
    if not url:
        return ""
    return re.sub(r"/\d+x\d+bb\.(jpg|jpeg|png|webp)$", r"/1000x1000bb.\1", url)


# ----------------------------------------------------------------------
# Image Download Cache (~/.cache/rondino/online_art/)
# ----------------------------------------------------------------------


def _online_art_cache_dir() -> Path:
    return Path(GLib.get_user_cache_dir()) / "rondino" / "online_art"


def download_online_image(url: str, *, timeout: int = _HTTP_TIMEOUT) -> str:
    """Download an online cover/photo URL into local cache and return its file path (or '')."""
    if not url or not url.startswith(("http://", "https://")):
        return ""
    cache_dir = _online_art_cache_dir()
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
    for ext in (".jpg", ".png", ".webp"):
        existing = cache_dir / f"{digest}{ext}"
        if existing.is_file() and existing.stat().st_size > 256:
            return str(existing)

    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return ""
            data = resp.read(_MAX_IMAGE_BYTES + 1)
            if not data or len(data) > _MAX_IMAGE_BYTES or len(data) < 128:
                return ""
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        logger.debug("Falha ao baixar imagem (%s): %s", url, exc)
        return ""

    # Detect actual image magic bytes
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = ".png"
    elif data.startswith(b"\xff\xd8\xff"):
        ext = ".jpg"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        ext = ".webp"
    else:
        return ""

    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        out_path = cache_dir / f"{digest}{ext}"
        tmp_path = cache_dir / f".{digest}.{threading.get_ident()}.tmp"
        tmp_path.write_bytes(data)
        tmp_path.replace(out_path)
        return str(out_path)
    except OSError:
        return ""


# ----------------------------------------------------------------------
# Provider 1: iTunes Search API (Tracks & Albums)
# ----------------------------------------------------------------------


def _search_itunes_tracks(title: str, artist: str, album: str = "", limit: int = 6) -> list[TrackMetadataCandidate]:
    term = " ".join(p for p in (artist.strip(), title.strip()) if p)
    if not term:
        return []
    qs = urllib.parse.urlencode(
        {"term": term, "media": "music", "entity": "song", "limit": str(limit), "country": "BR"}
    )
    payload = _http_get_json(f"https://itunes.apple.com/search?{qs}")
    if not isinstance(payload, dict):
        return []
    results = payload.get("results")
    if not isinstance(results, list):
        return []

    out: list[TrackMetadataCandidate] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        t_name = str(item.get("trackName") or "").strip()
        a_name = str(item.get("artistName") or "").strip()
        alb_name = str(item.get("collectionName") or "").strip()
        if not t_name:
            continue
        expl = str(item.get("trackExplicitness") or "").lower()
        rating: str | None = (
            "explicit" if expl == "explicit" else ("clean" if expl == "cleaned" else None)
        )
        cov = _upgrade_itunes_artwork(str(item.get("artworkUrl100") or ""))
        dur = int(round(int(item.get("trackTimeMillis") or 0) / 1000.0))
        score = _similarity(title, t_name) * 0.55 + _similarity(artist, a_name) * 0.35
        if album:
            score += _similarity(album, alb_name) * 0.10
        out.append(
            TrackMetadataCandidate(
                source="iTunes",
                title=t_name,
                artist=a_name,
                album=alb_name,
                album_artist=a_name,
                genre=str(item.get("primaryGenreName") or "").strip(),
                year=_extract_year(item.get("releaseDate")),
                track_number=int(item.get("trackNumber") or 0),
                disc_number=int(item.get("discNumber") or 0),
                content_rating=rating,
                cover_url=cov,
                duration=dur,
                score=score,
            )
        )
    return out


def _search_itunes_albums(album: str, artist: str, limit: int = 6) -> list[TrackMetadataCandidate]:
    term = " ".join(p for p in (artist.strip(), album.strip()) if p)
    if not term:
        return []
    qs = urllib.parse.urlencode(
        {"term": term, "media": "music", "entity": "album", "limit": str(limit), "country": "BR"}
    )
    payload = _http_get_json(f"https://itunes.apple.com/search?{qs}")
    if not isinstance(payload, dict):
        return []
    results = payload.get("results")
    if not isinstance(results, list):
        return []

    out: list[TrackMetadataCandidate] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        alb_name = str(item.get("collectionName") or "").strip()
        a_name = str(item.get("artistName") or "").strip()
        if not alb_name:
            continue
        expl = str(item.get("collectionExplicitness") or "").lower()
        rating: str | None = (
            "explicit" if expl == "explicit" else ("clean" if expl == "cleaned" else None)
        )
        cov = _upgrade_itunes_artwork(str(item.get("artworkUrl100") or ""))
        score = _similarity(album, alb_name) * 0.60 + _similarity(artist, a_name) * 0.40
        out.append(
            TrackMetadataCandidate(
                source="iTunes",
                artist=a_name,
                album=alb_name,
                album_artist=a_name,
                genre=str(item.get("primaryGenreName") or "").strip(),
                year=_extract_year(item.get("releaseDate")),
                content_rating=rating,
                cover_url=cov,
                score=score,
            )
        )
    return out


# ----------------------------------------------------------------------
# Provider 2: Deezer Public API (Tracks, Albums & HD Artist Portraits)
# ----------------------------------------------------------------------


def _enrich_deezer_album_details(album_id: int) -> tuple[int, str]:
    """Fetch release year & primary genre for a Deezer album ID."""
    if album_id <= 0:
        return 0, ""
    payload = _http_get_json(f"https://api.deezer.com/album/{album_id}")
    if not isinstance(payload, dict):
        return 0, ""
    yr = _extract_year(payload.get("release_date"))
    genre = ""
    genres_obj = payload.get("genres")
    if isinstance(genres_obj, dict):
        gdata = genres_obj.get("data")
        if isinstance(gdata, list) and gdata and isinstance(gdata[0], dict):
            genre = str(gdata[0].get("name") or "").strip()
    return yr, genre


def _search_deezer_tracks(title: str, artist: str, album: str = "", limit: int = 6) -> list[TrackMetadataCandidate]:
    q = " ".join(p for p in (artist.strip(), title.strip()) if p)
    if not q:
        return []
    qs = urllib.parse.urlencode({"q": q, "limit": str(limit)})
    payload = _http_get_json(f"https://api.deezer.com/search/track?{qs}")
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if not isinstance(data, list):
        return []

    out: list[tuple[TrackMetadataCandidate, int]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        t_name = str(item.get("title") or "").strip()
        art_obj = item.get("artist") if isinstance(item.get("artist"), dict) else {}
        alb_obj = item.get("album") if isinstance(item.get("album"), dict) else {}
        a_name = str(art_obj.get("name") or "").strip()
        alb_name = str(alb_obj.get("title") or "").strip()
        if not t_name:
            continue
        cov = str(alb_obj.get("cover_xl") or alb_obj.get("cover_big") or alb_obj.get("cover_medium") or "").strip()
        rating: str | None = "explicit" if item.get("explicit_lyrics") else None
        score = _similarity(title, t_name) * 0.55 + _similarity(artist, a_name) * 0.35
        if album:
            score += _similarity(album, alb_name) * 0.10
        cand = TrackMetadataCandidate(
            source="Deezer",
            title=t_name,
            artist=a_name,
            album=alb_name,
            album_artist=a_name,
            track_number=int(item.get("track_position") or 0),
            disc_number=int(item.get("disk_number") or 0),
            content_rating=rating,
            cover_url=cov,
            duration=int(item.get("duration") or 0),
            score=score,
        )
        out.append((cand, int(alb_obj.get("id") or 0)))

    out.sort(key=lambda pair: pair[0].score, reverse=True)
    # Enrich top match with exact release year & genre from Deezer album endpoint
    if out and out[0][1] > 0:
        yr, gen = _enrich_deezer_album_details(out[0][1])
        if yr:
            out[0][0].year = yr
        if gen:
            out[0][0].genre = gen
    return [c for c, _aid in out]


def _search_deezer_albums(album: str, artist: str, limit: int = 6) -> list[TrackMetadataCandidate]:
    q = " ".join(p for p in (artist.strip(), album.strip()) if p)
    if not q:
        return []
    qs = urllib.parse.urlencode({"q": q, "limit": str(limit)})
    payload = _http_get_json(f"https://api.deezer.com/search/album?{qs}")
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if not isinstance(data, list):
        return []

    out: list[tuple[TrackMetadataCandidate, int]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        alb_name = str(item.get("title") or "").strip()
        art_obj = item.get("artist") if isinstance(item.get("artist"), dict) else {}
        a_name = str(art_obj.get("name") or "").strip()
        if not alb_name:
            continue
        cov = str(item.get("cover_xl") or item.get("cover_big") or item.get("cover_medium") or "").strip()
        rating: str | None = "explicit" if item.get("explicit_lyrics") else None
        score = _similarity(album, alb_name) * 0.60 + _similarity(artist, a_name) * 0.40
        cand = TrackMetadataCandidate(
            source="Deezer",
            artist=a_name,
            album=alb_name,
            album_artist=a_name,
            content_rating=rating,
            cover_url=cov,
            score=score,
        )
        out.append((cand, int(item.get("id") or 0)))

    out.sort(key=lambda pair: pair[0].score, reverse=True)
    if out and out[0][1] > 0:
        yr, gen = _enrich_deezer_album_details(out[0][1])
        if yr:
            out[0][0].year = yr
        if gen:
            out[0][0].genre = gen
    return [c for c, _aid in out]


def _search_deezer_artists(artist_name: str, limit: int = 5) -> list[ArtistInfoCandidate]:
    clean = artist_name.strip()
    if not clean:
        return []
    qs = urllib.parse.urlencode({"q": clean, "limit": str(limit)})
    payload = _http_get_json(f"https://api.deezer.com/search/artist?{qs}")
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if not isinstance(data, list):
        return []

    out: list[ArtistInfoCandidate] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        pic = str(
            item.get("picture_xl")
            or item.get("picture_big")
            or item.get("picture_medium")
            or ""
        ).strip()
        # Skip Deezer's generic blank silhouette placeholder if present
        if "images/artist//" in pic:
            pic = ""
        fans = int(item.get("nb_fan") or 0)
        sim = _similarity(clean, name)
        # Small boost for popular official artist pages when names tie
        score = sim + min(0.08, fans / 5_000_000.0)
        out.append(
            ArtistInfoCandidate(
                source="Deezer",
                name=name,
                photo_url=pic,
                fans=fans,
                score=score,
            )
        )
    out.sort(key=lambda c: c.score, reverse=True)
    return out


# ----------------------------------------------------------------------
# Provider 3: MusicBrainz + Cover Art Archive
# ----------------------------------------------------------------------


def _escape_lucene(text: str) -> str:
    """Escape characters that break MusicBrainz Lucene quoted-phrase queries."""
    return text.strip().replace("\\", " ").replace('"', " ").strip()


def _search_musicbrainz_tracks(title: str, artist: str, album: str = "", limit: int = 4) -> list[TrackMetadataCandidate]:
    parts: list[str] = []
    if _escape_lucene(title):
        parts.append(f'recording:"{_escape_lucene(title)}"')
    if _escape_lucene(artist):
        parts.append(f'artist:"{_escape_lucene(artist)}"')
    if _escape_lucene(album):
        parts.append(f'release:"{_escape_lucene(album)}"')
    if not parts:
        return []
    qs = urllib.parse.urlencode({"query": " AND ".join(parts), "fmt": "json", "limit": str(limit)})
    payload = _mb_get_json(f"https://musicbrainz.org/ws/2/recording/?{qs}")
    recs = payload.get("recordings") if isinstance(payload, dict) else None
    if (not isinstance(recs, list) or not recs) and _escape_lucene(album) and len(parts) > 1:
        # Retry without strict album filter (handles Remastered / Deluxe edition tags cleanly)
        fallback_parts = [p for p in parts if not p.startswith("release:")]
        qs_fb = urllib.parse.urlencode(
            {"query": " AND ".join(fallback_parts), "fmt": "json", "limit": str(limit)}
        )
        payload = _mb_get_json(f"https://musicbrainz.org/ws/2/recording/?{qs_fb}")
        recs = payload.get("recordings") if isinstance(payload, dict) else None
    if not isinstance(recs, list):
        return []

    out: list[TrackMetadataCandidate] = []
    for rec in recs:
        if not isinstance(rec, dict):
            continue
        t_name = str(rec.get("title") or "").strip()
        if not t_name:
            continue
        credits = rec.get("artist-credit")
        a_name = ""
        if isinstance(credits, list):
            a_name = "".join(
                str(c.get("name") or "") + str(c.get("joinphrase") or "")
                for c in credits
                if isinstance(c, dict)
            ).strip()
        releases = rec.get("releases")
        alb_name = ""
        yr = 0
        cov = ""
        if isinstance(releases, list) and releases:
            rel = releases[0] if isinstance(releases[0], dict) else {}
            alb_name = str(rel.get("title") or "").strip()
            yr = _extract_year(rel.get("date"))
            mbid = str(rel.get("id") or "").strip()
            if mbid:
                cov = f"https://coverartarchive.org/release/{mbid}/front-500"
        tags = rec.get("tags")
        genre = ""
        if isinstance(tags, list) and tags:
            best_tag = max(
                (t for t in tags if isinstance(t, dict) and t.get("name")),
                key=lambda t: int(t.get("count") or 0),
                default=None,
            )
            if best_tag is not None:
                genre = str(best_tag["name"]).strip().title()
        dur = int(round(int(rec.get("length") or 0) / 1000.0))
        score = _similarity(title, t_name) * 0.50 + _similarity(artist, a_name) * 0.35
        if album:
            score += _similarity(album, alb_name) * 0.10
        out.append(
            TrackMetadataCandidate(
                source="MusicBrainz",
                title=t_name,
                artist=a_name,
                album=alb_name,
                album_artist=a_name,
                genre=genre,
                year=yr,
                cover_url=cov,
                duration=dur,
                score=score,
            )
        )
    return out


def _search_musicbrainz_albums(album: str, artist: str, limit: int = 4) -> list[TrackMetadataCandidate]:
    parts: list[str] = []
    if _escape_lucene(album):
        parts.append(f'release:"{_escape_lucene(album)}"')
    if _escape_lucene(artist):
        parts.append(f'artist:"{_escape_lucene(artist)}"')
    if not parts:
        return []
    qs = urllib.parse.urlencode({"query": " AND ".join(parts), "fmt": "json", "limit": str(limit)})
    payload = _mb_get_json(f"https://musicbrainz.org/ws/2/release/?{qs}")
    if not isinstance(payload, dict):
        return []
    rels = payload.get("releases")
    if not isinstance(rels, list):
        return []

    out: list[TrackMetadataCandidate] = []
    for rel in rels:
        if not isinstance(rel, dict):
            continue
        alb_name = str(rel.get("title") or "").strip()
        if not alb_name:
            continue
        credits = rel.get("artist-credit")
        a_name = ""
        if isinstance(credits, list):
            a_name = "".join(
                str(c.get("name") or "") + str(c.get("joinphrase") or "")
                for c in credits
                if isinstance(c, dict)
            ).strip()
        yr = _extract_year(rel.get("date"))
        mbid = str(rel.get("id") or "").strip()
        cov = f"https://coverartarchive.org/release/{mbid}/front-500" if mbid else ""
        score = _similarity(album, alb_name) * 0.55 + _similarity(artist, a_name) * 0.40
        out.append(
            TrackMetadataCandidate(
                source="MusicBrainz",
                artist=a_name,
                album=alb_name,
                album_artist=a_name,
                year=yr,
                cover_url=cov,
                score=score,
            )
        )
    return out


# ----------------------------------------------------------------------
# Provider 4: Wikipedia (Locale-aware PT / EN Artist Biographies)
# ----------------------------------------------------------------------


_MUSIC_KEYWORDS_PT = (
    "cantor",
    "cantora",
    "músico",
    "música",
    "banda",
    "dupla",
    "grupo musical",
    "rapper",
    "compositor",
    "compositora",
    "dj",
    "produtor musical",
    "álbum",
    "discografia",
)

_MUSIC_KEYWORDS_EN = (
    "singer",
    "musician",
    "music",
    "band",
    "duo",
    "musical group",
    "rapper",
    "songwriter",
    "composer",
    "dj",
    "record producer",
    "album",
    "discography",
)


def _wikipedia_lang_config() -> tuple[str, tuple[str, ...], str]:
    """Return `(host, keywords, search_terms)` for the active UI language."""
    if is_portuguese():
        return "pt.wikipedia.org", _MUSIC_KEYWORDS_PT, "cantor OR banda OR músico"
    return "en.wikipedia.org", _MUSIC_KEYWORDS_EN, "singer OR band OR musician"


def _fetch_wikipedia_summary(page_title: str, *, host: str | None = None) -> tuple[str, str, str]:
    """Return `(resolved_title, extract, thumbnail_url)` from the active locale's Wikipedia."""
    wiki_host = host or _wikipedia_lang_config()[0]
    encoded = urllib.parse.quote(page_title.replace(" ", "_"), safe="")
    payload = _http_get_json(f"https://{wiki_host}/api/rest_v1/page/summary/{encoded}")
    if not isinstance(payload, dict):
        return "", "", ""
    if str(payload.get("type") or "") == "disambiguation":
        return "", "", ""
    title = str(payload.get("title") or "").strip()
    extract = str(payload.get("extract") or "").strip()
    thumb_obj = payload.get("originalimage") or payload.get("thumbnail")
    thumb = str(thumb_obj.get("source") or "").strip() if isinstance(thumb_obj, dict) else ""
    return title, extract, thumb


def _search_wikipedia_artist_bio(artist_name: str) -> ArtistInfoCandidate | None:
    clean = artist_name.strip()
    if not clean:
        return None

    wiki_host, keywords, search_terms = _wikipedia_lang_config()
    wiki_source = _("Wikipedia")

    # 1. Try direct summary lookup first (fast single request)
    title, extract, thumb = _fetch_wikipedia_summary(clean, host=wiki_host)
    if extract and any(kw in extract.casefold() for kw in keywords):
        return ArtistInfoCandidate(
            source=wiki_source,
            name=title or clean,
            photo_url=thumb,
            bio=extract,
            score=0.95,
        )

    # 2. Fallback: search locale Wikipedia with music context
    qs = urllib.parse.urlencode(
        {
            "action": "query",
            "list": "search",
            "srsearch": f"{clean} {search_terms}",
            "format": "json",
            "srlimit": "3",
        }
    )
    payload = _http_get_json(f"https://{wiki_host}/w/api.php?{qs}")
    if not isinstance(payload, dict):
        return None
    query_obj = payload.get("query")
    hits = query_obj.get("search") if isinstance(query_obj, dict) else None
    if not isinstance(hits, list):
        return None

    for hit in hits:
        if not isinstance(hit, dict):
            continue
        hit_title = str(hit.get("title") or "").strip()
        if not hit_title:
            continue
        if _similarity(clean, re.sub(r"\s*\([^)]*\)\s*$", "", hit_title)) < 0.55:
            continue
        t, ext, pic = _fetch_wikipedia_summary(hit_title, host=wiki_host)
        if ext and any(kw in ext.casefold() for kw in keywords):
            return ArtistInfoCandidate(
                source=wiki_source,
                name=t or clean,
                photo_url=pic,
                bio=ext,
                score=0.85,
            )
    return None


# ----------------------------------------------------------------------
# Public Unified Aggregators
# ----------------------------------------------------------------------


def search_track_metadata(
    title: str,
    artist: str,
    album: str = "",
    *,
    use_itunes: bool = True,
    use_deezer: bool = True,
    use_musicbrainz: bool = True,
) -> list[TrackMetadataCandidate]:
    """Query enabled online metadata providers for a single track and return ranked candidates."""
    candidates: list[TrackMetadataCandidate] = []
    if use_itunes:
        candidates.extend(_search_itunes_tracks(title, artist, album))
    if use_deezer:
        candidates.extend(_search_deezer_tracks(title, artist, album))
    if use_musicbrainz:
        candidates.extend(_search_musicbrainz_tracks(title, artist, album))

    candidates.sort(
        key=lambda c: (round(c.score, 2), bool(c.cover_url), bool(c.genre), bool(c.year)),
        reverse=True,
    )
    return candidates[:12]


def search_album_metadata(
    album: str,
    artist: str,
    *,
    use_itunes: bool = True,
    use_deezer: bool = True,
    use_musicbrainz: bool = True,
) -> list[TrackMetadataCandidate]:
    """Query enabled online metadata providers for an album and return ranked candidates."""
    candidates: list[TrackMetadataCandidate] = []
    if use_itunes:
        candidates.extend(_search_itunes_albums(album, artist))
    if use_deezer:
        candidates.extend(_search_deezer_albums(album, artist))
    if use_musicbrainz:
        candidates.extend(_search_musicbrainz_albums(album, artist))

    candidates.sort(
        key=lambda c: (round(c.score, 2), bool(c.cover_url), bool(c.genre), bool(c.year)),
        reverse=True,
    )
    return candidates[:12]


def search_artist_info(
    artist_name: str,
    *,
    use_deezer: bool = True,
    use_wikipedia: bool = True,
) -> list[ArtistInfoCandidate]:
    """Query enabled online providers for an artist's official portrait & Portuguese biography."""
    deezer_hits = _search_deezer_artists(artist_name) if use_deezer else []
    wiki_hit = _search_wikipedia_artist_bio(artist_name) if use_wikipedia else None

    results: list[ArtistInfoCandidate] = []
    if deezer_hits and wiki_hit is not None:
        top = deezer_hits[0]
        results.append(
            ArtistInfoCandidate(
                source=_("Deezer + Wikipedia"),
                name=top.name,
                photo_url=top.photo_url or wiki_hit.photo_url,
                bio=wiki_hit.bio,
                fans=top.fans,
                score=top.score + 0.25,
            )
        )
        for extra in deezer_hits[1:4]:
            results.append(extra)
    elif deezer_hits:
        results.extend(deezer_hits[:5])
    elif wiki_hit is not None:
        results.append(wiki_hit)

    return results
