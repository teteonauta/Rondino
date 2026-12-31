"""Unified Home view ('Início'): greeting, KPIs, editorial picks, mixes, rankings & genres."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
import hashlib
import heapq
import os
import pwd
import random

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("GObject", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from rondino.artwork import (
    get_placeholder_texture,
    load_item_cover_async,
    load_square_image_async,
)
from rondino.cover_generator import get_playlist_cover_manager
from rondino.i18n import _, n_
from rondino.library import LibraryManager
from rondino.models import Album, Playlist, Track, format_duration
from rondino.player import PlayerController
from rondino.widgets.context_menu import popup_context_menu
from rondino.widgets.home_cards import (
    _CompactTrackColumn,
    _CompactTrackRow,
    _FeaturedPosterCard,
    _HomeShelf,
)
from rondino.widgets.songs_view import SongsTable
from rondino.widgets.track_menu import (
    TrackContextMenuController,
    confirm_remove_tracks_dialog,
)


@dataclass
class PersonalizedMix:
    """Dynamically generated editorial playlist tailored to the user's local library."""

    mix_id: str
    title: str
    eyebrow: str
    subtitle: str
    description: str
    style_id: str
    tracks: list[Track]

    def to_virtual_playlist(self) -> Playlist:
        return Playlist(
            playlist_id=self.mix_id,
            name=self.title,
            description=self.description,
            cover_id=self.style_id,
            tracks=list(self.tracks),
        )


def _get_user_first_name() -> str:
    """Resolve the Linux system user's first name cleanly."""
    candidates: list[str] = []
    try:
        real = GLib.get_real_name()
        if real and real != "Unknown":
            candidates.append(real)
    except Exception:
        pass
    try:
        gecos = pwd.getpwuid(os.getuid()).pw_gecos.split(",", 1)[0].strip()
        if gecos:
            candidates.append(gecos)
    except Exception:
        pass
    try:
        uname = GLib.get_user_name()
        if uname:
            candidates.append(uname)
    except Exception:
        pass

    for raw in candidates:
        parts = [p for p in raw.replace("_", " ").replace(".", " ").split() if p]
        if parts:
            first = parts[0]
            return first[0].upper() + first[1:] if first.islower() else first
    return ""


def _build_time_greeting() -> str:
    """Return a warm time-of-day greeting with the user's first name."""
    hour = datetime.now().hour
    first_name = _get_user_first_name()
    if 5 <= hour < 12:
        return _("Good morning, {name}").format(name=first_name) if first_name else _("Good morning")
    if 12 <= hour < 18:
        return _("Good afternoon, {name}").format(name=first_name) if first_name else _("Good afternoon")
    return _("Good evening, {name}").format(name=first_name) if first_name else _("Good evening")


def _format_total_time(seconds: int) -> str:
    total = max(0, int(seconds))
    hours = total // 3600
    mins = (total % 3600) // 60
    if hours > 0:
        return _("{hours} h {mins} min").format(hours=hours, mins=mins)
    if mins > 0:
        return _("{mins} min").format(mins=mins)
    return _("{secs} s").format(secs=total)


def _primary_genre_token(raw: str) -> str:
    """Extract the first short genre token for compact editorial mix titles."""
    if not raw or not raw.strip():
        return ""
    for chunk in raw.replace("/", ";").replace(",", ";").split(";"):
        clean = chunk.strip()
        if clean:
            return clean
    return ""


