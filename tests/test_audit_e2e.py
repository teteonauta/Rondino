"""End-to-end audit tests exercising every metadata dialog, batch apply flow, and GTK markup path."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import gi
from PIL import Image

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gst", "1.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gst, Gtk

from rondino.i18n import _, n_
from rondino.library import LibraryManager
from rondino.models import Album, Track
from rondino.online_metadata import ArtistInfoCandidate, TrackMetadataCandidate, _escape_lucene
from rondino.preferences import PreferencesStore
from rondino.scanner import discover_audio_file
from rondino.tag_writer import write_track_tags_to_file
from rondino.widgets.artist_dialog import ArtistEditorDialog
from rondino.widgets.batch_edit_dialog import BatchTrackEditDialog
from rondino.widgets.library_maintenance_dialog import LibraryMaintenanceDialog
from rondino.widgets.online_metadata_dialog import BatchOnlineMetadataDialog, _BatchPreviewItem
from rondino.widgets.playlist_dialog import PlaylistEditorDialog
from rondino.widgets.preferences_dialog import PreferencesDialog
from rondino.widgets.smart_playlist_dialog import SmartPlaylistDialog
from rondino.widgets.track_info_dialog import TrackInfoDialog

_HAS_DISPLAY = bool(Gtk.init_check())
if _HAS_DISPLAY:
    Adw.init()
Gst.init(None)


def _drain_main_loop(rounds: int = 20) -> None:
    ctx = GLib.MainContext.default()
    for _ in range(rounds):
        while ctx.pending():
            ctx.iteration(False)


def _make_test_audio(dest: Path, *, title: str, artist: str, album: str) -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1.5",
            "-metadata",
            f"title={title}",
            "-metadata",
            f"artist={artist}",
            "-metadata",
            f"album={album}",
            str(dest),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0 and dest.is_file()


def _make_test_cover(dest: Path, color: tuple[int, int, int] = (40, 120, 210)) -> Path:
    img = Image.new("RGB", (200, 200), color=color)
    img.save(dest, format="PNG")
    return dest


class _DummyParentWindow(Adw.ApplicationWindow):
    """Minimal parent window exposing _prefs and show_toast for dialog tests."""

    def __init__(self, prefs: PreferencesStore) -> None:
        super().__init__()
        self._prefs = prefs
        self.toasts: list[str] = []

    def show_toast(self, msg: str) -> None:
        self.toasts.append(msg)


class AuditEndToEndTests(unittest.TestCase):
    """Exercise every metadata editor, batch online apply mode, and GTK markup edge case."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="rondino-audit-")
        self.root = Path(self._tmp.name)
        self.music_dir = self.root / "Rock & Roll <Live>"
        self.music_dir.mkdir(parents=True)
        self.managed_dir = self.root / "RondinoManaged"
        self.managed_dir.mkdir(parents=True)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir(parents=True)
        self.cache_dir = self.root / "cache"
        self.cache_dir.mkdir(parents=True)

        self._patches = [
            patch("rondino.library.GLib.get_user_config_dir", return_value=str(self.data_dir)),
            patch("rondino.preferences.GLib.get_user_config_dir", return_value=str(self.data_dir)),
            patch("rondino.scanner.GLib.get_user_cache_dir", return_value=str(self.cache_dir)),
            patch("rondino.online_metadata.GLib.get_user_cache_dir", return_value=str(self.cache_dir)),
        ]
        for p in self._patches:
            p.start()

        self.cover_a = _make_test_cover(self.root / "cover_a.png", (20, 100, 200))
        self.cover_b = _make_test_cover(self.root / "cover_b.png", (210, 60, 40))

        self.mp3_path = self.music_dir / "01 - Flower & Hurricane.mp3"
        self.flac_path = self.music_dir / "02 - Thunder & Rain.flac"
        self.has_ffmpeg = _make_test_audio(
            self.mp3_path,
            title="Flower & Hurricane",
            artist="King Gizzard & the Lizard Wizard",
            album="Live & Loud <2025>",
        ) and _make_test_audio(
            self.flac_path,
            title="Thunder & Rain",
            artist="King Gizzard & the Lizard Wizard",
            album="Live & Loud <2025>",
        )

        self.prefs = PreferencesStore()
        self.prefs.music_folders = [str(self.music_dir)]
        self.prefs.write_tags_to_files = False

        self.lib = LibraryManager(
            music_dirs=[self.music_dir],
            managed_dir=self.managed_dir,
            auto_sync_on_startup=False,
        )
        if self.has_ffmpeg:
            self.lib.rescan()
        else:
            t1 = Track(
                track_id="trk-1",
                title="Flower & Hurricane",
                artist="King Gizzard & the Lizard Wizard",
                album="Live & Loud <2025>",
                album_id="alb-1",
                duration=210,
                uri=self.mp3_path.as_uri(),
                cover_path=str(self.cover_a),
            )
            alb = Album(
                album_id="alb-1",
                title="Live & Loud <2025>",
                artist="King Gizzard & the Lizard Wizard",
                year=0,
                genre="",
                cover_path=str(self.cover_a),
                tracks=[t1],
            )
            self.lib.tracks = [t1]
            self.lib.albums = [alb]
            self.lib._rebuild_lookups()

        self.win: _DummyParentWindow | None = (
            _DummyParentWindow(self.prefs) if _HAS_DISPLAY else None
        )

    def tearDown(self) -> None:
        self.lib.shutdown()
        if self.win is not None:
            self.win.close()
        _drain_main_loop(5)
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def _require_display(self) -> _DummyParentWindow:
        if not _HAS_DISPLAY or self.win is None:
            self.skipTest("No display available for GTK widget test")
        return self.win

    def test_batch_online_apply_lyrics_preserves_cover_and_saves(self) -> None:
        """Regression test for online_metadata_dialog.py:945 TypeError on applying lyrics."""
        win = self._require_display()
        trk = self.lib.tracks[0]
        # Give track a cover first so we verify lyrics apply does NOT wipe it!
        self.lib.update_tracks_metadata_batch(
            [trk], cover_path=str(self.cover_a), write_to_file=False
        )
        saved_cover = trk.cover_path
        self.assertTrue(saved_cover and Path(saved_cover).is_file())

        toasts: list[str] = []
        with patch.object(BatchOnlineMetadataDialog, "_start_batch_worker", return_value=False):
            dlg = BatchOnlineMetadataDialog(
                parent=win,
                library=self.lib,
                prefs=self.prefs,
                mode="lyrics",
                on_toast=toasts.append,
            )
        raw_lrc = "[00:01.00] Hello world\n[00:04.50] Second line"
        dlg._append_preview_item(
            _BatchPreviewItem(
                key=trk.track_id,
                title=f"{trk.title} — {trk.artist}",
                summary="Letra sincronizada (.lrc)",
                source="LRCLIB",
                image_path="",
                payload=(trk, raw_lrc),
            )
        )
        dlg._on_apply_selected(dlg._apply_btn)
        _drain_main_loop()

        self.assertEqual(len(trk.synced_lyrics), 2)
        self.assertEqual(trk.synced_lyrics[0][1], "Hello world")
        self.assertEqual(trk.cover_path, saved_cover, "Applying lyrics must never wipe cover art!")
        self.assertEqual(
            toasts,
            [n_("Lyrics saved for {count} track", "Lyrics saved for {count} tracks", 1).format(count=1)],
        )

        # Verify persistence across metadata store reload
        meta_file = self.data_dir / "rondino" / "metadata.json"
        self.assertTrue(meta_file.is_file())
        self.assertIn("Hello world", meta_file.read_text(encoding="utf-8"))

    def test_batch_online_apply_albums_and_artists(self) -> None:
        """Exercise BatchOnlineMetadataDialog._on_apply_selected for both albums & artists."""
        self._require_display()
        alb = self.lib.albums[0]
        trk = alb.tracks[0]
        # Simulate previously removed cover to verify cover_removed gets cleared!
        self.lib._persist_track_override(trk, cover_removed=True)
        self.lib._save_metadata_store()

        toasts: list[str] = []
        with patch.object(BatchOnlineMetadataDialog, "_start_batch_worker", return_value=False):
            dlg_alb = BatchOnlineMetadataDialog(
                parent=self.win,
                library=self.lib,
                prefs=self.prefs,
                mode="albums",
                on_toast=toasts.append,
            )
        dlg_alb._append_preview_item(
            _BatchPreviewItem(
                key=alb.album_id,
                title=f"{alb.title} — {alb.artist}",
                summary="Capa HD • Ano: 2025 • Gênero: Rock",
                source="iTunes",
                image_path=str(self.cover_b),
                payload=(
                    alb,
                    {
                        "cover_path": str(self.cover_b),
                        "year": 2025,
                        "genre": "Rock",
                        "content_rating": "clean",
                    },
                ),
            )
        )
        dlg_alb._on_apply_selected(dlg_alb._apply_btn)
        _drain_main_loop()

        self.assertEqual(alb.year, 2025)
        self.assertEqual(alb.genre, "Rock")
        self.assertEqual(trk.content_rating, "clean")
        self.assertTrue(trk.cover_path and Path(trk.cover_path).is_file())
        ov = self.lib._meta_store["tracks"].get(trk.uri, {})
        self.assertFalse(ov.get("cover_removed", False))
        self.assertEqual(
            toasts,
            [n_("{count} album updated", "{count} albums updated", 1).format(count=1)],
        )

        # Artists mode
        art_toasts: list[str] = []
        with patch.object(BatchOnlineMetadataDialog, "_start_batch_worker", return_value=False):
            dlg_art = BatchOnlineMetadataDialog(
                parent=self.win,
                library=self.lib,
                prefs=self.prefs,
                mode="artists",
                on_toast=art_toasts.append,
            )
        dlg_art._append_preview_item(
            _BatchPreviewItem(
                key=alb.artist,
                title=alb.artist,
                summary="Foto oficial HD • Biografia",
                source="Deezer + Wikipédia",
                image_path=str(self.cover_a),
                payload=(alb.artist, str(self.cover_a), "Banda australiana de rock psicodélico."),
            )
        )
        dlg_art._on_apply_selected(dlg_art._apply_btn)
        _drain_main_loop()

        prof = self.lib.get_artist_profile(alb.artist)
        self.assertTrue(prof["photo_path"] and Path(prof["photo_path"]).is_file())
        self.assertIn("psicodélico", prof["description"])
        self.assertEqual(
            art_toasts,
            [n_("{count} artist updated", "{count} artists updated", 1).format(count=1)],
        )

    def test_track_info_batch_edit_and_artist_dialogs_full_save(self) -> None:
        """Instantiate & save TrackInfoDialog, BatchTrackEditDialog, ArtistEditorDialog with &/< names."""
        self._require_display()
        trk = self.lib.tracks[0]
        alb = self.lib.albums[0]

        # 1. TrackInfoDialog + online candidate apply + Save
        saved_tracks: list[Track] = []
        ti = TrackInfoDialog(
            parent=self.win,
            track=trk,
            library=self.lib,
            on_saved=saved_tracks.append,
            write_tags_default=False,
        )
        ti._on_online_metadata_applied(
            TrackMetadataCandidate(
                source="iTunes",
                title="Flower & Hurricane",
                artist="King Gizzard & the Lizard Wizard",
                album="Live & Loud <2025>",
                genre="Psychedelic Rock",
                year=2025,
                track_number=3,
                disc_number=1,
                content_rating="explicit",
            ),
            str(self.cover_b),
            {"cover", "genre_year", "track_num", "rating"},
        )
        ti._lyrics_buffer.set_text("[00:02.00] Line one")
        ti._on_star_clicked(ti._star_buttons[4], 5)
        ti._start_enable_row.set_active(True)
        ti._start_entry_row.set_text("0:05")
        ti._remember_pos_row.set_active(True)
        ti._skip_shuffle_row.set_active(True)
        ti._on_save_clicked(ti._save_btn)
        _drain_main_loop()

        self.assertEqual(len(saved_tracks), 1)
        self.assertEqual(trk.genre, "Psychedelic Rock")
        self.assertEqual(trk.year, 2025)
        self.assertEqual(trk.content_rating, "explicit")
        self.assertEqual(trk.rating, 5)
        self.assertAlmostEqual(trk.start_time, 5.0)
        self.assertTrue(trk.remember_position)
        self.assertTrue(trk.skip_when_shuffling)
        self.assertEqual(trk.synced_lyrics[0][1], "Line one")

        # 2. BatchTrackEditDialog with '&' and '<' in title_hint + online apply + clear rating
        batch_toasts: list[str] = []
        be = BatchTrackEditDialog(
            parent=self.win,
            library=self.lib,
            tracks=alb.tracks,
            title_hint=alb.title,
            on_toast=batch_toasts.append,
        )
        be._on_online_album_applied(
            TrackMetadataCandidate(
                source="Deezer",
                album=alb.title,
                artist=alb.artist,
                genre="Garage Rock",
                year=2024,
                content_rating="clean",
            ),
            str(self.cover_a),
            {"cover", "genre_year", "rating"},
        )
        be._on_save(Gtk.Button())
        _drain_main_loop()

        self.assertEqual(trk.genre, "Garage Rock")
        self.assertEqual(trk.year, 2024)
        self.assertEqual(trk.content_rating, "clean")

        # Re-open BatchTrackEditDialog and verify "clean" (index 2) is pre-selected, then clear to None
        be2 = BatchTrackEditDialog(
            parent=self.win,
            library=self.lib,
            tracks=alb.tracks,
            title_hint=alb.title,
        )
        self.assertEqual(be2._rating_row.get_selected(), 2)
        be2._rating_row.set_selected(0)
        be2._rating_check.set_active(True)
        be2._on_save(Gtk.Button())
        _drain_main_loop()
        self.assertIsNone(trk.content_rating)

        # 3. ArtistEditorDialog + online apply + Save
        saved_artists: list[str] = []
        ae = ArtistEditorDialog(
            parent=self.win,
            artist_name=alb.artist,
            fallback_album=alb,
            library=self.lib,
            on_saved=saved_artists.append,
        )
        ae._on_online_artist_applied(
            ArtistInfoCandidate(
                source="Deezer + Wikipédia",
                name=alb.artist,
                bio="Descrição atualizada com & e símbolos.",
            ),
            str(self.cover_b),
            {"photo", "bio"},
        )
        ae._on_save_clicked(ae._save_btn)
        _drain_main_loop()
        self.assertEqual(saved_artists, [alb.artist])
        self.assertIn("Descrição atualizada", self.lib.get_artist_profile(alb.artist)["description"])

    def test_playlist_smart_prefs_and_maintenance_dialogs_with_ampersand(self) -> None:
        """Exercise PlaylistEditorDialog, SmartPlaylistDialog, PreferencesDialog, MaintenanceDialog."""
        self._require_display()
        # PlaylistEditorDialog
        created: list[tuple] = []
        pdlg = PlaylistEditorDialog(
            parent=self.win,
            playlist=None,
            on_save=lambda *args: created.append(args),
        )
        pdlg._name_row.set_text("Rock & Roll <Clássicos>")
        pdlg._on_save_clicked()
        self.assertEqual(created[0][0], "Rock & Roll <Clássicos>")

        # SmartPlaylistDialog
        smart_created: list[tuple] = []
        sdlg = SmartPlaylistDialog(
            parent=self.win,
            library=self.lib,
            playlist=None,
            on_save=lambda *args: smart_created.append(args),
        )
        sdlg._name_row.set_text("Lossless & Favoritas")
        sdlg._on_save_clicked()
        self.assertEqual(smart_created[0][0], "Lossless & Favoritas")

        # PreferencesDialog with '&' folder path + search across all 3 tabs
        pref_dlg = PreferencesDialog(
            parent=self.win,
            prefs=self.prefs,
            on_folders_changed=lambda *_a: None,
            library=self.lib,
        )
        pref_dlg._search_entry.set_text("lrclib")
        _drain_main_loop()
        pref_dlg._search_entry.set_text("equalizador")
        _drain_main_loop()
        pref_dlg._search_entry.set_text("")
        _drain_main_loop()
        pref_dlg.close()

        # LibraryMaintenanceDialog with '&' and '<' in duplicate & missing entries
        mdlg = LibraryMaintenanceDialog(parent=self.win, library=self.lib)
        mdlg._populate_duplicates([list(self.lib.tracks)])
        mdlg._populate_missing(
            [
                {
                    "uri": "file:///tmp/King%20Gizzard%20%26%20Lizard.mp3",
                    "path": "/tmp/King Gizzard & Lizard <Demo>.mp3",
                    "label": "Flower & Hurricane — King Gizzard & Lizard",
                    "sources": ["Histórico", "Pulos"],
                }
            ]
        )
        mdlg.close()

    def test_real_disk_tag_writer_mp3_and_flac(self) -> None:
        """Write tags, lyrics, cover, and clear rating/lyrics on real MP3 & FLAC via ffmpeg."""
        if not self.has_ffmpeg:
            self.skipTest("ffmpeg not available")

        for trk in self.lib.tracks:
            trk.genre = "Psychedelic Rock"
            trk.year = 2025
            trk.content_rating = "explicit"
            trk.cover_path = str(self.cover_b)
            trk.synced_lyrics = [(1.5, "First verse & chorus"), (4.0, "Second verse")]
            ok, msg = write_track_tags_to_file(trk)
            self.assertTrue(ok, f"write_track_tags_to_file failed for {trk.uri}: {msg}")

            # Verify sidecar .lrc was written cleanly
            audio_p = Path(Gio.File.new_for_uri(trk.uri).get_path())
            lrc_p = audio_p.with_suffix(".lrc")
            self.assertTrue(lrc_p.is_file())
            self.assertIn("First verse & chorus", lrc_p.read_text(encoding="utf-8"))

            # Re-discover from disk and verify genre, year, explicit rating survived!
            rediscovered = discover_audio_file(audio_p)
            self.assertIsNotNone(rediscovered)
            assert rediscovered is not None
            self.assertEqual(rediscovered.genre, "Psychedelic Rock")
            self.assertEqual(rediscovered.year, 2025)
            self.assertEqual(rediscovered.content_rating, "explicit")

            # Now clear rating + lyrics on disk and verify rating clears cleanly!
            trk.content_rating = None
            trk.synced_lyrics = []
            trk.plain_lyrics = ""
            lrc_p.unlink(missing_ok=True)
            ok2, msg2 = write_track_tags_to_file(trk)
            self.assertTrue(ok2, f"Clear tags failed for {trk.uri}: {msg2}")
            rediscovered2 = discover_audio_file(audio_p)
            self.assertIsNotNone(rediscovered2)
            assert rediscovered2 is not None
            self.assertIsNone(rediscovered2.content_rating)

    def test_musicbrainz_lucene_escaping(self) -> None:
        self.assertEqual(_escape_lucene('Say "Hello" \\ World'), "Say  Hello    World")

    def test_multi_select_songs_table_and_batch_removal(self) -> None:
        """Exercise SongsTable Gtk.MultiSelection, rubberband, Ctrl+A/Esc, and batch queue/library removal."""
        self._require_display()
        from rondino.player import PlayerController
        from rondino.widgets.songs_view import SongsTable

        player = PlayerController()
        try:
            table = SongsTable(player=player, library=self.lib)
            table.set_tracks(self.lib.tracks)
            self.assertTrue(table._column_view.get_enable_rubberband())

            # Select all & verify Bitset extraction
            table.select_all()
            selected = table.get_selected_tracks()
            self.assertEqual(len(selected), len(self.lib.tracks))
            self.assertEqual(table.get_selected_count(), len(self.lib.tracks))

            # Clear selection
            table.clear_selection()
            self.assertEqual(table.get_selected_count(), 0)

            # Queue playback & atomic batch queue removal
            player.set_queue(list(self.lib.tracks), start_index=0, autoplay=False)
            self.assertEqual(len(player.queue), len(self.lib.tracks))
            player.remove_tracks_from_queue({t.track_id for t in self.lib.tracks})
            self.assertEqual(len(player.queue), 0)
            self.assertIsNone(player.current_track)

            # Remove all tracks from library keeping external files on disk
            removed_n, msg = self.lib.remove_tracks_from_library(
                list(self.lib.tracks), trash_file=False
            )
            self.assertEqual(removed_n, len(selected))
            self.assertEqual(len(self.lib.tracks), 0)
            self.assertEqual(len(self.lib.albums), 0)
            self.assertTrue(self.mp3_path.is_file())
            self.assertTrue(
                "removed" in msg.casefold() or "removidas" in msg.casefold(),
                msg,
            )
        finally:
            player.shutdown()

    def test_albums_view_multi_select_and_album_deletion(self) -> None:
        """Exercise AlbumsView Ctrl/Shift multi-select, select-all, rubberband, and album removal."""
        self._require_display()
        from rondino.player import PlayerController
        from rondino.widgets.albums_view import AlbumsView
        from rondino.scanner import group_tracks_into_albums

        player = PlayerController()
        try:
            t1 = Track("id-1", "S1", "Art A", "Album 1", "a1", 180, uri="file:///tmp/alb1_1.mp3")
            t2 = Track("id-2", "S2", "Art B", "Album 2", "a2", 200, uri="file:///tmp/alb2_1.mp3")
            t3 = Track("id-3", "S3", "Art C", "Album 3", "a3", 210, uri="file:///tmp/alb3_1.mp3")
            self.lib.tracks = [t1, t2, t3]
            self.lib.albums = group_tracks_into_albums(self.lib.tracks)
            self.lib._rebuild_lookups()

            view = AlbumsView(
                albums=self.lib.albums,
                library=self.lib,
                player=player,
            )
            view._populate_cards()
            _drain_main_loop()
            self.assertEqual(len(view._cards), 3)

            # Ctrl+click selects first album without opening detail
            alb0 = view._cards[0].album
            alb2 = view._cards[2].album
            view._on_card_clicked(alb0, Gdk.ModifierType.CONTROL_MASK)
            self.assertEqual([a.album_id for a in view.get_selected_albums()], [alb0.album_id])
            self.assertEqual(view.visible_page_name, "grid")

            # Shift+click selects contiguous range 0..2
            view._on_card_clicked(alb2, Gdk.ModifierType.SHIFT_MASK)
            self.assertEqual(len(view.get_selected_albums()), 3)

            # Ctrl+click middle card toggles it off -> 2 left
            alb1 = view._cards[1].album
            view._on_card_clicked(alb1, Gdk.ModifierType.CONTROL_MASK)
            self.assertEqual(len(view.get_selected_albums()), 2)

            # Escape / clear_selection resets cleanly
            view.clear_selection()
            self.assertEqual(len(view.get_selected_albums()), 0)

            # Select all visible
            view.select_all_visible()
            self.assertEqual(len(view.get_selected_albums()), 3)

            # Open detail of album 0, then remove it from library -> returns cleanly to grid
            view._open_album_detail(alb0)
            self.assertEqual(view.visible_page_name, "detail")
            self.lib.remove_tracks_from_library(alb0.tracks, trash_file=False)
            view.set_albums(self.lib.albums)
            self.assertEqual(view.visible_page_name, "grid")
            self.assertEqual(len(self.lib.albums), 2)
        finally:
            player.shutdown()

    def test_word_and_syllable_lyrics_parsers_renderer_and_prefs(self) -> None:
        """Exercise Enhanced LRC, TTML, LRCMUX parsers, Preferences, and LyricsPanel karaoke widget."""
        from rondino.lrclib import _parse_lrcmux_payload
        from rondino.player import PlayerController
        from rondino.scanner import format_lrc_rich, parse_lrc_rich, parse_ttml_lyrics
        from rondino.widgets.lyrics_view import LyricsPanel

        # 1. TTML with syllable splits + translation ignored
        ttml = """<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttm="http://www.w3.org/ns/ttml#metadata">
          <body><div>
            <p begin="0:27.400" end="0:29.000">
              <span begin="0:27.400" end="0:27.600">I</span> <span begin="0:27.600" end="0:28.100">been</span> <span begin="0:28.100" end="0:28.500">cal</span><span begin="0:28.500" end="0:29.000">ling</span>
              <span ttm:role="x-translation">Eu estive ligando</span>
            </p>
          </div></body>
        </tt>"""
        synced, words, plain = parse_ttml_lyrics(ttml)
        self.assertEqual(plain, "")
        self.assertEqual(len(synced), 1)
        self.assertEqual(synced[0][1], "I been calling")
        self.assertEqual(len(words[0]), 4)
        self.assertEqual([w[2] for w in words[0]], ["I ", "been ", "cal", "ling"])

        # Round-trip through Enhanced LRC text
        elrc = format_lrc_rich(synced, words)
        self.assertIn("<00:28.10>cal<00:28.50>ling<00:29.00>", elrc)
        s2, w2, p2 = parse_lrc_rich(elrc)
        self.assertEqual(p2, "")
        self.assertEqual(s2[0][1], "I been calling")
        self.assertEqual([w[2] for w in w2[0]], ["I ", "been ", "cal", "ling"])
        self.assertAlmostEqual(w2[0][-1][1], 29.0, places=2)

        # 2. LRCMUX JSON payload
        mux_lrc, mux_plain, mux_is_word = _parse_lrcmux_payload(
            {
                "lines": [
                    {
                        "text": "Hello world",
                        "start": 1000,
                        "end": 2500,
                        "words": [
                            {"text": "Hello ", "start": 1000, "end": 1600},
                            {"text": "world", "start": 1600, "end": 2500},
                        ],
                    }
                ]
            }
        )
        self.assertTrue(mux_is_word)
        self.assertEqual(mux_plain, "")
        ms, mw, _mp = parse_lrc_rich(mux_lrc)
        self.assertEqual(ms[0][1], "Hello world")
        self.assertEqual([w[2] for w in mw[0]], ["Hello ", "world"])

        # 3. Preferences persistence for new word-lyrics services
        self.prefs.service_betterlyrics = False
        self.prefs.service_unison = True
        self.prefs.service_lrcmux = False
        reloaded = PreferencesStore()
        self.assertFalse(reloaded.service_betterlyrics)
        self.assertTrue(reloaded.service_unison)
        self.assertFalse(reloaded.service_lrcmux)
        self.assertTrue(reloaded.has_any_lyrics_service)
        self.assertTrue(reloaded.has_any_word_lyrics_service)

        # 4. Library persistence + LyricsPanel karaoke widget (and mode badge removed!)
        trk = self.lib.tracks[0]
        self.lib.update_track_lyrics(
            trk, s2, "", word_synced_lyrics=w2, write_to_file=False
        )
        self.assertTrue(trk.has_word_synced_lyrics)

        if _HAS_DISPLAY:
            player = PlayerController()
            try:
                panel = LyricsPanel(player=player, library=self.lib, show_header=True)
                self.assertFalse(hasattr(panel, "_mode_badge"))
                panel._render_track(trk)
                self.assertEqual(len(panel._synced_lines), 1)
                lbl = panel._synced_lines[0][3]
                self.assertTrue(lbl.has_word_timing)
                lbl.set_active_time(True, 28.3)
            finally:
                player.shutdown()


if __name__ == "__main__":
    unittest.main()
