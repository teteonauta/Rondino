"""Local listening statistics & 'Resumo de Audição' (Replay-style) dialog."""

from __future__ import annotations

from collections import defaultdict

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gtk

from rondino.artwork import load_item_cover_async
from rondino.library import LibraryManager
from rondino.models import Album, Track, format_duration
from rondino.player import PlayerController


def _format_total_listening_time(seconds: int) -> str:
    total = max(0, int(seconds))
    hours = total // 3600
    mins = (total % 3600) // 60
    if hours > 0:
        return f"{hours} h {mins} min"
    if mins > 0:
        return f"{mins} min"
    return f"{total} s"


class ReplayStatsDialog(Adw.Dialog):
    """Native Libadwaita dialog displaying local library & listening highlights."""

    def __init__(
        self,
        parent: Gtk.Window,
        library: LibraryManager,
        player: PlayerController,
        on_navigate_album=None,
        on_navigate_artist=None,
    ) -> None:
        super().__init__(
            title="Resumo de Audição",
            content_width=620,
            content_height=640,
        )
        self._library = library
        self._player = player
        self._on_navigate_album = on_navigate_album
        self._on_navigate_artist = on_navigate_artist

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)

        content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=20,
            margin_top=16,
            margin_bottom=24,
            margin_start=16,
            margin_end=16,
        )
        clamp = Adw.Clamp(maximum_size=560, child=content)
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            child=clamp,
        )

        tracks = list(library.tracks)
        albums = list(library.albums)
        total_plays = sum(t.play_count for t in tracks)
        total_listened_secs = sum(t.play_count * max(0, t.duration) for t in tracks)
        total_lib_secs = sum(max(0, t.duration) for t in tracks)
        lossless_count = sum(1 for t in tracks if t.is_lossless)
        hires_count = sum(1 for t in tracks if t.quality_tier == "hi-res")
        fav_count = sum(1 for t in tracks if t.is_favorite)

        # Overview metrics group
        overview = Adw.PreferencesGroup(
            title="Visão Geral",
            description="Estatísticas locais da sua biblioteca e histórico de reprodução.",
        )

        def _plain_row(title: str, subtitle: str = "", activatable: bool = False) -> Adw.ActionRow:
            row = Adw.ActionRow(activatable=activatable)
            row.set_use_markup(False)
            row.set_title(title)
            if subtitle:
                row.set_subtitle(subtitle)
            return row

        def _metric_row(title: str, subtitle: str, value: str) -> Adw.ActionRow:
            row = _plain_row(title, subtitle)
            val_lbl = Gtk.Label(label=value, valign=Gtk.Align.CENTER)
            val_lbl.add_css_class("heading")
            val_lbl.add_css_class("numeric")
            row.add_suffix(val_lbl)
            return row

        overview.add(
            _metric_row(
                "Tempo estimado ouvido",
                f"{total_plays} {'reprodução registrada' if total_plays == 1 else 'reproduções registradas'}",
                _format_total_listening_time(total_listened_secs),
            )
        )
        overview.add(
            _metric_row(
                "Acervo local",
                f"{len(albums)} álbuns • duração total de {_format_total_listening_time(total_lib_secs)}",
                f"{len(tracks)} faixas",
            )
        )
        if tracks:
            pct_lossless = int(round((lossless_count / len(tracks)) * 100))
            q_sub = (
                f"{lossless_count} Lossless ({hires_count} Hi-Res) • {fav_count} favoritas"
                if lossless_count
                else f"{fav_count} músicas marcadas como favoritas"
            )
            overview.add(
                _metric_row(
                    "Qualidade do acervo",
                    q_sub,
                    f"{pct_lossless}% Lossless",
                )
            )
        content.append(overview)

        played_tracks = [t for t in tracks if t.play_count > 0]
        if not played_tracks:
            status = Adw.StatusPage(
                icon_name="audio-headphones-symbolic",
                title="Comece a ouvir suas músicas",
                description="Conforme você reproduz faixas no Rondino, seus artistas, álbuns e músicas mais ouvidas aparecem aqui.",
            )
            content.append(status)
        else:
            # Top Artists
            artist_plays: dict[str, int] = defaultdict(int)
            artist_secs: dict[str, int] = defaultdict(int)
            for t in played_tracks:
                if t.artist:
                    artist_plays[t.artist] += t.play_count
                    artist_secs[t.artist] += t.play_count * max(0, t.duration)

            top_artists = sorted(
                artist_plays.items(), key=lambda kv: (-kv[1], kv[0].casefold())
            )[:5]
            if top_artists:
                art_grp = Adw.PreferencesGroup(title="Artistas Mais Ouvidos")
                for rank, (artist, plays) in enumerate(top_artists, start=1):
                    row = _plain_row(
                        f"{rank}. {artist}",
                        f"{plays} {'reprodução' if plays == 1 else 'reproduções'} • {_format_total_listening_time(artist_secs[artist])}",
                        activatable=self._on_navigate_artist is not None,
                    )
                    if self._on_navigate_artist is not None:
                        row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
                        row.connect("activated", lambda _r, a=artist: self._go_artist(a))
                    art_grp.add(row)
                content.append(art_grp)

            # Top Albums
            alb_ranked: list[tuple[int, Album]] = []
            for alb in albums:
                ap = sum(t.play_count for t in alb.tracks)
                if ap > 0:
                    alb_ranked.append((ap, alb))
            alb_ranked.sort(key=lambda pair: (-pair[0], pair[1].title.casefold()))
            if alb_ranked:
                alb_grp = Adw.PreferencesGroup(title="Álbuns Mais Ouvidos")
                for rank, (plays, alb) in enumerate(alb_ranked[:5], start=1):
                    row = _plain_row(
                        f"{rank}. {alb.title}",
                        f"{alb.artist} • {plays} {'reprodução' if plays == 1 else 'reproduções'}",
                        activatable=self._on_navigate_album is not None,
                    )
                    frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
                    frame.add_css_class("track-row-cover")
                    frame.set_size_request(36, 36)
                    img = Gtk.Image(pixel_size=36)
                    img.set_from_paintable(
                        load_item_cover_async(alb, size=72, on_ready=lambda tex, i=img: i.set_from_paintable(tex))
                    )
                    frame.append(img)
                    row.add_prefix(frame)
                    if self._on_navigate_album is not None:
                        row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
                        row.connect("activated", lambda _r, aid=alb.album_id: self._go_album(aid))
                    alb_grp.add(row)
                content.append(alb_grp)

            # Top Tracks
            top_tracks = sorted(
                played_tracks, key=lambda t: (-t.play_count, -t.rating, t.title.casefold())
            )[:8]
            trk_grp = Adw.PreferencesGroup(title="Músicas Mais Ouvidas")
            play_top_btn = Gtk.Button(label="Reproduzir Top", valign=Gtk.Align.CENTER)
            play_top_btn.add_css_class("pill")
            play_top_btn.connect("clicked", lambda _b, ts=top_tracks: self._play_list(ts))
            trk_grp.set_header_suffix(play_top_btn)

            for rank, trk in enumerate(top_tracks, start=1):
                row = _plain_row(
                    f"{rank}. {trk.title}",
                    f"{trk.artist} • {trk.play_count} {'reprodução' if trk.play_count == 1 else 'reproduções'} • {format_duration(trk.duration)}",
                    activatable=True,
                )
                row.add_suffix(Gtk.Image.new_from_icon_name("media-playback-start-symbolic"))
                row.connect(
                    "activated",
                    lambda _r, idx=rank - 1, ts=top_tracks: self._play_list(ts, idx),
                )
                trk_grp.add(row)
            content.append(trk_grp)

        toolbar.set_content(scroll)
        self.set_child(toolbar)

    def _play_list(self, tracks: list[Track], start_index: int = 0) -> None:
        if tracks:
            self._player.set_queue(tracks, start_index=start_index, autoplay=True)

    def _go_album(self, album_id: str) -> None:
        self.close()
        if self._on_navigate_album is not None:
            self._on_navigate_album(album_id)

    def _go_artist(self, artist: str) -> None:
        self.close()
        if self._on_navigate_artist is not None:
            self._on_navigate_artist(artist)