def _build_home_analytics(tracks: list[Track], albums: list[Album]) -> dict[str, object]:
    """Single-pass O(N) extraction of all Home KPIs, mixes, rankings & genre stats.

    Reading each Track's GObject.Property at most once keeps 20,000-track rebuilds ~4x faster.
    """
    total_plays = 0
    total_listened_secs = 0
    total_lib_secs = 0
    lossless_count = 0
    hires_count = 0
    fav_count = 0

    genre_tracks: dict[str, list[Track]] = defaultdict(list)
    genre_album_ids: dict[str, set[str]] = defaultdict(set)
    genre_plays: dict[str, int] = defaultdict(int)
    genre_mix_score: dict[str, int] = defaultdict(int)

    artist_plays: dict[str, int] = defaultdict(int)
    artist_secs: dict[str, int] = defaultdict(int)
    album_plays: dict[str, int] = defaultdict(int)

    # Small bounded min-heaps: store (score_tuple, tie_idx, track)
    top_played_heap: list[tuple[tuple[int, int, int], int, Track]] = []
    essentials_heap: list[tuple[tuple[int, int, int, int], int, Track]] = []
    featured_heap: list[tuple[tuple[int, int, int, int, int], int, Track]] = []
    lossless_heap: list[tuple[tuple[int, int, int, int], int, Track]] = []
    recent_tracks_heap: list[tuple[int, int, Track]] = []
    no_skip_heap: list[tuple[tuple[int, int, int, int], int, Track]] = []
    classic_heap: list[tuple[tuple[int, int, int], int, Track]] = []
    long_tracks_heap: list[tuple[tuple[int, int, int], int, Track]] = []
    quiet_pool: list[Track] = []
    least_played_heap: list[tuple[tuple[int, int], int, Track]] = []  # negated for nsmallest
    tracks_by_artist: dict[str, list[Track]] = defaultdict(list)

    for idx, t in enumerate(tracks):
        pc = t.play_count
        rat = t.rating
        fav = 1 if t.is_favorite else 0
        sk = t.skip_count
        dur = t.duration
        if dur < 0:
            dur = 0
        yr = t.year
        ao = t.added_order
        lpa = t.last_played_at
        aid = t.album_id
        art = t.artist
        raw_g = t.genre
        g = raw_g.strip() if raw_g else ""
        is_ll = t.is_lossless

        total_lib_secs += dur
        fav_count += fav

        if art:
            tracks_by_artist[art].append(t)

        if pc > 0:
            total_plays += pc
            total_listened_secs += pc * dur
            if art:
                artist_plays[art] += pc
                artist_secs[art] += pc * dur
            if aid:
                album_plays[aid] += pc
            key_played = (pc, rat, lpa)
            if len(top_played_heap) < 25:
                heapq.heappush(top_played_heap, (key_played, -idx, t))
            elif key_played > top_played_heap[0][0]:
                heapq.heapreplace(top_played_heap, (key_played, -idx, t))

        if pc <= 1 and sk <= 2:
            quiet_pool.append(t)
        elif len(quiet_pool) < 8:
            neg_key = (-pc, -lpa)
            if len(least_played_heap) < 40:
                heapq.heappush(least_played_heap, (neg_key, -idx, t))
            elif neg_key > least_played_heap[0][0]:
                heapq.heapreplace(least_played_heap, (neg_key, -idx, t))

        aff = fav * 3 + rat
        key_ess = (aff, pc, -sk, ao)
        if len(essentials_heap) < 25:
            heapq.heappush(essentials_heap, (key_ess, -idx, t))
        elif key_ess > essentials_heap[0][0]:
            heapq.heapreplace(essentials_heap, (key_ess, -idx, t))

        key_feat = (1 if pc > 0 else 0, pc, fav, rat, ao)
        if len(featured_heap) < 80:
            heapq.heappush(featured_heap, (key_feat, -idx, t))
        elif key_feat > featured_heap[0][0]:
            heapq.heapreplace(featured_heap, (key_feat, -idx, t))

        if len(recent_tracks_heap) < 60:
            heapq.heappush(recent_tracks_heap, (ao, -idx, t))
        elif ao > recent_tracks_heap[0][0]:
            heapq.heapreplace(recent_tracks_heap, (ao, -idx, t))

        if sk == 0:
            key_ns = (pc, fav, rat, ao)
            if len(no_skip_heap) < 30:
                heapq.heappush(no_skip_heap, (key_ns, -idx, t))
            elif key_ns > no_skip_heap[0][0]:
                heapq.heapreplace(no_skip_heap, (key_ns, -idx, t))

        if 1900 <= yr <= 2100:
            key_cl = (-yr, pc, rat)
            if len(classic_heap) < 50:
                heapq.heappush(classic_heap, (key_cl, -idx, t))
            elif key_cl > classic_heap[0][0]:
                heapq.heapreplace(classic_heap, (key_cl, -idx, t))

        if dur >= 210:
            key_lg = (dur, pc, fav)
            if len(long_tracks_heap) < 50:
                heapq.heappush(long_tracks_heap, (key_lg, -idx, t))
            elif key_lg > long_tracks_heap[0][0]:
                heapq.heapreplace(long_tracks_heap, (key_lg, -idx, t))

        if is_ll:
            lossless_count += 1
            bd = t.bit_depth
            sr = t.sample_rate
            is_hr = 1 if (bd > 16 or sr > 48000) else 0
            hires_count += is_hr
            key_ll = (is_hr, bd, sr, pc)
            if len(lossless_heap) < 25:
                heapq.heappush(lossless_heap, (key_ll, -idx, t))
            elif key_ll > lossless_heap[0][0]:
                heapq.heapreplace(lossless_heap, (key_ll, -idx, t))

        if g:
            genre_tracks[g].append(t)
            if aid:
                genre_album_ids[g].add(aid)
            if pc > 0:
                genre_plays[g] += pc
            genre_mix_score[g] += max(1, pc * 3 + fav * 2 + rat)

    top_played_heap.sort(reverse=True)
    essentials_heap.sort(reverse=True)
    featured_heap.sort(reverse=True)
    lossless_heap.sort(reverse=True)
    recent_tracks_heap.sort(reverse=True)
    no_skip_heap.sort(reverse=True)
    classic_heap.sort(reverse=True)
    long_tracks_heap.sort(reverse=True)

    # Albums single pass: artists count, first album per artist, top played albums & recent added
    artist_first_album: dict[str, Album] = {}
    alb_played_list: list[tuple[int, int, Album]] = []
    recent_added_heap: list[tuple[int, int, Album]] = []
    for a_idx, alb in enumerate(albums):
        art = alb.artist
        if art and art not in artist_first_album:
            artist_first_album[art] = alb
        ao = alb.added_order
        if len(recent_added_heap) < 12:
            heapq.heappush(recent_added_heap, (ao, -a_idx, alb))
        elif ao > recent_added_heap[0][0]:
            heapq.heapreplace(recent_added_heap, (ao, -a_idx, alb))
        ap = album_plays.get(alb.album_id, 0)
        if ap > 0:
            alb_played_list.append((ap, ao, alb))

    recent_added_heap.sort(reverse=True)
    top_albums = heapq.nlargest(10, alb_played_list, key=lambda item: (item[0], item[1]))
    top_artists = heapq.nlargest(
        10,
        artist_plays.items(),
        key=lambda kv: (kv[1], -ord(kv[0][0]) if kv[0] else 0),
    )

    def _diverse_pick(candidates: list[Track], limit: int = 25, max_per_artist: int = 2) -> list[Track]:
        picked: list[Track] = []
        counts: dict[str, int] = defaultdict(int)
        for trk in candidates:
            a = trk.artist
            if counts[a] >= max_per_artist and len(candidates) > limit:
                continue
            picked.append(trk)
            counts[a] += 1
            if len(picked) >= limit:
                break
        return picked if len(picked) >= min(4, len(candidates)) else candidates[:limit]

    # Assemble up to 10 curated Personalized Mixes from the single-pass results
    mixes: list[PersonalizedMix] = []
    day_seed = datetime.now().strftime("%Y-%m-%d")

    # 1. Heavy Rotation (Most Played Tracks)
    if top_played_heap:
        top_played = [item[2] for item in top_played_heap]
        n = len(top_played)
        mixes.append(
            PersonalizedMix(
                mix_id="home-mix-em-alta",
                title=_("Heavy Rotation"),
                eyebrow=_("MOST PLAYED"),
                subtitle=n_("{count} top track", "{count} top tracks", n).format(count=n),
                description=_("Your most played tracks, ranked by play count."),
                style_id="style-aurora",
                tracks=top_played,
            )
        )

    # 2. Essentials
    if essentials_heap:
        high_affinity = [item[2] for item in essentials_heap]
        n = len(high_affinity)
        mixes.append(
            PersonalizedMix(
                mix_id="home-mix-essenciais",
                title=_("Essentials"),
                eyebrow=_("YOUR FAVORITES"),
                subtitle=n_(
                    "Favorites & top-rated • {count} track",
                    "Favorites & top-rated • {count} tracks",
                    n,
                ).format(count=n),
                description=_("Your favorite and highest-rated tracks in one place."),
                style_id="style-radial",
                tracks=high_affinity,
            )
        )

    # 3. Rediscover (daily rediscovery)
    reouvir_src = quiet_pool if len(quiet_pool) >= 8 else [item[2] for item in least_played_heap]
    if reouvir_src:
        rng = random.Random(
            int(hashlib.sha256(f"reouvir-{day_seed}".encode("utf-8")).hexdigest()[:12], 16)
        )
        pool = rng.sample(reouvir_src, min(len(reouvir_src), 80))
        chosen_redisc = _diverse_pick(pool, limit=20, max_per_artist=2)
        if chosen_redisc:
            n = len(chosen_redisc)
            mixes.append(
                PersonalizedMix(
                    mix_id="home-mix-reouvir",
                    title=_("Rediscover"),
                    eyebrow=_("DAILY MIX"),
                    subtitle=n_("{count} track to revisit", "{count} tracks to revisit", n).format(
                        count=n
                    ),
                    description=_("Tracks from your library you haven't played in a while."),
                    style_id="style-prism",
                    tracks=chosen_redisc,
                )
            )

    # Ranked genres for Genre Mix #1 & #2
    ranked_genres = sorted(
        genre_mix_score.keys(),
        key=lambda g: (genre_mix_score[g], len(genre_tracks[g])),
        reverse=True,
    )
    used_short_genres: set[str] = set()

    # 4. Genre Mix #1
    for gname in ranked_genres:
        short_name = _primary_genre_token(gname) or gname
        if short_name.casefold() in used_short_genres:
            continue
        g_list = heapq.nlargest(
            25,
            genre_tracks[gname],
            key=lambda t: (t.play_count, t.rating, t.added_order),
        )
        if len(g_list) >= 3:
            used_short_genres.add(short_name.casefold())
            n = len(g_list)
            mixes.append(
                PersonalizedMix(
                    mix_id=f"home-mix-genre-{gname.casefold()}",
                    title=_("{genre} Mix").format(genre=short_name),
                    eyebrow=_("TOP GENRE"),
                    subtitle=n_(
                        "Best of {genre} • {count} track",
                        "Best of {genre} • {count} tracks",
                        n,
                    ).format(genre=short_name, count=n),
                    description=_("Top {genre} tracks from your library.").format(genre=gname),
                    style_id="style-horizon",
                    tracks=g_list,
                )
            )
            break

    # 5. New Additions (recently added)
    if recent_tracks_heap:
        recent_pick = _diverse_pick([item[2] for item in recent_tracks_heap], limit=25, max_per_artist=2)
        if len(recent_pick) >= 3:
            n = len(recent_pick)
            mixes.append(
                PersonalizedMix(
                    mix_id="home-mix-novidades",
                    title=_("New Additions"),
                    eyebrow=_("JUST ADDED"),
                    subtitle=n_(
                        "Latest additions • {count} track",
                        "Latest additions • {count} tracks",
                        n,
                    ).format(count=n),
                    description=_("The newest tracks added to your library."),
                    style_id="style-aurora",
                    tracks=recent_pick,
                )
            )

    # 6. Top Artists
    top_artist_names = [a for a, _p in top_artists[:5]]
    if not top_artist_names:
        top_artist_names = [
            a for a, _ts in heapq.nlargest(5, tracks_by_artist.items(), key=lambda kv: len(kv[1]))
        ]
    if top_artist_names:
        ta_tracks: list[Track] = []
        for aname in top_artist_names:
            atrks = heapq.nlargest(
                5,
                tracks_by_artist.get(aname, []),
                key=lambda t: (t.play_count, t.rating, t.added_order),
            )
            ta_tracks.extend(atrks)
        if len(ta_tracks) >= 3:
            preview_names = ", ".join(top_artist_names[:2])
            if len(top_artist_names) > 2:
                preview_names = _("{artists} and more").format(artists=preview_names)
            shown_tracks = ta_tracks[:25]
            n = len(shown_tracks)
            mixes.append(
                PersonalizedMix(
                    mix_id="home-mix-top-artistas",
                    title=_("Top Artists"),
                    eyebrow=_("YOUR HIGHLIGHTS"),
                    subtitle=n_(
                        "{artists} • {count} track",
                        "{artists} • {count} tracks",
                        n,
                    ).format(artists=preview_names, count=n),
                    description=_("Top tracks from the artists you listen to most."),
                    style_id="style-radial",
                    tracks=shown_tracks,
                )
            )

    # 7. No Skips
    if no_skip_heap:
        ns_pick = _diverse_pick([item[2] for item in no_skip_heap], limit=25, max_per_artist=2)
        if len(ns_pick) >= 3:
            n = len(ns_pick)
            mixes.append(
                PersonalizedMix(
                    mix_id="home-mix-sem-pulos",
                    title=_("No Skips"),
                    eyebrow=_("ALL KEEPERS"),
                    subtitle=n_("Zero skips • {count} track", "Zero skips • {count} tracks", n).format(
                        count=n
                    ),
                    description=_("Tracks you always play from start to finish."),
                    style_id="style-prism",
                    tracks=ns_pick,
                )
            )

    # 8. Genre Mix #2
    for gname in ranked_genres:
        short_name = _primary_genre_token(gname) or gname
        if short_name.casefold() in used_short_genres:
            continue
        g_list = heapq.nlargest(
            25,
            genre_tracks[gname],
            key=lambda t: (t.play_count, t.rating, t.added_order),
        )
        if len(g_list) >= 2:
            used_short_genres.add(short_name.casefold())
            n = len(g_list)
            mixes.append(
                PersonalizedMix(
                    mix_id=f"home-mix-genre2-{gname.casefold()}",
                    title=_("{genre} Mix").format(genre=short_name),
                    eyebrow=_("TRENDING GENRE"),
                    subtitle=n_(
                        "{genre} picks • {count} track",
                        "{genre} picks • {count} tracks",
                        n,
                    ).format(genre=short_name, count=n),
                    description=_("More {genre} tracks from your library.").format(genre=gname),
                    style_id="style-horizon",
                    tracks=g_list,
                )
            )
            break

    # 9. Time Machine (oldest releases in library)
    if classic_heap:
        classic_pick = _diverse_pick([item[2] for item in classic_heap], limit=25, max_per_artist=2)
        if len(classic_pick) >= 3:
            oldest_yr = min(t.year for t in classic_pick if t.year > 0)
            n = len(classic_pick)
            mixes.append(
                PersonalizedMix(
                    mix_id="home-mix-tunel-tempo",
                    title=_("Time Machine"),
                    eyebrow=_("LIBRARY CLASSICS"),
                    subtitle=n_(
                        "Since {year} • {count} track",
                        "Since {year} • {count} tracks",
                        n,
                    ).format(year=oldest_yr, count=n),
                    description=_("The oldest releases in your library."),
                    style_id="style-horizon",
                    tracks=classic_pick,
                )
            )

    # 10. Pure Sound (Lossless / Hi-Res) — when available
    if lossless_heap:
        lossless_tracks = [item[2] for item in lossless_heap]
        n = len(lossless_tracks)
        mixes.append(
            PersonalizedMix(
                mix_id="home-mix-som-puro",
                title=_("Pure Sound"),
                eyebrow=_("HIGH FIDELITY"),
                subtitle=n_(
                    "Lossless & Hi-Res • {count} track",
                    "Lossless & Hi-Res • {count} tracks",
                    n,
                ).format(count=n),
                description=_("Your lossless and Hi-Res recordings (FLAC, ALAC, WAV)."),
                style_id="style-aurora",
                tracks=lossless_tracks,
            )
        )

    # 11. Late Night (longer tracks, fills up to 10 mixes)
    if len(mixes) < 10 and long_tracks_heap:
        long_pick = _diverse_pick([item[2] for item in long_tracks_heap], limit=20, max_per_artist=2)
        if len(long_pick) >= 3:
            n = len(long_pick)
            mixes.append(
                PersonalizedMix(
                    mix_id="home-mix-noite-adentro",
                    title=_("Late Night"),
                    eyebrow=_("DEEP LISTENING"),
                    subtitle=n_(
                        "Extended tracks • {count} track",
                        "Extended tracks • {count} tracks",
                        n,
                    ).format(count=n),
                    description=_("Longer tracks for unhurried listening."),
                    style_id="style-radial",
                    tracks=long_pick,
                )
            )

    # 12. Daily Discovery Mix (fills up to 10 mixes when needed)
    if len(mixes) < 10 and len(tracks) >= 4:
        rng2 = random.Random(
            int(hashlib.sha256(f"descoberta-{day_seed}".encode("utf-8")).hexdigest()[:12], 16)
        )
        sample_all = rng2.sample(tracks, min(len(tracks), 80))
        disc_pick = _diverse_pick(sample_all, limit=25, max_per_artist=1)
        if disc_pick:
            n = len(disc_pick)
            mixes.append(
                PersonalizedMix(
                    mix_id="home-mix-descoberta",
                    title=_("Discovery"),
                    eyebrow=_("VARIETY MIX"),
                    subtitle=n_(
                        "A bit of everything • {count} track",
                        "A bit of everything • {count} tracks",
                        n,
                    ).format(count=n),
                    description=_("A daily mix of artists across your library."),
                    style_id="style-prism",
                    tracks=disc_pick,
                )
            )

    mixes = mixes[:10]

    return {
        "total_plays": total_plays,
        "total_listened_secs": total_listened_secs,
        "total_lib_secs": total_lib_secs,
        "lossless_count": lossless_count,
        "hires_count": hires_count,
        "fav_count": fav_count,
        "artist_count": len(artist_first_album),
        "artist_first_album": artist_first_album,
        "artist_secs": artist_secs,
        "top_artists": top_artists,
        "top_albums": [(ap, alb) for ap, _ao, alb in top_albums],
        "recent_added_albums": [alb for _ao, _i, alb in recent_added_heap],
        "featured_candidates": [item[2] for item in featured_heap],
        "genre_tracks": genre_tracks,
        "genre_album_ids": genre_album_ids,
        "genre_plays": genre_plays,
        "mixes": mixes,
    }


