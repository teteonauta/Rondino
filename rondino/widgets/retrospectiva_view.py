"""Retrospectiva view: native GNOME HIG listening insights, rankings, and custom personalized mixes."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
import hashlib
import random

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("GLib", "2.0")
gi.require_version("GObject", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, GLib, GObject, Gtk, Pango

from rondino.artwork import (
    get_placeholder_texture,
    load_item_cover_async,
    load_square_image_async,
)
from rondino.cover_generator import get_playlist_cover_manager
from rondino.library import LibraryManager
from rondino.models import Album, Playlist, Track, format_duration
from rondino.player import PlayerController
from rondino.widgets.content_badge import ContentRatingBadge
from rondino.widgets.home_cards import _HomeShelf
from rondino.widgets.songs_view import SongsTable
from rondino.widgets.track_menu import TrackContextMenuController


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


def _format_total_time(seconds: int) -> str:
    total = max(0, int(seconds))
    hours = total // 3600
    mins = (total % 3600) // 60
    if hours > 0:
        return f"{hours} h {mins} min"
    if mins > 0:
        return f"{mins} min"
    return f"{total} s"


def _primary_genre(raw: str) -> str:
    if not raw or not raw.strip():
        return ""
    for chunk in raw.replace("/", ";").replace(",", ";").split(";"):
        clean = chunk.strip()
        if clean:
            return clean
    return ""


def build_personalized_mixes(library: LibraryManager) -> list[PersonalizedMix]:
    """Generate curated personalized playlists from listening history and library metadata."""
    tracks = list(library.tracks)
    if not tracks:
        return []

    mixes: list[PersonalizedMix] = []

    # 1. Em Alta — most played tracks
    played = [t for t in tracks if t.play_count > 0]
    if played:
        top_played = sorted(
            played,
            key=lambda t: (-t.play_count, -t.rating, -t.last_played_at, t.title.casefold()),
        )[:25]
        mixes.append(
            PersonalizedMix(
                mix_id="retro-mix-em-alta",
                title="Em Alta",
                eyebrow="MIX PERSONALIZADO",
                subtitle=f"{len(top_played)} faixas mais repetidas",
                description="As músicas que mais tocaram recentemente na sua biblioteca.",
                style_id="style-aurora",
                tracks=top_played,
            )
        )

    # 2. Essenciais — favorites + high-rated + affinity score
    essentials = sorted(
        tracks,
        key=lambda t: (
            -(3 if t.is_favorite else 0) - t.rating,
            -t.play_count,
            t.skip_count,
            -t.added_order,
        ),
    )
    high_affinity = [t for t in essentials if t.is_favorite or t.rating >= 4 or t.play_count >= 2][:25]
    if len(high_affinity) < 5:
        high_affinity = essentials[:20]
    if high_affinity:
        mixes.append(
            PersonalizedMix(
                mix_id="retro-mix-essenciais",
                title="Essenciais",
                eyebrow="SELEÇÃO AUTORAL",
                subtitle=f"Favoritas e melhor avaliadas • {len(high_affinity)} faixas",
                description="Suas faixas favoritas, melhor avaliadas e mais queridas reunidas em um só lugar.",
                style_id="style-radial",
                tracks=high_affinity,
            )
        )

    # 3. Redescoberta — great tracks rarely played lately (deterministic daily shuffle)
    day_seed = datetime.now().strftime("%Y-%m-%d")
    unplayed_or_quiet = [t for t in tracks if t.play_count <= 1 and t.skip_count <= 2]
    if len(unplayed_or_quiet) < 8:
        unplayed_or_quiet = sorted(tracks, key=lambda t: (t.play_count, t.last_played_at))[:30]
    if unplayed_or_quiet:
        rng = random.Random(
            int(hashlib.sha256(f"redescoberta-{day_seed}".encode("utf-8")).hexdigest()[:12], 16)
        )
        pool = list(unplayed_or_quiet)
        rng.shuffle(pool)
        # Keep diversity across artists (max 2 per artist)
        chosen_redisc: list[Track] = []
        artist_counts: dict[str, int] = defaultdict(int)
        for trk in pool:
            if artist_counts[trk.artist] >= 2 and len(pool) > 20:
                continue
            chosen_redisc.append(trk)
            artist_counts[trk.artist] += 1
            if len(chosen_redisc) >= 20:
                break
        if chosen_redisc:
            mixes.append(
                PersonalizedMix(
                    mix_id="retro-mix-reouvir",
                    title="Para Reouvir",
                    eyebrow="MIX DIÁRIO",
                    subtitle=f"{len(chosen_redisc)} faixas para revisitar",
                    description="Faixas guardadas no seu acervo que merecem voltar a tocar.",
                    style_id="style-prism",
                    tracks=chosen_redisc,
                )
            )

    # 4. Foco no Gênero Principal
    genre_score: dict[str, int] = defaultdict(int)
    genre_tracks: dict[str, list[Track]] = defaultdict(list)
    for trk in tracks:
        g = _primary_genre(trk.genre)
        if not g:
            continue
        genre_tracks[g].append(trk)
        genre_score[g] += max(1, trk.play_count * 3 + (2 if trk.is_favorite else 0) + trk.rating)

    if genre_score:
        top_genre = max(genre_score.keys(), key=lambda g: (genre_score[g], len(genre_tracks[g])))
        g_list = sorted(
            genre_tracks[top_genre],
            key=lambda t: (-t.play_count, -t.rating, -t.added_order),
        )[:25]
        if len(g_list) >= 3:
            mixes.append(
                PersonalizedMix(
                    mix_id=f"retro-mix-genre-{top_genre.casefold()}",
                    title=f"Mix {top_genre}",
                    eyebrow="SEU GÊNERO PRINCIPAL",
                    subtitle=f"O melhor de {top_genre} • {len(g_list)} faixas",
                    description=f"Uma seleção dedicada ao gênero {top_genre} presente na sua biblioteca.",
                    style_id="style-horizon",
                    tracks=g_list,
                )
            )

    # 5. Som Puro (Lossless / Hi-Res) — when available
    lossless_tracks = sorted(
        [t for t in tracks if t.is_lossless],
        key=lambda t: (
            -(2 if t.quality_tier == "hi-res" else 1),
            -t.bit_depth,
            -t.sample_rate,
            -t.play_count,
        ),
    )[:25]
    if lossless_tracks:
        mixes.append(
            PersonalizedMix(
                mix_id="retro-mix-som-puro",
                title="Som Puro",
                eyebrow="ALTA FIDELIDADE",
                subtitle=f"Lossless & Hi-Res • {len(lossless_tracks)} {'faixa' if len(lossless_tracks) == 1 else 'faixas'}",
                description="Suas gravações sem perda (FLAC, ALAC, WAV e Hi-Res) prontas para audição crítica.",
                style_id="style-aurora",
                tracks=lossless_tracks,
            )
        )

    return mixes


class _KpiCard(Gtk.Box):
    """Compact Libadwaita bento metric card."""

    def __init__(self, icon_name: str, label: str, value: str, detail: str) -> None:
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            hexpand=True,
            valign=Gtk.Align.FILL,
        )
        self.add_css_class("card")
        self.add_css_class("retro-kpi-card")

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
            tooltip_text=f"Reproduzir {mix.title} em ordem aleatória",
        )
        shuf_btn.add_css_class("home-card-overlay-btn")
        shuf_btn.connect("clicked", lambda _b: on_shuffle(mix))
        btn_row.append(shuf_btn)

        play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text=f"Reproduzir {mix.title}",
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


class _RankedArtistCard(Gtk.Box):
    """Podium-style circular artist card with rank pill, photo, and play count."""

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
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
            halign=Gtk.Align.START,
            valign=Gtk.Align.START,
        )
        self.set_size_request(156, -1)
        self.search_text = artist_name.casefold()
        self.add_css_class("card")
        self.add_css_class("retro-artist-card")
        if rank == 1:
            self.add_css_class("is-top-rank")

        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, hexpand=True)
        rank_lbl = Gtk.Label(label=f"#{rank}", halign=Gtk.Align.START)
        rank_lbl.add_css_class("retro-rank-pill")
        if rank == 1:
            rank_lbl.add_css_class("gold")
        top_row.append(rank_lbl)

        spacer = Gtk.Box(hexpand=True)
        top_row.append(spacer)

        play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text=f"Reproduzir {artist_name}",
            valign=Gtk.Align.CENTER,
        )
        play_btn.add_css_class("flat")
        play_btn.add_css_class("circular")
        play_btn.add_css_class("retro-artist-play-btn")
        play_btn.connect("clicked", lambda _b: on_play(artist_name))
        top_row.append(play_btn)
        self.append(top_row)

        avatar_frame = Gtk.Box(
            overflow=Gtk.Overflow.HIDDEN,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        avatar_frame.add_css_class("artist-avatar")
        avatar_frame.set_size_request(92, 92)
        img = Gtk.Image(pixel_size=92)
        avatar_frame.append(img)
        self.append(avatar_frame)

        profile = library.get_artist_profile(artist_name)
        photo_path = profile["photo_path"]
        if photo_path:
            hit = load_square_image_async(
                photo_path,
                size=184,
                on_ready=lambda tex: img.set_from_paintable(tex) if tex is not None else None,
            )
            img.set_from_paintable(hit if hit is not None else get_placeholder_texture())
        elif fallback_album is not None:
            img.set_from_paintable(
                load_item_cover_async(
                    fallback_album,
                    size=184,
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
        self.append(clamp)

        click = Gtk.GestureClick.new()
        click.connect("released", lambda _g, _n, _x, _y: on_open(artist_name))
        avatar_frame.add_controller(click)
        info_click = Gtk.GestureClick.new()
        info_click.connect("released", lambda _g, _n, _x, _y: on_open(artist_name))
        info.add_controller(info_click)


class _RankedAlbumCard(Gtk.Box):
    """Square album card with crisp rank badge and hover Play/Shuffle actions."""

    COVER_SIZE = 160

    def __init__(
        self,
        rank: int,
        album: Album,
        plays: int,
        on_open,
        on_play,
        on_shuffle,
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
            tooltip_text=f"Reproduzir {album.title} em ordem aleatória",
        )
        shuf_btn.add_css_class("home-card-overlay-btn")
        shuf_btn.connect("clicked", lambda _b: on_shuffle(album))
        btn_row.append(shuf_btn)

        play_btn = Gtk.Button(
            icon_name="media-playback-start-symbolic",
            tooltip_text=f"Reproduzir {album.title}",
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


class RetrospectivaView(Adw.Bin):
    """Editorial GNOME HIG 'Retrospectiva' page with personalized mixes, rankings & stats."""

    __gsignals__ = {
        "navigate-album": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "navigate-artist": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "navigate-genre": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "navigate-playlist": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "detail-changed": (GObject.SignalFlags.RUN_FIRST, None, (bool, str)),
        "toast-requested": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "create-playlist-with-track": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    def __init__(self, library: LibraryManager, player: PlayerController) -> None:
        super().__init__(vexpand=True, hexpand=True)
        self._library = library
        self._player = player
        self._dirty = True
        self._query = ""
        self._active_mix: PersonalizedMix | None = None
        self._shelves: list[_HomeShelf] = []
        self._refresh_idle_id = 0

        self._track_menu = TrackContextMenuController(
            owner=self,
            library=self._library,
            player=self._player,
            action_prefix="retro-track",
            on_toast=lambda msg: self.emit("toast-requested", msg),
            on_create_playlist_with_track=lambda t: self.emit("create-playlist-with-track", t),
            on_navigate_album=lambda aid: self.emit("navigate-album", aid),
            on_navigate_artist=lambda art: self.emit("navigate-artist", art),
        )

        self._stack = Gtk.Stack(
            transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT,
            transition_duration=180,
            vexpand=True,
            hexpand=True,
        )
        self.set_child(self._stack)

        # Page 1: Overview
        self._overview_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=20,
            vexpand=True,
            hexpand=True,
        )
        self._overview_box.add_css_class("retro-root")
        self._scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            hexpand=True,
            child=self._overview_box,
        )
        vp = self._scroll.get_child()
        if isinstance(vp, Gtk.Viewport):
            vp.set_scroll_to_focus(False)
        self._stack.add_named(self._scroll, "overview")

        # Page 2: Mix detail
        self._detail_page = self._build_mix_detail_page()
        self._stack.add_named(self._detail_page, "mix-detail")
        self._stack.set_visible_child_name("overview")

        self.connect("map", self._on_mapped)
        library.connect("library-reloaded", lambda *_a: self._schedule_refresh())
        library.connect("track-updated", lambda *_a: self._schedule_refresh())
        library.connect("favorite-changed", lambda *_a: self._schedule_refresh())
        player.connect("track-played", lambda *_a: self._schedule_refresh())
        get_playlist_cover_manager().connect("accent-changed", lambda *_a: self._schedule_refresh())

    @property
    def in_detail(self) -> bool:
        return (self._stack.get_visible_child_name() or "overview") == "mix-detail"

    def show_overview(self) -> None:
        self._active_mix = None
        self._stack.set_visible_child_name("overview")
        self.emit("detail-changed", False, "")

    def set_search_query(self, query: str) -> None:
        norm = query.strip().casefold()
        if norm == self._query:
            return
        self._query = norm
        if self.in_detail:
            self._mix_table.set_search_query(query)
        else:
            for shelf in self._shelves:
                shelf.apply_search_filter(norm)

    def pause_animations(self) -> None:
        for shelf in self._shelves:
            shelf.cleanup()

    def _on_mapped(self, _widget: Gtk.Widget) -> None:
        if self._dirty:
            self._rebuild()

    def _schedule_refresh(self) -> None:
        self._dirty = True
        if not self.get_mapped():
            return
        if self._refresh_idle_id != 0:
            return

        def _run() -> bool:
            self._refresh_idle_id = 0
            if self.get_mapped() and not self.in_detail:
                self._rebuild()
            return False

        self._refresh_idle_id = GLib.idle_add(_run, priority=GLib.PRIORITY_LOW)

    # ------------------------------------------------------------------
    # Mix Detail Subpage
    # ------------------------------------------------------------------

    def _build_mix_detail_page(self) -> Gtk.Widget:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True, hexpand=True)

        banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        banner.add_css_class("detail-banner")

        cover_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        cover_frame.add_css_class("detail-cover-frame")
        cover_frame.set_size_request(156, 156)
        self._mix_cover = Gtk.Image(pixel_size=156)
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
            tooltip_text="Aleatório",
            valign=Gtk.Align.CENTER,
        )
        shuf_btn.add_css_class("circular")
        shuf_btn.add_css_class("banner-circle-btn")
        shuf_btn.connect("clicked", lambda _b: self._active_mix and self._play_mix(self._active_mix, shuffle=True))
        actions.append(shuf_btn)

        play_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        play_btn.add_css_class("pill")
        play_btn.add_css_class("suggested-action")
        play_btn.set_child(Adw.ButtonContent(icon_name="media-playback-start-symbolic", label="Reproduzir"))
        play_btn.connect("clicked", lambda _b: self._active_mix and self._play_mix(self._active_mix, shuffle=False))
        actions.append(play_btn)

        save_btn = Gtk.Button(valign=Gtk.Align.CENTER, tooltip_text="Salvar este mix como playlist permanente")
        save_btn.add_css_class("pill")
        save_btn.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label="Salvar como Playlist"))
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
            show_covers=True,
            zoom_level="medium",
            sort_mode=None,
        )
        self._mix_table.connect("navigate-album", lambda _t, aid: self.emit("navigate-album", aid))
        self._mix_table.connect("navigate-artist", lambda _t, art: self.emit("navigate-artist", art))
        self._mix_table.connect("toast-requested", lambda _t, msg: self.emit("toast-requested", msg))
        self._mix_table.connect(
            "create-playlist-with-track",
            lambda _t, trk: self.emit("create-playlist-with-track", trk),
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
        self._mix_meta.set_label(f"{n} {'faixa' if n == 1 else 'faixas'} • {total_dur}")
        self._mix_table.set_tracks(mix.tracks)
        if self._query:
            self._mix_table.set_search_query(self._query)
        vpl = mix.to_virtual_playlist()
        get_playlist_cover_manager().load_texture_async(
            vpl,
            size=312,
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
        self.emit("toast-requested", f'Playlist "{pl.name}" salva na biblioteca')

    # ------------------------------------------------------------------
    # Overview Builder
    # ------------------------------------------------------------------

    def _clear_overview(self) -> None:
        for shelf in self._shelves:
            shelf.cleanup()
        self._shelves.clear()
        child = self._overview_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._overview_box.remove(child)
            child = nxt

    def _rebuild(self) -> None:
        self._dirty = False
        self._clear_overview()

        tracks = list(self._library.tracks)
        albums = list(self._library.albums)
        if not tracks:
            self._overview_box.append(
                Adw.StatusPage(
                    icon_name="rondino-retrospectiva-symbolic",
                    title="Sua Retrospectiva",
                    description="Adicione músicas à biblioteca para gerar seus destaques, estatísticas e mixes personalizados.",
                    vexpand=True,
                )
            )
            return

        total_plays = sum(t.play_count for t in tracks)
        total_listened_secs = sum(t.play_count * max(0, t.duration) for t in tracks)
        total_lib_secs = sum(max(0, t.duration) for t in tracks)
        lossless_count = sum(1 for t in tracks if t.is_lossless)
        hires_count = sum(1 for t in tracks if t.quality_tier == "hi-res")
        fav_count = sum(1 for t in tracks if t.is_favorite)
        artist_set = {a.artist for a in albums if a.artist}

        # Top genre computation
        genre_counts: dict[str, int] = defaultdict(int)
        for t in tracks:
            g = _primary_genre(t.genre)
            if g:
                genre_counts[g] += t.play_count if total_plays > 0 else 1
        top_genre_name = max(genre_counts, key=genre_counts.get) if genre_counts else "—"
        top_genre_val = genre_counts.get(top_genre_name, 0)

        mixes = build_personalized_mixes(self._library)

        # --- Hero Header ---
        hero = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, valign=Gtk.Align.CENTER)
        hero.add_css_class("retro-hero-header")

        hero_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        h_title = Gtk.Label(label="Retrospectiva", xalign=0.0)
        h_title.add_css_class("title-1")
        year_now = datetime.now().year
        h_sub = Gtk.Label(
            label=f"Seus destaques, mixes personalizados e estatísticas locais • {year_now}",
            xalign=0.0,
            ellipsize=Pango.EllipsizeMode.END,
            lines=1,
            width_chars=1,
        )
        h_sub.add_css_class("dim-label")
        hero_text.append(h_title)
        hero_text.append(h_sub)
        hero.append(hero_text)

        if mixes:
            main_mix = mixes[0]
            play_hero_btn = Gtk.Button(valign=Gtk.Align.CENTER)
            play_hero_btn.add_css_class("pill")
            play_hero_btn.add_css_class("suggested-action")
            play_hero_btn.set_child(
                Adw.ButtonContent(
                    icon_name="media-playback-start-symbolic",
                    label=f"Ouvir {main_mix.title}",
                )
            )
            play_hero_btn.connect("clicked", lambda _b, m=main_mix: self._play_mix(m))
            hero.append(play_hero_btn)
        self._overview_box.append(hero)

        # --- KPI Bento Cards (always balanced: 4 equal cards across one clean row) ---
        kpi_grid = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            homogeneous=True,
            spacing=12,
            hexpand=True,
        )
        kpi_grid.add_css_class("retro-kpi-grid")

        kpi_grid.append(
            _KpiCard(
                "document-open-recent-symbolic",
                "Tempo Ouvido",
                _format_total_time(total_listened_secs) if total_plays > 0 else "0 min",
                f"{total_plays} {'reprodução' if total_plays == 1 else 'reproduções'} registradas",
            )
        )
        kpi_grid.append(
            _KpiCard(
                "folder-music-symbolic",
                "Seu Acervo",
                f"{len(tracks)} faixas",
                f"{len(albums)} álbuns • {len(artist_set)} artistas • {_format_total_time(total_lib_secs)}",
            )
        )
        pct_lossless = int(round((lossless_count / len(tracks)) * 100)) if tracks else 0
        kpi_grid.append(
            _KpiCard(
                "audio-headphones-symbolic",
                "Qualidade",
                f"{pct_lossless}% Lossless" if lossless_count else f"{fav_count} favoritas",
                (
                    f"{lossless_count} Lossless ({hires_count} Hi-Res) • {fav_count} favoritas"
                    if lossless_count
                    else "Áudio local pronto para reprodução"
                ),
            )
        )
        kpi_grid.append(
            _KpiCard(
                "rondino-genre-symbolic",
                "Gênero em Alta",
                top_genre_name,
                (
                    f"{top_genre_val} {'reprodução' if top_genre_val == 1 else 'reproduções'}"
                    if total_plays > 0 and top_genre_val > 0
                    else f"{top_genre_val} {'faixa' if top_genre_val == 1 else 'faixas'} no acervo"
                ),
            )
        )
        self._overview_box.append(kpi_grid)

        # --- Section 1: Personalized Mixes ("Feitas para Você") ---
        if mixes:
            mix_shelf = _HomeShelf(
                title="Mixes Personalizados",
                subtitle="Playlists autorais montadas a partir do seu jeito de ouvir",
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
            self._shelves.append(mix_shelf)
            self._overview_box.append(mix_shelf)

        played_tracks = [t for t in tracks if t.play_count > 0]
        if not played_tracks:
            hint_card = Adw.StatusPage(
                icon_name="audio-headphones-symbolic",
                title="Seus rankings estão aquecendo",
                description="Conforme você ouve músicas no Rondino, seus Artistas, Álbuns e Músicas Mais Ouvidas ganham destaque aqui.",
            )
            self._overview_box.append(hint_card)
            return

        # --- Section 2: Top Artists Podium ---
        artist_plays: dict[str, int] = defaultdict(int)
        artist_secs: dict[str, int] = defaultdict(int)
        artist_albums: dict[str, list[Album]] = defaultdict(list)
        for alb in albums:
            if alb.artist:
                artist_albums[alb.artist].append(alb)
        for t in played_tracks:
            if t.artist:
                artist_plays[t.artist] += t.play_count
                artist_secs[t.artist] += t.play_count * max(0, t.duration)

        top_artists = sorted(artist_plays.items(), key=lambda kv: (-kv[1], kv[0].casefold()))[:10]
        if top_artists:
            art_shelf = _HomeShelf(
                title="Artistas Mais Ouvidos",
                subtitle="Quem mais marcou a sua trilha sonora",
                card_spacing=12,
            )
            for rank, (artist_name, plays) in enumerate(top_artists, start=1):
                albs = artist_albums.get(artist_name, [])
                fb_alb = albs[0] if albs else None
                art_shelf.append_card(
                    _RankedArtistCard(
                        rank=rank,
                        artist_name=artist_name,
                        plays=plays,
                        seconds=artist_secs[artist_name],
                        library=self._library,
                        fallback_album=fb_alb,
                        on_open=lambda a: self.emit("navigate-artist", a),
                        on_play=self._play_artist,
                    )
                )
            self._shelves.append(art_shelf)
            self._overview_box.append(art_shelf)

        # --- Section 3: Top Albums ---
        alb_ranked: list[tuple[int, Album]] = []
        for alb in albums:
            ap = sum(t.play_count for t in alb.tracks)
            if ap > 0:
                alb_ranked.append((ap, alb))
        alb_ranked.sort(key=lambda pair: (-pair[0], pair[1].title.casefold()))

        if alb_ranked:
            alb_shelf = _HomeShelf(
                title="Álbuns Mais Ouvidos",
                subtitle="Os discos que mais rodaram na sua biblioteca",
                card_spacing=10,
            )
            for rank, (plays, alb) in enumerate(alb_ranked[:10], start=1):
                alb_shelf.append_card(
                    _RankedAlbumCard(
                        rank=rank,
                        album=alb,
                        plays=plays,
                        on_open=lambda aid: self.emit("navigate-album", aid),
                        on_play=lambda a: self._play_album(a, shuffle=False),
                        on_shuffle=lambda a: self._play_album(a, shuffle=True),
                    )
                )
            self._shelves.append(alb_shelf)
            self._overview_box.append(alb_shelf)

        # --- Section 4: Top Tracks (Ranked Card with Proportional Bars) ---
        top_tracks = sorted(
            played_tracks,
            key=lambda t: (-t.play_count, -t.rating, t.title.casefold()),
        )[:10]
        if top_tracks:
            self._overview_box.append(self._build_top_tracks_section(top_tracks))

        # --- Section 5: Genre Breakdown Card ---
        if genre_counts:
            self._overview_box.append(self._build_genre_breakdown_section(genre_counts, total_plays > 0))

    def _build_top_tracks_section(self, top_tracks: list[Track]) -> Gtk.Widget:
        wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        wrap.add_css_class("retro-section-pad")

        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, valign=Gtk.Align.CENTER)
        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        t_lbl = Gtk.Label(label="Músicas Mais Ouvidas", xalign=0.0)
        t_lbl.add_css_class("home-shelf-title")
        s_lbl = Gtk.Label(label="Suas faixas campeãs de reprodução", xalign=0.0)
        s_lbl.add_css_class("caption")
        s_lbl.add_css_class("dim-label")
        title_col.append(t_lbl)
        title_col.append(s_lbl)
        hdr.append(title_col)

        play_all = Gtk.Button(valign=Gtk.Align.CENTER)
        play_all.add_css_class("pill")
        play_all.set_child(
            Adw.ButtonContent(icon_name="media-playback-start-symbolic", label="Reproduzir Top")
        )
        play_all.connect(
            "clicked",
            lambda _b, ts=top_tracks: self._player.set_queue(ts, start_index=0, autoplay=True),
        )
        hdr.append(play_all)
        wrap.append(hdr)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        card.add_css_class("card")
        card.add_css_class("retro-chart-card")

        max_plays = max(1, top_tracks[0].play_count)
        for idx, trk in enumerate(top_tracks):
            if idx > 0:
                card.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

            row = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=12,
                valign=Gtk.Align.CENTER,
                hexpand=True,
            )
            row.add_css_class("retro-track-row")

            rank_lbl = Gtk.Label(label=str(idx + 1), xalign=0.5, width_chars=2)
            rank_lbl.add_css_class("retro-track-rank")
            rank_lbl.add_css_class("numeric")
            if idx == 0:
                rank_lbl.add_css_class("gold")
            row.append(rank_lbl)

            cov_frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
            cov_frame.add_css_class("home-compact-cover")
            cov_frame.set_size_request(42, 42)
            cov_img = Gtk.Image(pixel_size=42)
            cov_img.set_from_paintable(
                load_item_cover_async(
                    trk,
                    size=84,
                    on_ready=lambda tex, i=cov_img: i.set_from_paintable(tex),
                )
            )
            cov_frame.append(cov_img)
            row.append(cov_frame)

            text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True, valign=Gtk.Align.CENTER)
            title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5, valign=Gtk.Align.CENTER)
            title_lbl = Gtk.Label(
                label=trk.title,
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                lines=1,
                width_chars=1,
                hexpand=False,
            )
            title_lbl.add_css_class("home-compact-title")
            title_row.append(title_lbl)
            if trk.content_rating in ("explicit", "clean"):
                title_row.append(ContentRatingBadge(trk.content_rating))

            art_lbl = Gtk.Label(
                label=f"{trk.artist} — {trk.album}" if trk.album else trk.artist,
                xalign=0.0,
                ellipsize=Pango.EllipsizeMode.END,
                lines=1,
                width_chars=1,
            )
            art_lbl.add_css_class("caption")
            art_lbl.add_css_class("dim-label")
            text_col.append(title_row)
            text_col.append(art_lbl)
            row.append(text_col)

            # Proportional play-intensity bar
            bar = Gtk.ProgressBar(
                fraction=max(0.08, trk.play_count / max_plays),
                valign=Gtk.Align.CENTER,
                width_request=96,
            )
            bar.add_css_class("retro-stat-bar")
            row.append(bar)

            plays_lbl = Gtk.Label(
                label=f"{trk.play_count}×",
                xalign=1.0,
                width_chars=4,
            )
            plays_lbl.add_css_class("caption")
            plays_lbl.add_css_class("numeric")
            plays_lbl.add_css_class("dim-label")
            row.append(plays_lbl)

            dur_lbl = Gtk.Label(label=format_duration(trk.duration), xalign=1.0, width_chars=5)
            dur_lbl.add_css_class("caption")
            dur_lbl.add_css_class("numeric")
            dur_lbl.add_css_class("dim-label")
            row.append(dur_lbl)

            click = Gtk.GestureClick.new()
            click.set_button(Gdk.BUTTON_PRIMARY)
            click.connect(
                "released",
                lambda _g, _n, _x, _y, i=idx, ts=top_tracks: self._player.set_queue(
                    ts, start_index=i, autoplay=True
                ),
            )
            row.add_controller(click)

            rclick = Gtk.GestureClick.new()
            rclick.set_button(Gdk.BUTTON_SECONDARY)
            rclick.connect(
                "pressed",
                lambda _g, _n, x, y, w=row, t=trk: self._track_menu.popup(w, x, y, t),
            )
            row.add_controller(rclick)

            card.append(row)

        wrap.append(card)
        return wrap

    def _build_genre_breakdown_section(
        self, genre_counts: dict[str, int], by_plays: bool
    ) -> Gtk.Widget:
        wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        wrap.add_css_class("retro-section-pad")

        t_lbl = Gtk.Label(label="Seus Gêneros", xalign=0.0)
        t_lbl.add_css_class("home-shelf-title")
        wrap.append(t_lbl)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("card")
        card.add_css_class("retro-genres-card")

        top_genres = sorted(genre_counts.items(), key=lambda kv: (-kv[1], kv[0].casefold()))[:6]
        total = max(1, sum(v for _g, v in top_genres))

        for gname, count in top_genres:
            pct = (count / total) * 100.0
            row_btn = Gtk.Button(hexpand=True)
            row_btn.add_css_class("flat")
            row_btn.add_css_class("retro-genre-row")
            row_btn.connect("clicked", lambda _b, g=gname: self.emit("navigate-genre", g))

            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5, hexpand=True)
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, hexpand=True)
            g_lbl = Gtk.Label(label=gname, xalign=0.0, hexpand=True)
            g_lbl.add_css_class("heading")
            unit = "reproduções" if by_plays else "faixas"
            p_lbl = Gtk.Label(label=f"{count} {unit} • {pct:.0f}%", xalign=1.0)
            p_lbl.add_css_class("caption")
            p_lbl.add_css_class("dim-label")
            p_lbl.add_css_class("numeric")
            top.append(g_lbl)
            top.append(p_lbl)

            bar = Gtk.ProgressBar(fraction=max(0.04, count / total), hexpand=True)
            bar.add_css_class("retro-genre-bar")

            inner.append(top)
            inner.append(bar)
            row_btn.set_child(inner)
            card.append(row_btn)

        wrap.append(card)
        return wrap

    def _play_artist(self, artist_name: str) -> None:
        tracks = [t for t in self._library.tracks if t.artist == artist_name]
        if tracks:
            self._player.set_shuffle(False)
            self._player.set_queue(tracks, start_index=0, autoplay=True)

    def _play_album(self, album: Album, *, shuffle: bool = False) -> None:
        if not album.tracks:
            return
        if shuffle:
            self._player.play_shuffled(album.tracks)
        else:
            self._player.set_shuffle(False)
            self._player.set_queue(album.tracks, start_index=0, autoplay=True)