def build_personalized_mixes(library: LibraryManager) -> list[PersonalizedMix]:
    """Generate curated personalized mixes from listening history and library metadata."""
    tracks = list(library.tracks)
    if not tracks:
        return []
    analytics = _build_home_analytics(tracks, list(library.albums))
    return analytics["mixes"]  # type: ignore[return-value]


class _KpiCard(Gtk.Box):
    """Compact Libadwaita bento metric card."""

    def __init__(
        self,
        icon_name: str,
        label: str,
        value: str,
        detail: str,
        on_click=None,
    ) -> None:
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            hexpand=True,
            valign=Gtk.Align.FILL,
        )
        self.add_css_class("card")
        self.add_css_class("retro-kpi-card")
        if value:
            self.set_tooltip_text(f"{label}: {value} — {detail}")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        ico = Gtk.Image.new_from_icon_name(icon_name)
        ico.set_pixel_size(15)
        ico.add_css_class("dim-label")
        lbl = Gtk.Label(
            label=label.upper(),
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
            hexpand=True,
        )
        lbl.add_css_class("retro-kpi-eyebrow")
        top.append(ico)
        top.append(lbl)

        val_lbl = Gtk.Label(
            label=value,
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
        )
        val_lbl.add_css_class("title-2")
        val_lbl.add_css_class("numeric")

        det_lbl = Gtk.Label(
            label=detail,
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
        )
        det_lbl.add_css_class("caption")
        det_lbl.add_css_class("dim-label")

        self.append(top)
        self.append(val_lbl)
        self.append(det_lbl)

        if on_click is not None:
            click = Gtk.GestureClick.new()
            click.set_button(Gdk.BUTTON_PRIMARY)
            click.connect("released", lambda _g, _n, _x, _y: on_click())
            self.add_controller(click)


class _GenreBentoCard(Gtk.Box):
    """Side-by-side bento card for 'Seus Gêneros' matching the top KPI bento aesthetic."""

    def __init__(
        self,
        rank: int,
        genre_name: str,
        count: int,
        track_count: int,
        album_count: int,
        fraction: float,
        pct: float,
        by_plays: bool,
        on_open,
        on_right_click=None,
    ) -> None:
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
            halign=Gtk.Align.START,
            valign=Gtk.Align.FILL,
            hexpand=False,
        )
        self.set_size_request(218, -1)
        self.search_text = genre_name.casefold()
        self.add_css_class("card")
        self.add_css_class("retro-genre-bento-card")
        if rank == 1:
            self.add_css_class("is-top-rank")
        self.set_tooltip_text(genre_name)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, valign=Gtk.Align.CENTER)
        ico = Gtk.Image.new_from_icon_name("rondino-genre-symbolic")
        ico.set_pixel_size(14)
        ico.add_css_class("dim-label")

        eyebrow_text = f"#{rank} • {pct:.0f}%" if pct > 0.0 else f"#{rank}"
        eyebrow = Gtk.Label(
            label=eyebrow_text,
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
            hexpand=True,
        )
        eyebrow.add_css_class("retro-kpi-eyebrow")
        eyebrow.add_css_class("numeric")
        top.append(ico)
        top.append(eyebrow)

        name_lbl = Gtk.Label(
            label=genre_name,
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
        )
        name_lbl.add_css_class("retro-genre-bento-title")

        bar = Gtk.ProgressBar(fraction=max(0.05, min(1.0, fraction)), hexpand=True)
        bar.add_css_class("retro-genre-bar")

        trk_txt = n_("{count} track", "{count} tracks", track_count).format(count=track_count)
        if by_plays and count > 0:
            play_txt = n_("{count} play", "{count} plays", count).format(count=count)
            detail_text = f"{play_txt} • {trk_txt}"
        else:
            alb_txt = n_("{count} album", "{count} albums", album_count).format(count=album_count)
            detail_text = f"{trk_txt} • {alb_txt}"

        det_lbl = Gtk.Label(
            label=detail_text,
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
        )
        det_lbl.add_css_class("caption")
        det_lbl.add_css_class("dim-label")
        det_lbl.add_css_class("numeric")

        self.append(top)
        self.append(name_lbl)
        self.append(bar)
        self.append(det_lbl)

        click = Gtk.GestureClick.new()
        click.set_button(Gdk.BUTTON_PRIMARY)
        click.connect("released", lambda _g, _n, _x, _y: on_open(genre_name))
        self.add_controller(click)

        if on_right_click is not None:
            rclick = Gtk.GestureClick.new()
            rclick.set_button(Gdk.BUTTON_SECONDARY)
            rclick.connect("pressed", lambda _g, _n, x, y: on_right_click(self, x, y))
            self.add_controller(rclick)


class _MixCard(Gtk.Box):
    """Editorial card for a personalized mix with cover art, hover Play/Shuffle & open detail."""

    COVER_SIZE = 180

    def __init__(
        self,
        mix: PersonalizedMix,
        on_open,
        on_play,
        on_shuffle,
    ) -> None:
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=3,
            halign=Gtk.Align.START,
            valign=Gtk.Align.START,
            hexpand=False,
            vexpand=False,
        )
        self.mix = mix
        self.search_text = f"{mix.title} {mix.eyebrow} {mix.subtitle} {mix.description}".casefold()
        self.add_css_class("album-card")
        self.add_css_class("retro-mix-card")

        overlay = Gtk.Overlay(halign=Gtk.Align.START, valign=Gtk.Align.START)

        frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        frame.add_css_class("album-cover-frame")
        frame.set_size_request(self.COVER_SIZE, self.COVER_SIZE)
        self._img = Gtk.Image(pixel_size=self.COVER_SIZE)
        frame.append(self._img)
        overlay.set_child(frame)

        btn_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=6,
            halign=Gtk.Align.END,
            valign=Gtk.Align.END,
            margin_end=8,
            margin_bottom=8,
        )
        shuf_btn = Gtk.Button(
            icon_name="media-playlist-shuffle-symbolic",
            tooltip_text=_("Shuffle {title}").format(title=mix.title),
        )
        shuf_btn.add_css_class("home-card-overlay-btn")
        shuf_btn.connect("clicked", lambda _b: on_shuffle(mix))
        btn_row.append(shuf_btn)

        play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text=_("Play {title}").format(title=mix.title),
        )
        play_btn.add_css_class("home-card-overlay-btn")
        play_btn.connect("clicked", lambda _b: on_play(mix))
        btn_row.append(play_btn)
        overlay.add_overlay(btn_row)

        click = Gtk.GestureClick.new()
        click.connect("released", lambda _g, _n, _x, _y: on_open(mix))
        frame.add_controller(click)
        self.append(overlay)

        clamp = Adw.Clamp(
            maximum_size=self.COVER_SIZE,
            tightening_threshold=self.COVER_SIZE,
            halign=Gtk.Align.START,
        )
        text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        eyebrow = Gtk.Label(
            label=mix.eyebrow,
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
            margin_top=6,
        )
        eyebrow.add_css_class("retro-mix-eyebrow")

        title_lbl = Gtk.Label(
            label=mix.title,
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
        )
        title_lbl.add_css_class("retro-mix-title")

        sub_lbl = Gtk.Label(
            label=mix.subtitle,
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
        )
        sub_lbl.add_css_class("album-card-artist")

        text_col.append(eyebrow)
        text_col.append(title_lbl)
        text_col.append(sub_lbl)
        tclick = Gtk.GestureClick.new()
        tclick.connect("released", lambda _g, _n, _x, _y: on_open(mix))
        text_col.add_controller(tclick)
        clamp.set_child(text_col)
        self.append(clamp)

        vpl = mix.to_virtual_playlist()
        get_playlist_cover_manager().load_texture_async(
            vpl,
            size=self.COVER_SIZE * 2,
            on_ready=lambda tex: self._img.set_from_paintable(tex),
        )


class _RankedArtistCard(Gtk.Overlay):
    """Podium-style circular artist card with corner rank pill, visually centered photo, and play count."""

    def __init__(
        self,
        rank: int,
        artist_name: str,
        plays: int,
        seconds: int,
        library: LibraryManager,
        fallback_album: Album | None,
        on_open,
        on_play,
    ) -> None:
        super().__init__(
            halign=Gtk.Align.START,
            valign=Gtk.Align.START,
            overflow=Gtk.Overflow.HIDDEN,
        )
        self.set_size_request(156, -1)
        self.search_text = artist_name.casefold()
        self.add_css_class("card")
        self.add_css_class("retro-artist-card")
        if rank == 1:
            self.add_css_class("is-top-rank")

        content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            halign=Gtk.Align.FILL,
            valign=Gtk.Align.CENTER,
            margin_top=18,
            margin_bottom=14,
            margin_start=12,
            margin_end=12,
        )

        avatar_frame = Gtk.Box(
            overflow=Gtk.Overflow.HIDDEN,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        avatar_frame.add_css_class("artist-avatar")
        avatar_frame.set_size_request(94, 94)
        img = Gtk.Image(pixel_size=94)
        avatar_frame.append(img)
        content.append(avatar_frame)

        profile = library.get_artist_profile(artist_name)
        photo_path = profile["photo_path"]
        if photo_path:
            hit = load_square_image_async(
                photo_path,
                size=188,
                on_ready=lambda tex: img.set_from_paintable(tex) if tex is not None else None,
            )
            img.set_from_paintable(hit if hit is not None else get_placeholder_texture())
        elif fallback_album is not None:
            img.set_from_paintable(
                load_item_cover_async(
                    fallback_album,
                    size=188,
                    on_ready=lambda tex: img.set_from_paintable(tex),
                )
            )
        else:
            img.set_from_paintable(get_placeholder_texture())

        clamp = Adw.Clamp(maximum_size=132, tightening_threshold=132, halign=Gtk.Align.CENTER)
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, halign=Gtk.Align.CENTER)
        name_lbl = Gtk.Label(
            label=artist_name,
            xalign=0.5,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
        )
        name_lbl.add_css_class("heading")

        sub_lbl = Gtk.Label(
            label=f"{plays}× • {_format_total_time(seconds)}",
            xalign=0.5,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
        )
        sub_lbl.add_css_class("caption")
        sub_lbl.add_css_class("dim-label")
        sub_lbl.add_css_class("numeric")

        info.append(name_lbl)
        info.append(sub_lbl)
        clamp.set_child(info)
        content.append(clamp)

        self.set_child(content)

        # Corner rank badge (top-left) & hover play button (top-right) so avatar stays visually centered!
        rank_lbl = Gtk.Label(
            label=f"#{rank}",
            halign=Gtk.Align.START,
            valign=Gtk.Align.START,
            margin_top=10,
            margin_start=10,
            can_target=False,
        )
        rank_lbl.add_css_class("retro-rank-pill")
        if rank == 1:
            rank_lbl.add_css_class("gold")
        self.add_overlay(rank_lbl)

        play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text=_("Play {title}").format(title=artist_name),
            halign=Gtk.Align.END,
            valign=Gtk.Align.START,
            margin_top=8,
            margin_end=8,
        )
        play_btn.add_css_class("flat")
        play_btn.add_css_class("circular")
        play_btn.add_css_class("retro-artist-play-btn")
        play_btn.connect("clicked", lambda _b: on_play(artist_name))
        self.add_overlay(play_btn)

        click = Gtk.GestureClick.new()
        click.connect("released", lambda _g, _n, _x, _y: on_open(artist_name))
        avatar_frame.add_controller(click)
        info_click = Gtk.GestureClick.new()
        info_click.connect("released", lambda _g, _n, _x, _y: on_open(artist_name))
        info.add_controller(info_click)


class _RankedAlbumCard(Gtk.Box):
    """Square album card with crisp rank badge, hover Play/Shuffle & context menu."""

    COVER_SIZE = 160

    def __init__(
        self,
        rank: int,
        album: Album,
        plays: int,
        on_open,
        on_play,
        on_shuffle,
        on_right_click=None,
    ) -> None:
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=2,
            halign=Gtk.Align.START,
            valign=Gtk.Align.START,
        )
        self.search_text = f"{album.title} {album.artist}".casefold()
        self.add_css_class("album-card")

        overlay = Gtk.Overlay(halign=Gtk.Align.START, valign=Gtk.Align.START)
        frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN)
        frame.add_css_class("album-cover-frame")
        frame.set_size_request(self.COVER_SIZE, self.COVER_SIZE)
        img = Gtk.Image(pixel_size=self.COVER_SIZE)
        img.set_from_paintable(
            load_item_cover_async(
                album,
                size=self.COVER_SIZE * 2,
                on_ready=lambda tex: img.set_from_paintable(tex),
            )
        )
        frame.append(img)
        overlay.set_child(frame)

        rank_badge = Gtk.Label(
            label=f"#{rank}",
            halign=Gtk.Align.START,
            valign=Gtk.Align.START,
            margin_start=8,
            margin_top=8,
        )
        rank_badge.add_css_class("retro-rank-overlay")
        if rank == 1:
            rank_badge.add_css_class("gold")
        overlay.add_overlay(rank_badge)

        btn_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=6,
            halign=Gtk.Align.END,
            valign=Gtk.Align.END,
            margin_end=8,
            margin_bottom=8,
        )
        shuf_btn = Gtk.Button(
            icon_name="media-playlist-shuffle-symbolic",
            tooltip_text=_("Shuffle {title}").format(title=album.title),
        )
        shuf_btn.add_css_class("home-card-overlay-btn")
        shuf_btn.connect("clicked", lambda _b: on_shuffle(album))
        btn_row.append(shuf_btn)

        play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text=_("Play {title}").format(title=album.title),
        )
        play_btn.add_css_class("home-card-overlay-btn")
        play_btn.connect("clicked", lambda _b: on_play(album))
        btn_row.append(play_btn)
        overlay.add_overlay(btn_row)

        click = Gtk.GestureClick.new()
        click.connect("released", lambda _g, _n, _x, _y: on_open(album.album_id))
        frame.add_controller(click)
        self.append(overlay)

        clamp = Adw.Clamp(
            maximum_size=self.COVER_SIZE,
            tightening_threshold=self.COVER_SIZE,
            halign=Gtk.Align.START,
        )
        text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        t_lbl = Gtk.Label(
            label=album.title,
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
        )
        t_lbl.add_css_class("album-card-title")
        a_lbl = Gtk.Label(
            label=f"{album.artist} • {plays}×",
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
        )
        a_lbl.add_css_class("album-card-artist")
        text_col.append(t_lbl)
        text_col.append(a_lbl)
        tclick = Gtk.GestureClick.new()
        tclick.connect("released", lambda _g, _n, _x, _y: on_open(album.album_id))
        text_col.add_controller(tclick)
        clamp.set_child(text_col)
        self.append(clamp)

        if on_right_click is not None:
            rclick = Gtk.GestureClick.new()
            rclick.set_button(Gdk.BUTTON_SECONDARY)
            rclick.connect("pressed", lambda _g, _n, x, y: on_right_click(self, x, y))
            self.add_controller(rclick)


class HomeView(Adw.BreakpointBin):
    """Unified 'Início' page: greeting, KPI bento cards, editorial picks, mixes, rankings & genres."""

    __gsignals__ = {
        "navigate-album": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "navigate-playlist": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "navigate-artist": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "navigate-genre": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "navigate-view": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "detail-changed": (GObject.SignalFlags.RUN_FIRST, None, (bool, str)),
        "open-preferences": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "toast-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "create-playlist-with-track": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "create-playlist-with-tracks": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "edit-playlist": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "delete-playlist": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    def __init__(
        self,
        library: LibraryManager,
        player: PlayerController,
        zoom_level: str = "medium",
        show_track_covers: bool = True,
    ) -> None:
        super().__init__(width_request=260, height_request=180, vexpand=True, hexpand=True)
        self._library = library
        self._player = player
        self._mix_zoom_level = zoom_level
        self._show_track_covers = show_track_covers
        self._cover_manager = get_playlist_cover_manager()
        self._query = ""
        self._dirty = True
        self._refresh_idle_id = 0
        self._prewarm_timer_id = 0
        self._restore_scroll_idle_id = 0
        self._kpi_two_col = False
        self._kpi_grid: Gtk.Grid | None = None
        self._kpi_cards: list[_KpiCard] = []
        self._active_mix: PersonalizedMix | None = None
        self._shelves: list[tuple[_HomeShelf, Gtk.Separator | None]] = []
        self._playlist_cards: dict[str, list[_FeaturedPosterCard]] = defaultdict(list)
        self._ctx_album: Album | None = None
        self._ctx_playlist: Playlist | None = None
        self._ctx_genre: tuple[str, list[Track]] | None = None

        self._track_menu = TrackContextMenuController(
            owner=self,
            library=self._library,
            player=self._player,
            action_prefix="home-trk",
            show_album_nav=True,
            on_toast=lambda msg: self.emit("toast-requested", msg),
            on_create_playlist_with_track=lambda t: self.emit("create-playlist-with-track", t),
            on_navigate_album=lambda aid: self.emit("navigate-album", aid),
            on_navigate_artist=lambda art: self.emit("navigate-artist", art),
        )

        # Context menus for Albums, Playlists & Genres
        self._album_actions = Gio.SimpleActionGroup()
        for name, cb in (
            ("play", self._on_ctx_album_play),
            ("shuffle", self._on_ctx_album_shuffle),
            ("play-next", self._on_ctx_album_play_next),
            ("play-later", self._on_ctx_album_play_later),
            ("toggle-favorites", self._on_ctx_album_toggle_favorites),
            ("new-playlist", self._on_ctx_album_new_playlist),
            ("open", self._on_ctx_album_open),
            ("go-artist", self._on_ctx_album_artist),
            ("remove-library", self._on_ctx_album_remove_library),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self._album_actions.add_action(act)
        alb_to_pl = Gio.SimpleAction.new("to-playlist", GLib.VariantType.new("s"))
        alb_to_pl.connect("activate", self._on_ctx_album_to_playlist)
        self._album_actions.add_action(alb_to_pl)

        self._pl_actions = Gio.SimpleActionGroup()
        for name, cb in (
            ("play", self._on_ctx_pl_play),
            ("shuffle", self._on_ctx_pl_shuffle),
            ("play-next", self._on_ctx_pl_play_next),
            ("play-later", self._on_ctx_pl_play_later),
            ("open", self._on_ctx_pl_open),
            ("edit", self._on_ctx_pl_edit),
            ("delete", self._on_ctx_pl_delete),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self._pl_actions.add_action(act)

        self._genre_actions = Gio.SimpleActionGroup()
        for name, cb in (
            ("play", self._on_ctx_genre_play),
            ("shuffle", self._on_ctx_genre_shuffle),
            ("play-next", self._on_ctx_genre_play_next),
            ("play-later", self._on_ctx_genre_play_later),
            ("open", self._on_ctx_genre_open),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self._genre_actions.add_action(act)

        # Outer stack: overview ('content' / 'empty-library' / 'empty-search') vs 'mix-detail'
        self._stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT,
            transition_duration=180,
            hhomogeneous=False,
            vhomogeneous=False,
            vexpand=True,
            hexpand=True,
        )
        self.set_child(self._stack)

        # Page 1: Main Home overview
        content_col = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=0,
            hexpand=True,
            vexpand=False,
        )

        greeting_header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        greeting_header.add_css_class("home-greeting-header")
        self._greeting_lbl = Gtk.Label(
            label=_build_time_greeting(),
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
            width_chars=1,
        )
        self._greeting_lbl.add_css_class("title-1")
        greeting_header.append(self._greeting_lbl)
        content_col.append(greeting_header)

        self._sections_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=20,
            hexpand=True,
            vexpand=False,
        )
        self._sections_box.add_css_class("home-sections-container")
        content_col.append(self._sections_box)

        self._main_scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
        )
        self._main_scroll.set_child(content_col)
        main_vp = self._main_scroll.get_child()
        if isinstance(main_vp, Gtk.Viewport):
            main_vp.set_scroll_to_focus(False)
        self._stack.add_named(self._main_scroll, "content")

        # Page 2: Mix detail subpage
        self._detail_page = self._build_mix_detail_page()
        self._stack.add_named(self._detail_page, "mix-detail")

        # Empty library state
        empty_lib = Adw.StatusPage(
            icon_name="folder-music-symbolic",
            title=_("Your library is empty"),
            description=_(
                "Add music folders in Preferences to see your highlights and mixes here."
            ),
            vexpand=True,
        )
        open_prefs_btn = Gtk.Button(label=_("Open Preferences"), halign=Gtk.Align.CENTER)
        open_prefs_btn.add_css_class("pill")
        open_prefs_btn.add_css_class("suggested-action")
        open_prefs_btn.connect("clicked", lambda _b: self.emit("open-preferences"))
        empty_lib.set_child(open_prefs_btn)
        self._stack.add_named(empty_lib, "empty-library")

        # Empty search state
        empty_search = Adw.StatusPage(
            icon_name="edit-find-symbolic",
            title=_("No results in Home"),
            description=_("Try searching for another album, artist, genre, mix, or playlist."),
            vexpand=True,
        )
        self._stack.add_named(empty_search, "empty-search")

        self._stack.set_visible_child_name("content")

        bp_kpi = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 680sp"))
        bp_kpi.add_setter(self, "kpi-two-col", True)
        self.add_breakpoint(bp_kpi)

        self.connect("map", self._on_mapped)
        self.connect("unmap", lambda *_a: self.pause_animations())
        library.connect("library-reloaded", lambda *_a: self._schedule_refresh())
        library.connect("favorite-changed", lambda *_a: self._mark_deferred_dirty())
        library.connect("track-updated", lambda *_a: self._mark_deferred_dirty())
        library.connect("artist-updated", lambda *_a: self._schedule_refresh())
        library.connect("playlist-added", lambda *_a: self._schedule_refresh())
        library.connect("playlist-updated", self._on_playlist_updated_in_place)
        library.connect("playlist-removed", lambda *_a: self._schedule_refresh())
        library.connect("play-history-changed", lambda *_a: self._mark_deferred_dirty())
        self._cover_manager.connect("accent-changed", lambda *_a: self._schedule_refresh())

    # ------------------------------------------------------------------
    # Navigation State (Overview ↔ Personalized Mix Detail)
    # ------------------------------------------------------------------

    @GObject.Property(type=bool, default=False)
    def kpi_two_col(self) -> bool:
        return self._kpi_two_col

    @kpi_two_col.setter
    def kpi_two_col(self, value: bool) -> None:
        if self._kpi_two_col == value:
            return
        self._kpi_two_col = value
        self._relayout_kpi_grid()

    def _relayout_kpi_grid(self) -> None:
        if self._kpi_grid is None or not self._kpi_cards:
            return
        for card in self._kpi_cards:
            if card.get_parent() is self._kpi_grid:
                self._kpi_grid.remove(card)
        cols = 2 if self._kpi_two_col else 4
        for idx, card in enumerate(self._kpi_cards):
            self._kpi_grid.attach(card, idx % cols, idx // cols, 1, 1)

    @property
    def in_detail(self) -> bool:
        return (self._stack.get_visible_child_name() or "content") == "mix-detail"

    def set_mix_zoom_level(self, level: str) -> None:
        self._mix_zoom_level = level
        self._mix_table.set_zoom_level(level)

    def set_show_track_covers(self, show: bool) -> None:
        self._show_track_covers = show
        self._mix_table.set_show_covers(show)

    def show_overview(self) -> None:
        was_detail = self.in_detail
        self._active_mix = None
        if self._library.tracks:
            self._stack.set_visible_child_name("content")
            if self._query:
                self._apply_search_filter()
        else:
            self._stack.set_visible_child_name("empty-library")
        if was_detail:
            self.emit("detail-changed", False, "")

    def _build_mix_detail_page(self) -> Gtk.Widget:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)

        banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        banner.add_css_class("detail-banner")

        cover_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        cover_frame.add_css_class("detail-cover-frame")
        cover_frame.set_size_request(172, 172)
        self._mix_cover = Gtk.Image(pixel_size=172)
        cover_frame.append(self._mix_cover)
        banner.append(cover_frame)

        meta_col = Gtk.CenterBox(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.FILL)
        text_top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=2)

        self._mix_eyebrow = Gtk.Label(xalign=0.0)
        self._mix_eyebrow.add_css_class("retro-mix-eyebrow")

        self._mix_title = Gtk.Label(xalign=0.0, ellipsize=Pango.EllipsizeMode.END, width_chars=1)
        self._mix_title.add_css_class("detail-title")

        self._mix_desc = Gtk.Label(
            xalign=0.0,
            wrap=True,
            lines=2,
            ellipsize=Pango.EllipsizeMode.END,
        )
        self._mix_desc.add_css_class("detail-subtitle-muted")

        self._mix_meta = Gtk.Label(xalign=0.0, ellipsize=Pango.EllipsizeMode.END, width_chars=1)
        self._mix_meta.add_css_class("detail-meta")

        text_top.append(self._mix_eyebrow)
        text_top.append(self._mix_title)
        text_top.append(self._mix_desc)
        text_top.append(self._mix_meta)

        actions = Adw.WrapBox(child_spacing=8, line_spacing=6, halign=Gtk.Align.START, valign=Gtk.Align.END)

        shuf_btn = Gtk.Button(
            icon_name="media-playlist-shuffle-symbolic",
            tooltip_text=_("Shuffle"),
            valign=Gtk.Align.CENTER,
        )
        shuf_btn.add_css_class("circular")
        shuf_btn.add_css_class("banner-circle-btn")
        shuf_btn.connect("clicked", lambda _b: self._active_mix and self._play_mix(self._active_mix, shuffle=True))
        actions.append(shuf_btn)

        play_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        play_btn.add_css_class("pill")
        play_btn.add_css_class("suggested-action")
        play_btn.set_child(Adw.ButtonContent(icon_name="media-playback-start-symbolic", label=_("Play")))
        play_btn.connect("clicked", lambda _b: self._active_mix and self._play_mix(self._active_mix, shuffle=False))
        actions.append(play_btn)

        save_btn = Gtk.Button(
            icon_name="list-add-symbolic",
            tooltip_text=_("Save as Playlist"),
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        save_btn.add_css_class("circular")
        save_btn.add_css_class("banner-circle-btn")
        save_btn.connect("clicked", self._on_save_mix_as_playlist)
        actions.append(save_btn)

        meta_col.set_start_widget(text_top)
        meta_col.set_end_widget(actions)
        banner.append(meta_col)
        root.append(banner)

        self._mix_table = SongsTable(
            player=self._player,
            library=self._library,
            show_album_column=True,
            show_track_number=False,
            show_covers=self._show_track_covers,
            zoom_level=self._mix_zoom_level,
            sort_mode=None,
        )
        self._mix_table.connect("navigate-album", lambda _t, aid: self.emit("navigate-album", aid))
        self._mix_table.connect("navigate-artist", lambda _t, art: self.emit("navigate-artist", art))
        self._mix_table.connect("toast-requested", lambda _t, msg: self.emit("toast-requested", msg))
        self._mix_table.connect(
            "create-playlist-with-track",
            lambda _t, trk: self.emit("create-playlist-with-track", trk),
        )
        self._mix_table.connect(
            "create-playlist-with-tracks",
            lambda _t, trks: self.emit("create-playlist-with-tracks", trks),
        )
        root.append(self._mix_table)
        return root

    def _open_mix_detail(self, mix: PersonalizedMix) -> None:
        self._active_mix = mix
        self._mix_eyebrow.set_label(mix.eyebrow)
        self._mix_title.set_label(mix.title)
        self._mix_desc.set_label(mix.description)
        total_dur = format_duration(sum(t.duration for t in mix.tracks))
        n = len(mix.tracks)
        trk_txt = n_("{count} track", "{count} tracks", n).format(count=n)
        self._mix_meta.set_label(f"{trk_txt} • {total_dur}")
        self._mix_table.set_tracks(mix.tracks)
        if self._query:
            self._mix_table.set_search_query(self._query)
        vpl = mix.to_virtual_playlist()
        self._cover_manager.load_texture_async(
            vpl,
            size=344,
            on_ready=lambda tex: self._mix_cover.set_from_paintable(tex),
        )
        self._stack.set_visible_child_name("mix-detail")
        self.emit("detail-changed", True, mix.title)

    def _play_mix(self, mix: PersonalizedMix, *, shuffle: bool = False) -> None:
        if not mix.tracks:
            return
        if shuffle:
            self._player.play_shuffled(mix.tracks)
        else:
            self._player.set_shuffle(False)
            self._player.set_queue(mix.tracks, start_index=0, autoplay=True)

    def _on_save_mix_as_playlist(self, _btn: Gtk.Button) -> None:
        if self._active_mix is None or not self._active_mix.tracks:
            return
        mix = self._active_mix
        pl = self._library.create_playlist(
            name=mix.title,
            description=mix.description,
            cover_id=mix.style_id,
            initial_tracks=mix.tracks,
        )
        self.emit("toast-requested", _('Saved playlist "{name}" to library').format(name=pl.name))

    # ------------------------------------------------------------------
    # Lifecycle & Search
    # ------------------------------------------------------------------

    def _on_mapped(self, _widget: Gtk.Widget) -> None:
        self._greeting_lbl.set_label(_build_time_greeting())
        if self._dirty and not self.in_detail:
            self._rebuild_shelves()

    def prewarm(self) -> None:
        """Build Home shelves ahead of time so switching to Início never stalls Frame 0."""
        self.cancel_background_prewarm()
        if self._dirty and not self.in_detail:
            self._rebuild_shelves()

    def cancel_background_prewarm(self) -> None:
        if self._prewarm_timer_id != 0:
            GLib.source_remove(self._prewarm_timer_id)
            self._prewarm_timer_id = 0

    def _schedule_background_prewarm(self) -> None:
        """Quietly rebuild dirty shelves in the background so returning to Início is instant."""
        if self.get_mapped() or self.in_detail or self._prewarm_timer_id != 0:
            return

        def _fire() -> bool:
            self._prewarm_timer_id = 0
            if self._dirty and not self.get_mapped() and not self.in_detail:
                self._rebuild_shelves()
            return False

        self._prewarm_timer_id = GLib.timeout_add(
            650, _fire, priority=GLib.PRIORITY_LOW
        )

    def _mark_deferred_dirty(self) -> None:
        self._dirty = True
        if not self.get_mapped():
            self._schedule_background_prewarm()

    @staticmethod
    def _format_playlist_subtitle(playlist: Playlist) -> str:
        count = len(playlist.tracks)
        trk_txt = n_("{count} track", "{count} tracks", count).format(count=count)
        if playlist.description:
            return playlist.description
        if playlist.is_smart:
            return _("Smart Playlist • {tracks}").format(tracks=trk_txt)
        return trk_txt

    def _on_playlist_updated_in_place(self, _lib: LibraryManager, playlist: Playlist) -> None:
        self._dirty = True
        if not self.get_mapped():
            self._schedule_background_prewarm()
            return
        cards = self._playlist_cards.get(playlist.playlist_id)
        if not cards:
            return
        sub = self._format_playlist_subtitle(playlist)
        for card in cards:
            card.update_text(playlist.name, sub)
            if not playlist.is_favorites:
                card.load_playlist_poster(playlist)

    def _schedule_refresh(self) -> None:
        self._dirty = True
        if self.in_detail:
            return
        if not self.get_mapped():
            self._schedule_background_prewarm()
            return
        if self._refresh_idle_id != 0:
            return

        def _run() -> bool:
            self._refresh_idle_id = 0
            if self._dirty and self.get_mapped() and not self.in_detail:
                self._rebuild_shelves()
            return False

        self._refresh_idle_id = GLib.idle_add(_run, priority=GLib.PRIORITY_DEFAULT_IDLE)

    def set_search_query(self, query: str) -> None:
        normalized = query.strip().casefold()
        if normalized == self._query:
            return
        self._query = normalized
        if self.in_detail:
            self._mix_table.set_search_query(query)
            return
        if self._dirty and self.get_mapped():
            self._rebuild_shelves()
        else:
            self._apply_search_filter()

    def _apply_search_filter(self) -> None:
        if not self._library.tracks:
            self._stack.set_visible_child_name("empty-library")
            return
        if self.in_detail:
            return
        visible_shelves = 0
        for shelf, sep in self._shelves:
            has_match = shelf.apply_search_filter(self._query)
            if sep is not None:
                sep.set_visible(has_match and visible_shelves > 0)
            if has_match:
                visible_shelves += 1
        self._stack.set_visible_child_name("content" if visible_shelves > 0 else "empty-search")

    # ------------------------------------------------------------------
    # Dynamic Dashboard Construction
    # ------------------------------------------------------------------

    def pause_animations(self) -> None:
        for shelf, _sep in self._shelves:
            shelf.cleanup()
        if self._refresh_idle_id != 0:
            GLib.source_remove(self._refresh_idle_id)
            self._refresh_idle_id = 0
        if self._restore_scroll_idle_id != 0:
            GLib.source_remove(self._restore_scroll_idle_id)
            self._restore_scroll_idle_id = 0

    def _clear_shelves(self) -> None:
        if self._restore_scroll_idle_id != 0:
            GLib.source_remove(self._restore_scroll_idle_id)
            self._restore_scroll_idle_id = 0
        root = self.get_root()
        if isinstance(root, Gtk.Window):
            focus = root.get_focus()
            if focus is not None and focus.is_ancestor(self._sections_box):
                root.set_focus(None)

        for shelf, _sep in self._shelves:
            shelf.cleanup()
        self._shelves.clear()
        self._playlist_cards.clear()
        self._kpi_grid = None
        self._kpi_cards.clear()
        child = self._sections_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._sections_box.remove(child)
            child = nxt

    def _append_shelf(self, shelf: _HomeShelf) -> None:
        if not shelf.cards:
            return
        sep: Gtk.Separator | None = None
        if self._shelves:
            sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
            sep.add_css_class("home-shelf-separator")
            self._sections_box.append(sep)
        self._sections_box.append(shelf)
        self._shelves.append((shelf, sep))

    def _rebuild_shelves(self) -> None:
        self._dirty = False
        self.cancel_background_prewarm()
        saved_vscroll = self._main_scroll.get_vadjustment().get_value()
        self._clear_shelves()
        self._greeting_lbl.set_label(_build_time_greeting())

        tracks = list(self._library.tracks)
        albums = list(self._library.albums)
        if not tracks:
            self._stack.set_visible_child_name("empty-library")
            return

        # Single-pass O(N) analytics extraction (keeps 20,000-track rebuilds instant!)
        data = _build_home_analytics(tracks, albums)
        total_plays: int = data["total_plays"]  # type: ignore[assignment]
        total_listened_secs: int = data["total_listened_secs"]  # type: ignore[assignment]
        total_lib_secs: int = data["total_lib_secs"]  # type: ignore[assignment]
        lossless_count: int = data["lossless_count"]  # type: ignore[assignment]
        hires_count: int = data["hires_count"]  # type: ignore[assignment]
        fav_count: int = data["fav_count"]  # type: ignore[assignment]
        artist_count: int = data["artist_count"]  # type: ignore[assignment]
        artist_first_album: dict[str, Album] = data["artist_first_album"]  # type: ignore[assignment]
        artist_secs: dict[str, int] = data["artist_secs"]  # type: ignore[assignment]
        top_artists: list[tuple[str, int]] = data["top_artists"]  # type: ignore[assignment]
        top_albums: list[tuple[int, Album]] = data["top_albums"]  # type: ignore[assignment]
        recent_added_albums: list[Album] = data["recent_added_albums"]  # type: ignore[assignment]
        featured_candidates: list[Track] = data["featured_candidates"]  # type: ignore[assignment]
        genre_tracks: dict[str, list[Track]] = data["genre_tracks"]  # type: ignore[assignment]
        genre_album_ids: dict[str, set[str]] = data["genre_album_ids"]  # type: ignore[assignment]
        genre_plays: dict[str, int] = data["genre_plays"]  # type: ignore[assignment]
        mixes: list[PersonalizedMix] = data["mixes"]  # type: ignore[assignment]

        # Top genre: by plays when playback history exists, else by track count
        genre_counts: dict[str, int] = {}
        by_plays = total_plays > 0 and bool(genre_plays)
        if by_plays:
            for g, p in genre_plays.items():
                if p > 0:
                    genre_counts[g] = p
        else:
            for g, ts in genre_tracks.items():
                genre_counts[g] = len(ts)

        top_genre_name = max(genre_counts, key=genre_counts.get) if genre_counts else "—"
        top_genre_val = genre_counts.get(top_genre_name, 0)

        # --- KPI Bento Cards (4×1 row on desktop, crisp 2×2 on narrow windows — never 3+1) ---
        pct_lossless = int(round((lossless_count / len(tracks)) * 100)) if tracks else 0
        alb_txt = n_("{count} album", "{count} albums", len(albums)).format(count=len(albums))
        art_txt = n_("{count} artist", "{count} artists", artist_count).format(count=artist_count)
        fav_txt = n_("{count} favorite", "{count} favorites", fav_count).format(count=fav_count)
        kpi_cards = [
            _KpiCard(
                "document-open-recent-symbolic",
                _("Listening Time"),
                _format_total_time(total_listened_secs) if total_plays > 0 else _("0 min"),
                n_(
                    "{count} play recorded",
                    "{count} plays recorded",
                    total_plays,
                ).format(count=total_plays),
            ),
            _KpiCard(
                "folder-music-symbolic",
                _("Your Library"),
                n_("{count} track", "{count} tracks", len(tracks)).format(count=len(tracks)),
                f"{alb_txt} • {art_txt} • {_format_total_time(total_lib_secs)}",
            ),
            _KpiCard(
                "audio-headphones-symbolic",
                _("Audio Quality"),
                _("{percent}% Lossless").format(percent=pct_lossless) if lossless_count else fav_txt,
                (
                    _("{lossless} Lossless ({hires} Hi-Res) • {favorites}").format(
                        lossless=lossless_count, hires=hires_count, favorites=fav_txt
                    )
                    if lossless_count
                    else _("Local audio ready to play")
                ),
            ),
            _KpiCard(
                "rondino-genre-symbolic",
                _("Top Genre"),
                top_genre_name,
                (
                    n_("{count} play", "{count} plays", top_genre_val).format(count=top_genre_val)
                    if by_plays and top_genre_val > 0
                    else n_(
                        "{count} track in library",
                        "{count} tracks in library",
                        top_genre_val,
                    ).format(count=top_genre_val)
                ),
                on_click=(
                    (lambda g=top_genre_name: self.emit("navigate-genre", g))
                    if top_genre_name != "—"
                    else None
                ),
            ),
        ]
        kpi_grid = Gtk.Grid(
            column_homogeneous=True,
            row_homogeneous=True,
            column_spacing=12,
            row_spacing=10,
            hexpand=True,
        )
        kpi_grid.add_css_class("retro-kpi-grid")
        self._kpi_grid = kpi_grid
        self._kpi_cards = kpi_cards
        self._relayout_kpi_grid()
        self._sections_box.append(kpi_grid)

        # --- Section 1: Principais Escolhas (Split Editorial Hero rectangular cards) ---
        recent_played = self._library.get_recently_played(limit=10)
        most_played_albums = [alb for _plays, alb in top_albums[:8]]
        recent_3_album_ids = {
            obj.album_id
            for kind, obj in recent_played[:3]
            if kind == "album" and isinstance(obj, Album)
        }
        rediscovery_albums = self._library.get_rediscovery_albums(
            exclude_album_ids=recent_3_album_ids, limit=8
        )
        picks_shelf = self._build_top_picks_shelf(
            most_played_albums=most_played_albums,
            rediscovery_albums=rediscovery_albums,
            recent_added_albums=recent_added_albums,
        )
        self._append_shelf(picks_shelf)

        # --- Section 2: Personalized Mixes ---
        if mixes:
            mix_shelf = _HomeShelf(
                title=_("Personalized Mixes"),
                subtitle=_("Mixes built from your listening habits"),
                card_spacing=12,
            )
            for mix in mixes:
                mix_shelf.append_card(
                    _MixCard(
                        mix=mix,
                        on_open=self._open_mix_detail,
                        on_play=lambda m: self._play_mix(m, shuffle=False),
                        on_shuffle=lambda m: self._play_mix(m, shuffle=True),
                    )
                )
            self._append_shelf(mix_shelf)

        # --- Section 3: Most Played Artists (Podium) ---
        if top_artists:
            art_shelf = _HomeShelf(
                title=_("Most Played Artists"),
                subtitle=_("The artists you listen to most"),
                card_spacing=12,
            )
            for rank, (artist_name, plays) in enumerate(top_artists, start=1):
                art_shelf.append_card(
                    _RankedArtistCard(
                        rank=rank,
                        artist_name=artist_name,
                        plays=plays,
                        seconds=artist_secs[artist_name],
                        library=self._library,
                        fallback_album=artist_first_album.get(artist_name),
                        on_open=lambda a: self.emit("navigate-artist", a),
                        on_play=self._play_artist,
                    )
                )
            self._append_shelf(art_shelf)

        # --- Section 4: Most Played Albums ---
        if top_albums:
            alb_shelf = _HomeShelf(
                title=_("Most Played Albums"),
                subtitle=_("The albums you return to most"),
                card_spacing=10,
            )
            for rank, (plays, alb) in enumerate(top_albums, start=1):
                alb_shelf.append_card(
                    _RankedAlbumCard(
                        rank=rank,
                        album=alb,
                        plays=plays,
                        on_open=lambda aid: self.emit("navigate-album", aid),
                        on_play=lambda a: self._play_album(a, shuffle=False),
                        on_shuffle=lambda a: self._play_album(a, shuffle=True),
                        on_right_click=lambda w, x, y, a=alb: self._on_album_right_click(w, a, x, y),
                    )
                )
            self._append_shelf(alb_shelf)

        # --- Section 5: Músicas Mais Ouvidas (20 tracks = 5 columns of 4; opens 'Em Alta' mix) ---
        em_alta_mix = next((m for m in mixes if m.mix_id == "home-mix-em-alta"), None)
        featured_tracks_shelf = self._build_featured_tracks_shelf(
            featured_candidates,
            em_alta_mix=em_alta_mix,
        )
        if featured_tracks_shelf is not None:
            self._append_shelf(featured_tracks_shelf)

        # --- Section 6: Seus Gêneros (up to 10 side-by-side bento cards) ---
        if genre_tracks:
            genres_shelf = self._build_genres_bento_shelf(
                genre_plays=genre_plays,
                genre_tracks=genre_tracks,
                genre_album_ids=genre_album_ids,
                by_plays=by_plays,
            )
            if genres_shelf is not None:
                self._append_shelf(genres_shelf)

        self._apply_search_filter()

        if saved_vscroll > 0.5:
            def _restore_scroll(target: float = saved_vscroll) -> bool:
                self._restore_scroll_idle_id = 0
                if not self.get_mapped():
                    return False
                adj = self._main_scroll.get_vadjustment()
                max_v = max(0.0, adj.get_upper() - adj.get_page_size())
                adj.set_value(min(target, max_v))
                return False

            self._restore_scroll_idle_id = GLib.idle_add(
                _restore_scroll, priority=GLib.PRIORITY_LOW
            )

    # ------------------------------------------------------------------
    # Shelf Builders
    # ------------------------------------------------------------------

    def _build_top_picks_shelf(
        self,
        most_played_albums: list[Album],
        rediscovery_albums: list[Album],
        recent_added_albums: list[Album],
    ) -> _HomeShelf:
        shelf = _HomeShelf(
            title=_("Top Picks"),
            card_spacing=12,
        )
        used_albums: set[str] = set()
        used_playlists: set[str] = set()
        max_picks = 6

        def _add_playlist_pick(pl: Playlist, eyebrow: str) -> None:
            if len(shelf.cards) >= max_picks or pl.playlist_id in used_playlists:
                return
            used_playlists.add(pl.playlist_id)
            shelf.append_card(self._make_featured_playlist_card(pl, eyebrow=eyebrow))

        def _add_album_pick(alb: Album, eyebrow: str) -> None:
            if len(shelf.cards) >= max_picks or alb.album_id in used_albums:
                return
            used_albums.add(alb.album_id)
            shelf.append_card(self._make_featured_album_card(alb, eyebrow=eyebrow))

        fav = self._library.favorites_playlist
        if fav is not None and fav.tracks:
            _add_playlist_pick(fav, _("Made for You"))

        smart_pls = [pl for pl in self._library.playlists if pl.is_smart and pl.tracks]
        if smart_pls:
            _add_playlist_pick(smart_pls[0], _("Smart Playlist"))

        if most_played_albums:
            _add_album_pick(most_played_albums[0], _("Most Played"))

        for alb in rediscovery_albums:
            if alb.album_id not in used_albums:
                _add_album_pick(alb, _("Rediscovery"))
                break

        user_pls = [pl for pl in self._library.get_user_playlists() if pl.tracks]
        if user_pls:
            _add_playlist_pick(user_pls[0], _("Your Playlist"))

        for alb in recent_added_albums:
            if alb.album_id not in used_albums:
                _add_album_pick(alb, _("Recently Added"))
                break

        if len(shelf.cards) < max_picks:
            candidates = heapq.nlargest(
                max_picks * 2,
                self._library.albums,
                key=lambda a: (bool(a.cover_path), len(a.tracks), a.added_order),
            )
            for alb in candidates:
                if len(shelf.cards) >= max_picks:
                    break
                eyebrow = (
                    _("Album • {genre}").format(genre=_primary_genre_token(alb.genre))
                    if alb.genre.strip()
                    else _("From Your Library")
                )
                _add_album_pick(alb, eyebrow)

        return shelf

    def _build_featured_tracks_shelf(
        self,
        top_candidates: list[Track],
        em_alta_mix: PersonalizedMix | None = None,
    ) -> _HomeShelf | None:
        """Build 4-row multi-column compact tracks shelf (20 tracks = 5 columns of 4)."""
        if not top_candidates:
            return None

        chosen: list[Track] = []
        album_counts: dict[str, int] = defaultdict(int)
        for trk in top_candidates:
            if album_counts[trk.album_id] >= 2 and len(top_candidates) > 20:
                continue
            chosen.append(trk)
            album_counts[trk.album_id] += 1
            if len(chosen) >= 20:
                break
        if len(chosen) < 4:
            chosen = top_candidates[:20]

        has_plays = any(t.play_count > 0 for t in chosen)
        title = _("Most Played Tracks") if has_plays else _("Featured Tracks")
        if em_alta_mix is not None:
            action_label = _("Open Heavy Rotation")
            on_action = lambda m=em_alta_mix: self._open_mix_detail(m)
        else:
            action_label = _("View all songs")
            on_action = lambda: self.emit("navigate-view", "songs")

        shelf = _HomeShelf(
            title=title,
            action_label=action_label,
            on_action=on_action,
            card_spacing=18,
        )
        for i in range(0, len(chosen), 4):
            chunk = chosen[i : i + 4]
            rows = [
                _CompactTrackRow(
                    track=t,
                    on_play=self._play_track,
                    on_context_menu=lambda w, x, y, trk: self._track_menu.popup(w, x, y, trk),
                )
                for t in chunk
            ]
            shelf.append_card(_CompactTrackColumn(rows))
        return shelf

    def _build_genres_bento_shelf(
        self,
        genre_plays: dict[str, int],
        genre_tracks: dict[str, list[Track]],
        genre_album_ids: dict[str, set[str]],
        by_plays: bool,
    ) -> _HomeShelf | None:
        if not genre_tracks:
            return None

        if by_plays:
            ranked_names = sorted(
                genre_tracks.keys(),
                key=lambda g: (-genre_plays.get(g, 0), -len(genre_tracks[g]), g.casefold()),
            )[:10]
            total_metric = max(1, sum(genre_plays.get(g, 0) for g in ranked_names))
        else:
            ranked_names = sorted(
                genre_tracks.keys(),
                key=lambda g: (-len(genre_tracks[g]), g.casefold()),
            )[:10]
            total_metric = max(1, sum(len(genre_tracks[g]) for g in ranked_names))

        shelf = _HomeShelf(
            title=_("Your Genres"),
            action_label=_("View all"),
            on_action=lambda: self.emit("navigate-view", "genres"),
            card_spacing=12,
        )
        for rank, gname in enumerate(ranked_names, start=1):
            ts = genre_tracks.get(gname, [])
            count = genre_plays.get(gname, 0) if by_plays else len(ts)
            frac = (count / total_metric) if count > 0 else 0.0
            pct = frac * 100.0
            shelf.append_card(
                _GenreBentoCard(
                    rank=rank,
                    genre_name=gname,
                    count=count,
                    track_count=len(ts),
                    album_count=len(genre_album_ids.get(gname, set())),
                    fraction=frac,
                    pct=pct,
                    by_plays=by_plays,
                    on_open=lambda g: self.emit("navigate-genre", g),
                    on_right_click=lambda w, x, y, g=gname, trks=ts: self._on_genre_right_click(
                        w, g, trks, x, y
                    ),
                )
            )
        return shelf

    # ------------------------------------------------------------------
    # Card Factories & Playback Helpers
    # ------------------------------------------------------------------

    def _make_featured_album_card(self, album: Album, eyebrow: str) -> _FeaturedPosterCard:
        sub_parts = [album.artist]
        if album.year > 0:
            sub_parts.append(str(album.year))
        meta_parts = [
            n_("{count} track", "{count} tracks", len(album.tracks)).format(
                count=len(album.tracks)
            )
        ]
        if album.quality_tier == "hi-res":
            meta_parts.append("Hi-Res Lossless")
        elif album.quality_tier == "lossless":
            meta_parts.append("Lossless")
        card = _FeaturedPosterCard(
            eyebrow=eyebrow,
            title=album.title,
            subtitle=" • ".join(sub_parts),
            meta_caption=" • ".join(meta_parts),
            on_open=lambda aid=album.album_id: self.emit("navigate-album", aid),
            on_play=lambda a=album: self._play_album(a, shuffle=False),
            on_shuffle=(lambda a=album: self._play_album(a, shuffle=True)) if album.tracks else None,
            on_right_click=lambda w, x, y, a=album: self._on_album_right_click(w, a, x, y),
            content_rating=album.content_rating,
            search_text=f"{eyebrow} {album.title} {album.artist} {album.genre} {album.year}",
        )
        card.load_album_poster(album)
        return card

    def _make_featured_playlist_card(self, playlist: Playlist, eyebrow: str) -> _FeaturedPosterCard:
        sub = self._format_playlist_subtitle(playlist)
        card = _FeaturedPosterCard(
            eyebrow=eyebrow,
            title=playlist.name,
            subtitle=sub,
            on_open=lambda pl=playlist: self.emit("navigate-playlist", pl),
            on_play=(lambda pl=playlist: self._play_playlist(pl)) if playlist.tracks else None,
            on_shuffle=(lambda pl=playlist: self._shuffle_playlist(pl)) if playlist.tracks else None,
            on_right_click=lambda w, x, y, pl=playlist: self._on_playlist_right_click(w, pl, x, y),
            search_text=f"{eyebrow} {playlist.name} {playlist.description} {sub}",
        )
        card.load_playlist_poster(playlist)
        self._playlist_cards[playlist.playlist_id].append(card)
        return card

    def _play_album(self, album: Album, *, shuffle: bool = False) -> None:
        if not album.tracks:
            return
        if shuffle:
            self._player.play_shuffled(album.tracks)
        else:
            self._player.set_shuffle(False)
            self._player.set_queue(album.tracks, start_index=0, autoplay=True)

    def _play_artist(self, artist_name: str) -> None:
        tracks = [t for t in self._library.tracks if t.artist == artist_name]
        if tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(tracks, start_index=0, autoplay=True)

    def _play_playlist(self, playlist: Playlist) -> None:
        if playlist.tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(playlist.tracks, start_index=0, autoplay=True)
            self._library.record_recent_playback(playlist=playlist)

    def _shuffle_playlist(self, playlist: Playlist) -> None:
        if playlist.tracks:
            self._player.play_shuffled(playlist.tracks)
            self._library.record_recent_playback(playlist=playlist)

    def _play_track(self, track: Track) -> None:
        self._player.play_track(track, context_tracks=self._library.tracks)

    def _play_tracks(self, tracks: list[Track]) -> None:
        if tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(tracks, start_index=0, autoplay=True)

    # ------------------------------------------------------------------
    # Context Menus
    # ------------------------------------------------------------------

    def _on_album_right_click(self, widget: Gtk.Widget, album: Album, x: float, y: float) -> None:
        self._ctx_album = album
        menu = Gio.Menu()
        if album.tracks:
            queue_sec = Gio.Menu()
            queue_sec.append(_("Play Next"), "home-alb.play-next")
            queue_sec.append(_("Play Last"), "home-alb.play-later")
            menu.append_section(None, queue_sec)

            lib_sec = Gio.Menu()
            all_fav = all(t.is_favorite for t in album.tracks)
            lib_sec.append(
                _("Remove from Favorites") if all_fav else _("Add to Favorites"),
                "home-alb.toggle-favorites",
            )
            pl_sub = Gio.Menu()
            new_sec = Gio.Menu()
            new_sec.append(_("New Playlist…"), "home-alb.new-playlist")
            pl_sub.append_section(None, new_sec)
            user_pls = self._library.get_user_playlists()
            if user_pls:
                ex_sec = Gio.Menu()
                for pl in user_pls:
                    item = Gio.MenuItem.new(pl.name, None)
                    item.set_action_and_target_value(
                        "home-alb.to-playlist", GLib.Variant.new_string(pl.playlist_id)
                    )
                    ex_sec.append_item(item)
                pl_sub.append_section(None, ex_sec)
            lib_sec.append_submenu(_("Add to Playlist"), pl_sub)
            menu.append_section(None, lib_sec)

        nav_sec = Gio.Menu()
        nav_sec.append(_("Go to Album"), "home-alb.open")
        nav_sec.append(_("Go to Artist"), "home-alb.go-artist")
        menu.append_section(None, nav_sec)

        if any(t.uri for t in album.tracks):
            danger_sec = Gio.Menu()
            danger_sec.append(_("Remove Album from Library…"), "home-alb.remove-library")
            menu.append_section(None, danger_sec)

        popup_context_menu(
            anchor_widget=widget,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={"home-alb": self._album_actions},
        )

    def _on_playlist_right_click(
        self, widget: Gtk.Widget, playlist: Playlist, x: float, y: float
    ) -> None:
        self._ctx_playlist = playlist
        menu = Gio.Menu()
        if playlist.tracks:
            queue_sec = Gio.Menu()
            queue_sec.append(_("Play Next"), "home-pl.play-next")
            queue_sec.append(_("Play Last"), "home-pl.play-later")
            menu.append_section(None, queue_sec)

        nav_sec = Gio.Menu()
        nav_sec.append(_("Open Playlist"), "home-pl.open")
        menu.append_section(None, nav_sec)

        if not playlist.is_favorites:
            edit_sec = Gio.Menu()
            edit_sec.append(
                _("Edit Rules…") if playlist.is_smart else _("Edit Playlist…"),
                "home-pl.edit",
            )
            edit_sec.append(_("Delete Playlist…"), "home-pl.delete")
            menu.append_section(None, edit_sec)

        popup_context_menu(
            anchor_widget=widget,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={"home-pl": self._pl_actions},
        )

    def _on_genre_right_click(
        self, widget: Gtk.Widget, genre_name: str, tracks: list[Track], x: float, y: float
    ) -> None:
        self._ctx_genre = (genre_name, list(tracks))
        menu = Gio.Menu()
        if tracks:
            play_sec = Gio.Menu()
            play_sec.append(_("Play"), "home-genre.play")
            play_sec.append(_("Play Shuffled"), "home-genre.shuffle")
            menu.append_section(None, play_sec)

            queue_sec = Gio.Menu()
            queue_sec.append(_("Play Next"), "home-genre.play-next")
            queue_sec.append(_("Play Last"), "home-genre.play-later")
            menu.append_section(None, queue_sec)

        nav_sec = Gio.Menu()
        nav_sec.append(_("Explore Genre"), "home-genre.open")
        menu.append_section(None, nav_sec)

        popup_context_menu(
            anchor_widget=widget,
            x=x,
            y=y,
            menu_model=menu,
            action_groups={"home-genre": self._genre_actions},
        )

    def _on_ctx_album_play(self, *_a: object) -> None:
        if self._ctx_album is not None:
            self._play_album(self._ctx_album, shuffle=False)

    def _on_ctx_album_shuffle(self, *_a: object) -> None:
        if self._ctx_album is not None:
            self._play_album(self._ctx_album, shuffle=True)

    def _on_ctx_album_play_next(self, *_a: object) -> None:
        if self._ctx_album is not None and self._ctx_album.tracks:
            self._player.play_next(self._ctx_album.tracks)
            self.emit(
                "toast-requested",
                _('"{title}" will play next').format(title=self._ctx_album.title),
            )

    def _on_ctx_album_play_later(self, *_a: object) -> None:
        if self._ctx_album is not None and self._ctx_album.tracks:
            self._player.play_later(self._ctx_album.tracks)
            self.emit(
                "toast-requested",
                _('Added "{title}" to the end of the queue').format(title=self._ctx_album.title),
            )

    def _on_ctx_album_toggle_favorites(self, *_a: object) -> None:
        alb = self._ctx_album
        if alb is None or not alb.tracks:
            return
        target = not all(t.is_favorite for t in alb.tracks)
        self._library.set_tracks_favorite(alb.tracks, target)
        msg = (
            _('Added "{title}" to Favorites').format(title=alb.title)
            if target
            else _('Removed "{title}" from Favorites').format(title=alb.title)
        )
        self.emit("toast-requested", msg)

    def _on_ctx_album_new_playlist(self, *_a: object) -> None:
        alb = self._ctx_album
        if alb is not None and alb.tracks:
            self.emit("create-playlist-with-tracks", list(alb.tracks))

    def _on_ctx_album_to_playlist(self, _act: Gio.SimpleAction, param: GLib.Variant) -> None:
        alb = self._ctx_album
        if alb is None or not alb.tracks:
            return
        pl = self._library.get_playlist(param.get_string())
        if pl is None:
            return
        added = self._library.add_tracks_to_playlist(alb.tracks, pl)
        if added > 0:
            self.emit(
                "toast-requested",
                _('Added "{title}" to "{name}"').format(title=alb.title, name=pl.name),
            )
        else:
            self.emit(
                "toast-requested",
                _('"{title}" is already in "{name}"').format(title=alb.title, name=pl.name),
            )

    def _on_ctx_album_open(self, *_a: object) -> None:
        if self._ctx_album is not None:
            self.emit("navigate-album", self._ctx_album.album_id)

    def _on_ctx_album_artist(self, *_a: object) -> None:
        if self._ctx_album is not None and self._ctx_album.artist:
            self.emit("navigate-artist", self._ctx_album.artist)

    def _on_ctx_album_remove_library(self, *_a: object) -> None:
        alb = self._ctx_album
        if alb is None or not alb.tracks:
            return
        parent = self.get_root()
        if not isinstance(parent, Gtk.Window):
            return
        n = len(alb.tracks)
        tracks_txt = n_("{count} track", "{count} tracks", n).format(count=n)
        confirm_remove_tracks_dialog(
            parent=parent,
            library=self._library,
            player=self._player,
            tracks=list(alb.tracks),
            subject_label=_('album "{title}" ({tracks})').format(
                title=alb.title, tracks=tracks_txt
            ),
            on_toast=lambda msg: self.emit("toast-requested", msg),
        )

    def _on_ctx_pl_play(self, *_a: object) -> None:
        if self._ctx_playlist is not None:
            self._play_playlist(self._ctx_playlist)

    def _on_ctx_pl_shuffle(self, *_a: object) -> None:
        if self._ctx_playlist is not None:
            self._shuffle_playlist(self._ctx_playlist)

    def _on_ctx_pl_play_next(self, *_a: object) -> None:
        if self._ctx_playlist is not None and self._ctx_playlist.tracks:
            self._player.play_next(self._ctx_playlist.tracks)
            self.emit(
                "toast-requested",
                _('"{title}" will play next').format(title=self._ctx_playlist.name),
            )

    def _on_ctx_pl_play_later(self, *_a: object) -> None:
        if self._ctx_playlist is not None and self._ctx_playlist.tracks:
            self._player.play_later(self._ctx_playlist.tracks)
            self.emit(
                "toast-requested",
                _('Added "{title}" to the end of the queue').format(title=self._ctx_playlist.name),
            )

    def _on_ctx_pl_open(self, *_a: object) -> None:
        if self._ctx_playlist is not None:
            self.emit("navigate-playlist", self._ctx_playlist)

    def _on_ctx_pl_edit(self, *_a: object) -> None:
        if self._ctx_playlist is not None and not self._ctx_playlist.is_favorites:
            self.emit("edit-playlist", self._ctx_playlist)

    def _on_ctx_pl_delete(self, *_a: object) -> None:
        if self._ctx_playlist is not None and not self._ctx_playlist.is_favorites:
            self.emit("delete-playlist", self._ctx_playlist)

    def _on_ctx_genre_play(self, *_a: object) -> None:
        if self._ctx_genre is not None:
            self._play_tracks(self._ctx_genre[1])

    def _on_ctx_genre_shuffle(self, *_a: object) -> None:
        if self._ctx_genre is not None and self._ctx_genre[1]:
            self._player.play_shuffled(self._ctx_genre[1])

    def _on_ctx_genre_play_next(self, *_a: object) -> None:
        if self._ctx_genre is not None and self._ctx_genre[1]:
            self._player.play_next(self._ctx_genre[1])
            self.emit(
                "toast-requested",
                _('Genre "{genre}" will play next').format(genre=self._ctx_genre[0]),
            )

    def _on_ctx_genre_play_later(self, *_a: object) -> None:
        if self._ctx_genre is not None and self._ctx_genre[1]:
            self._player.play_later(self._ctx_genre[1])
            self.emit(
                "toast-requested",
                _('Added genre "{genre}" to the end of the queue').format(
                    genre=self._ctx_genre[0]
                ),
            )

    def _on_ctx_genre_open(self, *_a: object) -> None:
        if self._ctx_genre is not None:
            self.emit("navigate-genre", self._ctx_genre[0])
