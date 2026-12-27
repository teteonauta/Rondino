"""GStreamer dual-deck audio playback engine with Gapless, Crossfade, ReplayGain, EQ, and Sleep Timer."""

from __future__ import annotations

from collections import deque
import logging
import math
import random
import threading
import time

import gi

gi.require_version("GLib", "2.0")
gi.require_version("GObject", "2.0")
gi.require_version("Gst", "1.0")
from gi.repository import GLib, GObject, Gst

from rondino.audio_effects import (
    CROSSFADE_MAX_SECONDS,
    CROSSFADE_MIN_SECONDS,
    REPLAYGAIN_MODE_IDS,
    normalize_eq_bands,
)
from rondino.models import Track

logger = logging.getLogger(__name__)

REPEAT_MODES: tuple[str, ...] = ("off", "all", "one")

# GstPlayFlags: pure audio + soft-volume (skips decoding embedded cover art as video streams,
# preventing video-chain teardown stalls during gapless track transitions)
_GST_PLAY_FLAG_AUDIO = 1 << 1
_GST_PLAY_FLAG_SOFT_VOLUME = 1 << 4
_AUDIO_ONLY_PLAY_FLAGS = _GST_PLAY_FLAG_AUDIO | _GST_PLAY_FLAG_SOFT_VOLUME


class _AudioDeck:
    """Single GStreamer playbin deck with configurable ReplayGain + 10-band EQ audio-filter."""

    def __init__(
        self,
        deck_name: str,
        *,
        on_eos,
        on_error,
        on_stream_start,
        on_about_to_finish,
    ) -> None:
        self.deck_name = deck_name
        self.playbin = Gst.ElementFactory.make("playbin", f"rondino-{deck_name}")
        self.bus: Gst.Bus | None = None
        self.eq: Gst.Element | None = None
        self.rgvolume: Gst.Element | None = None
        self.rglimiter: Gst.Element | None = None
        self.awaiting_initial_stream_start: bool = False
        self._filter_sound_check: bool | None = None
        self._filter_album_mode: bool = False
        self._current_uri: str = ""

        if self.playbin is not None:
            # Pure audio-only flags: skips video/subtitle/deinterlace decoding on embedded cover art
            # so gapless about-to-finish transitions stay sample-accurate without video-sink teardown.
            self.playbin.set_property("flags", _AUDIO_ONLY_PLAY_FLAGS)
            null_vsink = Gst.ElementFactory.make("fakesink", f"rondino-null-vsink-{deck_name}")
            if null_vsink is not None:
                self.playbin.set_property("video-sink", null_vsink)
            self.playbin.set_property("volume", 0.8)
            self.playbin.connect("about-to-finish", lambda _pb: on_about_to_finish(self))

            bus = self.playbin.get_bus()
            if bus is not None:
                self.bus = bus
                bus.add_signal_watch()
                bus.connect("message::eos", lambda _b, _m: on_eos(self))
                bus.connect("message::error", lambda _b, msg: on_error(self, msg))
                bus.connect("message::stream-start", lambda _b, _m: on_stream_start(self))

    def build_audio_filter(
        self,
        *,
        sound_check: bool,
        album_mode: bool,
        eq_enabled: bool,
        eq_bands: list[float],
    ) -> None:
        """Create and attach the GStreamer audio-filter bin for ReplayGain + 10-band EQ."""
        if self.playbin is None:
            return

        fbin = Gst.Bin.new(f"rondino-filter-{self.deck_name}")
        chain: list[Gst.Element] = []

        conv_in = Gst.ElementFactory.make("audioconvert", None)
        if conv_in is not None:
            chain.append(conv_in)

        rgvol: Gst.Element | None = None
        rglim: Gst.Element | None = None
        if sound_check:
            rgvol = Gst.ElementFactory.make("rgvolume", None)
            if rgvol is not None:
                rgvol.set_property("album-mode", bool(album_mode))
                rgvol.set_property("headroom", 6.0)
                rgvol.set_property("pre-amp", 0.0)
                rgvol.set_property("fallback-gain", -2.0)
                chain.append(rgvol)
            else:
                logger.warning("Plugin GStreamer 'rgvolume' não encontrado; ReplayGain indisponível.")

            rglim = Gst.ElementFactory.make("rglimiter", None)
            if rglim is not None:
                rglim.set_property("enabled", True)
                chain.append(rglim)

        eq = Gst.ElementFactory.make("equalizer-10bands", None)
        if eq is not None:
            gains = eq_bands if eq_enabled else [0.0] * 10
            for idx in range(10):
                eq.set_property(f"band{idx}", float(gains[idx]))
            chain.append(eq)
        else:
            logger.warning("Plugin GStreamer 'equalizer-10bands' não encontrado; equalizador indisponível.")

        conv_out = Gst.ElementFactory.make("audioconvert", None)
        if conv_out is not None and len(chain) > 0:
            chain.append(conv_out)

        resampler = Gst.ElementFactory.make("audioresample", None)
        if resampler is not None and len(chain) > 0:
            chain.append(resampler)

        if not chain:
            self.eq = None
            self.rgvolume = None
            self.rglimiter = None
            self.playbin.set_property("audio-filter", None)
            self._filter_sound_check = sound_check
            self._filter_album_mode = album_mode
            return

        for elem in chain:
            fbin.add(elem)
        linked_ok = True
        for i in range(len(chain) - 1):
            if not chain[i].link(chain[i + 1]):
                linked_ok = False
                logger.warning(
                    "Falha ao conectar filtro de áudio %s -> %s",
                    chain[i].get_name(),
                    chain[i + 1].get_name(),
                )
                break

        if not linked_ok:
            self.eq = None
            self.rgvolume = None
            self.rglimiter = None
            self.playbin.set_property("audio-filter", None)
            return

        sink_pad = chain[0].get_static_pad("sink")
        src_pad = chain[-1].get_static_pad("src")
        if sink_pad is not None and src_pad is not None:
            fbin.add_pad(Gst.GhostPad.new("sink", sink_pad))
            fbin.add_pad(Gst.GhostPad.new("src", src_pad))
            self.playbin.set_property("audio-filter", fbin)
            self.eq = eq
            self.rgvolume = rgvol
            self.rglimiter = rglim
            self._filter_sound_check = sound_check
            self._filter_album_mode = album_mode

    def apply_equalizer(self, enabled: bool, bands: list[float]) -> None:
        if self.eq is None:
            return
        gains = bands if enabled else [0.0] * 10
        for idx in range(10):
            self.eq.set_property(f"band{idx}", float(gains[idx]))

    def apply_replaygain_mode(self, album_mode: bool) -> None:
        self._filter_album_mode = bool(album_mode)
        if self.rgvolume is not None:
            self.rgvolume.set_property("album-mode", bool(album_mode))

    def set_uri(self, uri: str) -> None:
        self._current_uri = uri
        if self.playbin is not None:
            self.playbin.set_property("uri", uri)

    def set_volume(self, volume: float) -> None:
        if self.playbin is not None:
            self.playbin.set_property("volume", max(0.0, min(1.0, float(volume))))

    def set_state(self, state: Gst.State) -> None:
        if self.playbin is not None:
            self.playbin.set_state(state)

    def stop(self) -> None:
        self.awaiting_initial_stream_start = False
        self._current_uri = ""
        if self.playbin is not None:
            self.playbin.set_state(Gst.State.NULL)

    def seek(self, position_seconds: float) -> None:
        if self.playbin is not None:
            self.playbin.seek_simple(
                Gst.Format.TIME,
                Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
                int(max(0.0, position_seconds) * Gst.SECOND),
            )

    def query_position(self) -> tuple[bool, int]:
        if self.playbin is None:
            return False, 0
        return self.playbin.query_position(Gst.Format.TIME)

    def query_duration(self) -> tuple[bool, int]:
        if self.playbin is None:
            return False, 0
        return self.playbin.query_duration(Gst.Format.TIME)

    def shutdown(self) -> None:
        self.stop()
        if self.bus is not None:
            try:
                self.bus.remove_signal_watch()
            except Exception:
                pass
            self.bus = None


class PlayerController(GObject.Object):
    """Manages audio playback via dual GStreamer playbin decks with Apple Music semantics.

    Features:
    - Real local URIs via GStreamer + timer-driven simulation for mock tracks
    - Gapless playback (`about-to-finish` + `stream-start`)
    - Smooth equal-power dual-deck Crossfade (1..12 seconds)
    - Sound Check / ReplayGain (`rgvolume` + `rglimiter`, track or album mode)
    - Live 10-band Equalizer (`equalizer-10bands`)
    - Sleep Timer (countdown with smooth fade-out, or end-of-current-track)
    - Shuffle, Repeat (off/all/one), Play Next, Play Later, and scrub holding
    """

    __gsignals__ = {
        "track-changed": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "track-played": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "track-skipped": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "track-position-saved": (GObject.SignalFlags.RUN_FIRST, None, (object, float)),
        "state-changed": (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
        "progress-changed": (GObject.SignalFlags.RUN_FIRST, None, (float, float)),
        "volume-changed": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
        "queue-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "shuffle-changed": (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
        "repeat-changed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "seeked": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
        "sleep-timer-changed": (GObject.SignalFlags.RUN_FIRST, None, (int, bool)),
        "sleep-timer-triggered": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self) -> None:
        super().__init__()
        if not Gst.is_initialized():
            Gst.init(None)

        # Audio processing settings
        self._gapless_enabled: bool = True
        self._crossfade_enabled: bool = False
        self._crossfade_seconds: int = 4
        self._sound_check_enabled: bool = False
        self._replaygain_mode: str = "track"  # "track" | "album"
        self._eq_enabled: bool = False
        self._eq_bands: list[float] = [0.0] * 10

        # Dual decks for seamless gapless & equal-power crossfade
        self._deck_a = _AudioDeck(
            "deck-a",
            on_eos=self._on_deck_eos,
            on_error=self._on_deck_error,
            on_stream_start=self._on_deck_stream_start,
            on_about_to_finish=self._on_deck_about_to_finish,
        )
        self._deck_b = _AudioDeck(
            "deck-b",
            on_eos=self._on_deck_eos,
            on_error=self._on_deck_error,
            on_stream_start=self._on_deck_stream_start,
            on_about_to_finish=self._on_deck_about_to_finish,
        )
        self._active_deck: _AudioDeck = self._deck_a
        self._standby_deck: _AudioDeck = self._deck_b

        # Playback queue & state
        self._original_queue: list[Track] = []
        self._queue: list[Track] = []
        self._played_history: list[Track] = []
        self._current_index: int = -1
        self._is_playing: bool = False
        self._shuffle: bool = False
        self._repeat_mode: str = "off"
        self._volume: float = 0.8
        self._position: float = 0.0
        self._duration: float = 0.0
        self._mock_mode: bool = False
        self._scrubbing: bool = False
        self._seek_guard_until: float = 0.0
        self._played_elapsed: float = 0.0
        self._play_counted: bool = False
        self._last_tick: float = 0.0
        self._tick_source_id: int = 0

        # Gapless transition state (shared between streaming thread and main thread)
        self._gapless_lock = threading.Lock()
        self._gapless_pending_queue: deque[tuple[_AudioDeck, int]] = deque()
        self._gapless_pending_index: int | None = None
        self._gapless_pending_deck: _AudioDeck | None = None
        self._gapless_stale_queued: bool = False

        # Crossfade state
        self._crossfade_active: bool = False
        self._crossfade_start_time: float = 0.0
        self._crossfade_duration: float = 0.0
        self._crossfade_outgoing: _AudioDeck | None = None
        self._crossfade_timer_id: int = 0

        # Sleep Timer state
        self._sleep_remaining: int = 0  # seconds
        self._sleep_preset_minutes: int = 0
        self._sleep_end_of_track: bool = False
        self._sleep_timer_id: int = 0
        self._sleep_fade_timer_id: int = 0
        self._sleep_fade_start: float = 0.0

        self._rebuild_deck_filters(preserve_playback=False)

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def current_track(self) -> Track | None:
        if 0 <= self._current_index < len(self._queue):
            return self._queue[self._current_index]
        return None

    @property
    def current_index(self) -> int:
        return self._current_index

    @property
    def queue(self) -> list[Track]:
        return list(self._queue)

    @property
    def upcoming_tracks(self) -> list[tuple[int, Track]]:
        """Return (queue_index, Track) pairs after the currently playing track."""
        if self._current_index < 0:
            return []
        return [
            (idx, self._queue[idx])
            for idx in range(self._current_index + 1, len(self._queue))
        ]

    @property
    def played_history(self) -> list[Track]:
        """Return recently played tracks in this session (most recent first)."""
        return list(self._played_history)

    def clear_history(self) -> None:
        if self._played_history:
            self._played_history.clear()
            self.emit("queue-changed")

    def _record_session_history(self, track: Track | None) -> None:
        if track is None:
            return
        if self._played_history and self._played_history[0].track_id == track.track_id:
            return
        self._played_history.insert(0, track)
        if len(self._played_history) > 30:
            self._played_history = self._played_history[:30]

    @property
    def is_playing(self) -> bool:
        return self._is_playing

    @property
    def shuffle(self) -> bool:
        return self._shuffle

    @property
    def repeat_mode(self) -> str:
        return self._repeat_mode

    @property
    def position(self) -> float:
        return self._position

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def volume(self) -> float:
        return self._volume

    @property
    def gapless_enabled(self) -> bool:
        return self._gapless_enabled

    @property
    def crossfade_enabled(self) -> bool:
        return self._crossfade_enabled

    @property
    def crossfade_seconds(self) -> int:
        return self._crossfade_seconds

    @property
    def sound_check_enabled(self) -> bool:
        return self._sound_check_enabled

    @property
    def replaygain_mode(self) -> str:
        return self._replaygain_mode

    @property
    def eq_enabled(self) -> bool:
        return self._eq_enabled

    @property
    def eq_bands(self) -> list[float]:
        return list(self._eq_bands)

    @property
    def sleep_timer_remaining(self) -> int:
        return self._sleep_remaining

    @property
    def sleep_timer_preset_minutes(self) -> int:
        return self._sleep_preset_minutes

    @property
    def sleep_timer_end_of_track(self) -> bool:
        return self._sleep_end_of_track

    @property
    def sleep_timer_active(self) -> bool:
        return self._sleep_end_of_track or self._sleep_remaining > 0

    # ------------------------------------------------------------------
    # Audio Settings (Gapless, Crossfade, ReplayGain/Sound Check, EQ)
    # ------------------------------------------------------------------

    def set_gapless_enabled(self, enabled: bool) -> None:
        self._gapless_enabled = bool(enabled)
        if not self._gapless_enabled:
            self._clear_gapless_pending()

    def set_crossfade(self, enabled: bool, seconds: int | None = None) -> None:
        self._crossfade_enabled = bool(enabled)
        if seconds is not None:
            self._crossfade_seconds = max(
                CROSSFADE_MIN_SECONDS, min(CROSSFADE_MAX_SECONDS, int(seconds))
            )
        if self._crossfade_enabled:
            self._clear_gapless_pending()

    def set_sound_check(self, enabled: bool, replaygain_mode: str | None = None) -> None:
        new_enabled = bool(enabled)
        new_mode = (
            replaygain_mode
            if replaygain_mode in REPLAYGAIN_MODE_IDS
            else self._replaygain_mode
        )
        enabled_changed = new_enabled != self._sound_check_enabled
        mode_changed = new_mode != self._replaygain_mode
        self._sound_check_enabled = new_enabled
        self._replaygain_mode = new_mode

        if enabled_changed:
            self._rebuild_deck_filters(preserve_playback=True)
        elif mode_changed:
            album_mode = new_mode == "album"
            self._deck_a.apply_replaygain_mode(album_mode)
            self._deck_b.apply_replaygain_mode(album_mode)

    def set_equalizer(self, enabled: bool, bands: list[float] | None = None) -> None:
        self._eq_enabled = bool(enabled)
        if bands is not None:
            self._eq_bands = normalize_eq_bands(bands)
        self._deck_a.apply_equalizer(self._eq_enabled, self._eq_bands)
        self._deck_b.apply_equalizer(self._eq_enabled, self._eq_bands)

    def set_eq_band(self, index: int, gain_db: float) -> None:
        if 0 <= index < 10:
            clamped = round(max(-12.0, min(12.0, float(gain_db))), 1)
            self._eq_bands[index] = clamped
            if self._eq_enabled:
                if self._deck_a.eq is not None:
                    self._deck_a.eq.set_property(f"band{index}", clamped)
                if self._deck_b.eq is not None:
                    self._deck_b.eq.set_property(f"band{index}", clamped)

    def apply_audio_preferences(self, prefs: object) -> None:
        """Apply persisted audio settings from PreferencesStore without interrupting startup."""
        self._gapless_enabled = bool(getattr(prefs, "gapless_playback", True))
        self._crossfade_enabled = bool(getattr(prefs, "crossfade_enabled", False))
        cf_sec = getattr(prefs, "crossfade_seconds", 4)
        self._crossfade_seconds = max(
            CROSSFADE_MIN_SECONDS, min(CROSSFADE_MAX_SECONDS, int(cf_sec))
        )
        self._sound_check_enabled = bool(getattr(prefs, "sound_check", False))
        rg_mode = str(getattr(prefs, "replaygain_mode", "track"))
        self._replaygain_mode = rg_mode if rg_mode in REPLAYGAIN_MODE_IDS else "track"
        self._eq_enabled = bool(getattr(prefs, "eq_enabled", False))
        self._eq_bands = normalize_eq_bands(getattr(prefs, "eq_bands", None))
        self._rebuild_deck_filters(preserve_playback=False)

    def _rebuild_deck_filters(self, *, preserve_playback: bool) -> None:
        """Rebuild ReplayGain + EQ audio-filter bins on both decks cleanly."""
        album_mode = self._replaygain_mode == "album"
        self._cancel_crossfade()
        self._clear_gapless_pending()

        # Standby deck is always idle -> safe to reconfigure directly
        self._standby_deck.stop()
        self._standby_deck.build_audio_filter(
            sound_check=self._sound_check_enabled,
            album_mode=album_mode,
            eq_enabled=self._eq_enabled,
            eq_bands=self._eq_bands,
        )

        # Active deck: preserve playback position if a real track is currently loaded
        track = self.current_track
        should_restore = (
            preserve_playback
            and track is not None
            and not self._mock_mode
            and bool(track.uri)
        )
        saved_pos = self._position
        was_playing = self._is_playing

        self._active_deck.stop()
        self._active_deck.build_audio_filter(
            sound_check=self._sound_check_enabled,
            album_mode=album_mode,
            eq_enabled=self._eq_enabled,
            eq_bands=self._eq_bands,
        )

        if should_restore and track is not None:
            self._active_deck.awaiting_initial_stream_start = True
            self._active_deck.set_uri(track.uri)
            self._active_deck.set_volume(self._volume)
            self._active_deck.set_state(
                Gst.State.PLAYING if was_playing else Gst.State.PAUSED
            )
            if saved_pos > 0.2:
                # Defer seek slightly so playbin reaches PAUSED/PLAYING cleanly
                target_pos = saved_pos
                expected_uri = track.uri

                def _apply_seek() -> bool:
                    cur = self.current_track
                    if cur is not None and cur.uri == expected_uri:
                        self._active_deck.seek(target_pos)
                        self._seek_guard_until = time.monotonic() + 0.35
                    return False

                GLib.timeout_add(80, _apply_seek)

    # ------------------------------------------------------------------
    # Sleep Timer (Countdown with gentle fade-out or End of Current Track)
    # ------------------------------------------------------------------

    def set_sleep_timer(self, minutes: int) -> None:
        """Start a countdown sleep timer in minutes (0 cancels)."""
        self._cancel_sleep_fade()
        if self._sleep_timer_id != 0:
            GLib.source_remove(self._sleep_timer_id)
            self._sleep_timer_id = 0

        if minutes <= 0:
            self._sleep_remaining = 0
            self._sleep_preset_minutes = 0
            self._sleep_end_of_track = False
            self.emit("sleep-timer-changed", 0, False)
            return

        self._sleep_end_of_track = False
        self._sleep_preset_minutes = int(minutes)
        self._sleep_remaining = int(minutes) * 60
        self._sleep_timer_id = GLib.timeout_add_seconds(1, self._on_sleep_timer_tick)
        self.emit("sleep-timer-changed", self._sleep_remaining, False)

    def set_sleep_timer_end_of_track(self) -> None:
        """Pause playback automatically when the currently playing track finishes."""
        self._cancel_sleep_fade()
        if self._sleep_timer_id != 0:
            GLib.source_remove(self._sleep_timer_id)
            self._sleep_timer_id = 0
        self._sleep_remaining = 0
        self._sleep_preset_minutes = 0
        self._sleep_end_of_track = True
        self._clear_gapless_pending()
        self.emit("sleep-timer-changed", 0, True)

    def cancel_sleep_timer(self) -> None:
        """Cancel any active sleep timer or fade-out."""
        was_active = self.sleep_timer_active or self._sleep_fade_timer_id != 0
        self._cancel_sleep_fade()
        if self._sleep_timer_id != 0:
            GLib.source_remove(self._sleep_timer_id)
            self._sleep_timer_id = 0
        self._sleep_remaining = 0
        self._sleep_preset_minutes = 0
        self._sleep_end_of_track = False
        if was_active:
            self.emit("sleep-timer-changed", 0, False)

    def _on_sleep_timer_tick(self) -> bool:
        if self._sleep_remaining <= 1:
            self._sleep_remaining = 0
            self._sleep_preset_minutes = 0
            self._sleep_timer_id = 0
            self.emit("sleep-timer-changed", 0, False)
            if self._is_playing:
                self._start_sleep_fade_out()
            else:
                self.emit("sleep-timer-triggered")
            return False

        self._sleep_remaining -= 1
        self.emit("sleep-timer-changed", self._sleep_remaining, False)
        return True

    def _start_sleep_fade_out(self) -> None:
        """Smoothly fade out over 2 seconds before pausing on Sleep Timer expiration."""
        self._cancel_sleep_fade()
        self._cancel_crossfade()
        self._sleep_fade_start = time.monotonic()
        fade_dur = 2.0

        def _step() -> bool:
            if not self._is_playing:
                self._sleep_fade_timer_id = 0
                self._active_deck.set_volume(self._volume)
                return False
            t = min(1.0, (time.monotonic() - self._sleep_fade_start) / fade_dur)
            self._active_deck.set_volume(self._volume * (1.0 - t))
            if t >= 1.0:
                self._sleep_fade_timer_id = 0
                self.pause()
                self._active_deck.set_volume(self._volume)
                self.emit("sleep-timer-triggered")
                return False
            return True

        self._sleep_fade_timer_id = GLib.timeout_add(33, _step)

    def _cancel_sleep_fade(self) -> None:
        if self._sleep_fade_timer_id != 0:
            GLib.source_remove(self._sleep_fade_timer_id)
            self._sleep_fade_timer_id = 0
            self._active_deck.set_volume(self._volume)

    # ------------------------------------------------------------------
    # Queue management (Apple Music semantics)
    # ------------------------------------------------------------------

    def set_queue(self, tracks: list[Track], start_index: int = 0, autoplay: bool = True) -> None:
        """Replace the playback queue and optionally start playing `start_index`."""
        self._clear_gapless_pending()
        self._original_queue = list(tracks)
        if not self._original_queue:
            self._queue = []
            self.stop()
            self.emit("queue-changed")
            return

        index = max(0, min(start_index, len(self._original_queue) - 1))
        chosen = self._original_queue[index]

        if self._shuffle:
            others = [
                t
                for i, t in enumerate(self._original_queue)
                if i != index and not t.skip_when_shuffling
            ]
            random.shuffle(others)
            self._queue = [chosen, *others]
            start_idx = 0
        else:
            self._queue = list(self._original_queue)
            start_idx = index

        self._load_track(start_idx, autoplay=autoplay)
        self.emit("queue-changed")

    def play_shuffled(self, tracks: list[Track]) -> None:
        """Enable Shuffle and immediately begin playback of `tracks` in random order."""
        if not tracks:
            return
        if not self._shuffle:
            self._shuffle = True
            self.emit("shuffle-changed", True)
        eligible_indices = [
            i for i, t in enumerate(tracks) if not t.skip_when_shuffling
        ]
        start_idx = (
            random.choice(eligible_indices)
            if eligible_indices
            else random.randrange(len(tracks))
        )
        self.set_queue(tracks, start_index=start_idx, autoplay=True)

    def play_track(self, track: Track, context_tracks: list[Track] | None = None) -> None:
        """Play a specific track, optionally replacing the queue with `context_tracks`."""
        if context_tracks:
            try:
                idx = context_tracks.index(track)
            except ValueError:
                context_tracks = [track, *context_tracks]
                idx = 0
            self.set_queue(context_tracks, start_index=idx, autoplay=True)
            return

        if track in self._queue:
            self._load_track(self._queue.index(track), autoplay=True)
            self.emit("queue-changed")
        else:
            self.set_queue([track], start_index=0, autoplay=True)

    def play_next(self, tracks: list[Track]) -> None:
        """Insert tracks immediately after the currently playing track (Play Next)."""
        if not tracks:
            return
        self._clear_gapless_pending()
        if self.current_track is None:
            self.set_queue(tracks, start_index=0, autoplay=True)
            return
        insert_pos = self._current_index + 1
        for offset, track in enumerate(tracks):
            self._queue.insert(insert_pos + offset, track)
            self._original_queue.append(track)
        self.emit("queue-changed")

    def play_later(self, tracks: list[Track]) -> None:
        """Append tracks to the end of the queue (Play Later)."""
        if not tracks:
            return
        if self.current_track is None:
            self.set_queue(tracks, start_index=0, autoplay=True)
            return
        self._queue.extend(tracks)
        self._original_queue.extend(tracks)
        self.emit("queue-changed")

    def remove_from_queue(self, index: int) -> None:
        """Remove an upcoming track at `index` from the queue."""
        if not (0 <= index < len(self._queue)):
            return
        if index == self._current_index:
            return
        self._clear_gapless_pending()
        removed = self._queue.pop(index)
        if index < self._current_index:
            self._current_index -= 1
        if removed in self._original_queue:
            self._original_queue.remove(removed)
        self.emit("queue-changed")

    def move_queue_item(self, from_index: int, to_index: int) -> bool:
        """Reorder an upcoming track in the Up Next queue (indices must be > current_index)."""
        if self._current_index < 0:
            return False
        n = len(self._queue)
        if not (self._current_index < from_index < n) or not (self._current_index < to_index < n):
            return False
        if from_index == to_index:
            return False
        self._clear_gapless_pending()
        moved = self._queue.pop(from_index)
        self._queue.insert(to_index, moved)
        self.emit("queue-changed")
        return True

    def clear_upcoming(self) -> None:
        """Remove all tracks after the currently playing track."""
        if self._current_index < 0:
            return
        self._clear_gapless_pending()
        self._queue = self._queue[: self._current_index + 1]
        self._original_queue = list(self._queue)
        self.emit("queue-changed")

    def remove_track_from_queue(self, track_id: str) -> None:
        """Remove all queue occurrences of `track_id` (stopping/advancing if currently playing)."""
        if track_id:
            self.remove_tracks_from_queue({track_id})

    def remove_tracks_from_queue(self, track_ids: set[str] | list[str]) -> None:
        """Atomically remove multiple track IDs from the queue and playback history."""
        target_ids = {tid for tid in track_ids if tid}
        if not target_ids:
            return
        self._played_history = [t for t in self._played_history if t.track_id not in target_ids]
        self._original_queue = [t for t in self._original_queue if t.track_id not in target_ids]
        if not self._queue:
            return

        was_playing_target = (
            self.current_track is not None and self.current_track.track_id in target_ids
        )
        was_playing_state = self._is_playing

        self._clear_gapless_pending()
        new_queue: list[Track] = []
        new_current = self._current_index
        for idx, trk in enumerate(self._queue):
            if trk.track_id in target_ids:
                if idx < self._current_index:
                    new_current -= 1
                continue
            new_queue.append(trk)

        if len(new_queue) == len(self._queue):
            return

        self._queue = new_queue
        if not self._queue:
            self.stop()
            self.emit("queue-changed")
            return

        if was_playing_target:
            next_idx = min(max(0, new_current), len(self._queue) - 1)
            self._load_track(next_idx, autoplay=was_playing_state)
        else:
            self._current_index = min(max(0, new_current), len(self._queue) - 1)
        self.emit("queue-changed")

    def jump_to_queue_index(self, index: int) -> None:
        if 0 <= index < len(self._queue):
            self._load_track(index, autoplay=True)
            self.emit("queue-changed")

    # ------------------------------------------------------------------
    # Shuffle & Repeat
    # ------------------------------------------------------------------

    def set_shuffle(self, enabled: bool) -> None:
        if self._shuffle == enabled:
            return
        self._clear_gapless_pending()
        self._shuffle = enabled
        current = self.current_track
        if self._queue:
            if enabled:
                if current is not None:
                    others = [
                        t
                        for i, t in enumerate(self._queue)
                        if i != self._current_index and not t.skip_when_shuffling
                    ]
                    random.shuffle(others)
                    self._queue = [current, *others]
                    self._current_index = 0
                else:
                    filtered = [t for t in self._queue if not t.skip_when_shuffling]
                    if filtered:
                        self._queue = filtered
                    random.shuffle(self._queue)
            else:
                self._queue = list(self._original_queue)
                if current is not None and current in self._queue:
                    self._current_index = self._queue.index(current)
                elif self._queue:
                    self._current_index = 0
        self.emit("shuffle-changed", enabled)
        self.emit("queue-changed")

    def toggle_shuffle(self) -> bool:
        self.set_shuffle(not self._shuffle)
        return self._shuffle

    def set_repeat_mode(self, mode: str) -> None:
        if mode not in REPEAT_MODES or mode == self._repeat_mode:
            return
        with self._gapless_lock:
            had_pending = any(d is self._active_deck for d, _i in self._gapless_pending_queue)
            self._gapless_pending_queue.clear()
            self._gapless_pending_index = None
            self._gapless_pending_deck = None
            if had_pending:
                self._gapless_stale_queued = True
        self._repeat_mode = mode
        if had_pending and mode == "one" and not self._mock_mode:
            cur = self.current_track
            if cur is not None and cur.uri:
                self._active_deck.set_uri(cur.uri)
        self.emit("repeat-changed", mode)

    def cycle_repeat_mode(self) -> str:
        idx = REPEAT_MODES.index(self._repeat_mode)
        next_mode = REPEAT_MODES[(idx + 1) % len(REPEAT_MODES)]
        self.set_repeat_mode(next_mode)
        return next_mode

    # ------------------------------------------------------------------
    # Transport controls & Scrubbing
    # ------------------------------------------------------------------

    def _effective_end_time(self, track: Track | None = None) -> float:
        t = track if track is not None else self.current_track
        dur = self._duration if self._duration > 0 else float(max(1, t.duration if t else 1))
        if t is not None and t.end_time > 0.0:
            min_end = max(1.0, t.start_time + 1.0)
            if min_end <= t.end_time < dur:
                return float(t.end_time)
        return dur

    def _initial_start_position(self, track: Track) -> float:
        dur = float(max(1, track.duration))
        eff_end = self._effective_end_time(track)
        start = min(max(0.0, track.start_time), max(0.0, eff_end - 1.0))
        if track.remember_position and track.saved_position > 1.0:
            if track.saved_position < max(1.0, eff_end - 2.0):
                return max(start, min(track.saved_position, dur - 1.0))
        return start

    def _emit_save_position(self, override_position: float | None = None) -> None:
        track = self.current_track
        if track is None or not track.remember_position:
            return
        pos = self._position if override_position is None else max(0.0, float(override_position))
        track.saved_position = pos
        self.emit("track-position-saved", track, pos)

    def _peek_next_index_from(self, base_index: int) -> int | None:
        if not self._queue or base_index < 0:
            return None
        if self._repeat_mode == "one":
            return base_index
        n = len(self._queue)
        cand = base_index + 1
        while cand < n:
            if not (self._shuffle and self._queue[cand].skip_when_shuffling):
                return cand
            cand += 1
        if self._repeat_mode == "all":
            cand = 0
            while cand <= base_index:
                if not (self._shuffle and self._queue[cand].skip_when_shuffling):
                    return cand
                cand += 1
        return None

    def _peek_next_index_for_auto_advance(self) -> int | None:
        return self._peek_next_index_from(self._current_index)

    def _load_track(self, index: int, autoplay: bool = True) -> None:
        prev_track = self.current_track
        self._emit_save_position()
        self._cancel_sleep_fade()
        self._cancel_crossfade()
        self._clear_gapless_pending()
        self._stop_gst()
        self._current_index = index
        track = self.current_track
        if track is None:
            self.stop()
            return
        if prev_track is not None and prev_track.track_id != track.track_id:
            self._record_session_history(prev_track)

        self._duration = float(max(1, track.duration))
        initial_pos = self._initial_start_position(track)
        self._position = initial_pos
        self._played_elapsed = 0.0
        self._play_counted = False
        self._mock_mode = not bool(track.uri)

        if not self._mock_mode:
            self._active_deck.awaiting_initial_stream_start = True
            self._active_deck.set_uri(track.uri)
            self._active_deck.set_volume(self._volume)

        self.emit("track-changed", track)
        self.emit("progress-changed", self._position, self._duration)

        if autoplay:
            self.play()
        else:
            if not self._mock_mode:
                self._active_deck.set_state(Gst.State.PAUSED)
            self._set_playing_state(False)

        if initial_pos > 0.1 and not self._mock_mode:
            expected_uri = track.uri
            target_pos = initial_pos
            self._seek_guard_until = time.monotonic() + 0.35

            def _seek_initial() -> bool:
                cur = self.current_track
                if cur is not None and cur.uri == expected_uri:
                    self._active_deck.seek(target_pos)
                    self._seek_guard_until = time.monotonic() + 0.30
                return False

            GLib.timeout_add(80, _seek_initial)

    def play(self) -> None:
        self._cancel_sleep_fade()
        if self.current_track is None:
            if self._queue:
                self._load_track(0, autoplay=True)
            return

        if not self._mock_mode:
            self._active_deck.set_volume(self._volume)
            self._active_deck.set_state(Gst.State.PLAYING)

        self._last_tick = time.monotonic()
        self._set_playing_state(True)
        self._ensure_tick_timer()

    def pause(self) -> None:
        self._emit_save_position()
        self._cancel_crossfade()
        if not self._is_playing:
            return
        if not self._mock_mode:
            self._active_deck.set_state(Gst.State.PAUSED)
        self._set_playing_state(False)
        self._cancel_tick_timer()

    def toggle_play_pause(self) -> None:
        if self._is_playing:
            self.pause()
        else:
            self.play()

    def stop(self) -> None:
        self._emit_save_position()
        self._cancel_sleep_fade()
        self._cancel_crossfade()
        self._clear_gapless_pending()
        self._stop_gst()
        self._cancel_tick_timer()
        self._current_index = -1
        self._position = 0.0
        self._duration = 0.0
        self._set_playing_state(False)
        self.emit("track-changed", None)
        self.emit("progress-changed", 0.0, 0.0)

    def next_track(self) -> None:
        if not self._queue:
            return
        if self._repeat_mode == "one" and self.current_track is not None:
            self._load_track(self._current_index, autoplay=True)
            return
        cur = self.current_track
        if cur is not None and not self._play_counted and self._played_elapsed >= 2.0:
            self.emit("track-skipped", cur)
        if self._current_index + 1 < len(self._queue):
            self._load_track(self._current_index + 1, autoplay=True)
        else:
            self._load_track(0, autoplay=True)
        self.emit("queue-changed")

    def previous_track(self) -> None:
        if not self._queue:
            return
        if self._repeat_mode == "one" and self.current_track is not None:
            self._load_track(self._current_index, autoplay=True)
            return
        start_anchor = self.current_track.start_time if self.current_track else 0.0
        if self._position > start_anchor + 3.0 and self.current_track is not None:
            self.seek(start_anchor)
            return
        prev_idx = (self._current_index - 1) % len(self._queue)
        self._load_track(prev_idx, autoplay=True)
        self.emit("queue-changed")

    def _on_track_finished(self) -> None:
        """Handle natural end-of-track respecting Sleep Timer, Remember Position, and Repeat mode."""
        if not self._queue:
            return
        self._mark_current_track_played()
        self._emit_save_position(override_position=0.0)

        if self._sleep_end_of_track:
            self._sleep_end_of_track = False
            self.emit("sleep-timer-changed", 0, False)
            self.pause()
            self.seek(self.current_track.start_time if self.current_track else 0.0)
            self.emit("sleep-timer-triggered")
            return

        if self._repeat_mode == "one":
            self._load_track(self._current_index, autoplay=True)
            return
        next_idx = self._peek_next_index_for_auto_advance()
        if next_idx is not None:
            self._load_track(next_idx, autoplay=True)
            self.emit("queue-changed")
        else:
            self.pause()
            self.seek(self.current_track.start_time if self.current_track else 0.0)

    def _mark_current_track_played(self) -> None:
        track = self.current_track
        if track is not None and not self._play_counted:
            self._play_counted = True
            self.emit("track-played", track)

    def set_scrubbing(self, scrubbing: bool) -> None:
        """Pause automatic position/EOS advancement while the user drags the scrubber."""
        self._scrubbing = scrubbing
        if not scrubbing:
            self._last_tick = time.monotonic()

    def end_scrub(self, position_seconds: float) -> None:
        """Commit a user scrub once the pointer is released."""
        self._scrubbing = False
        if self.current_track is None:
            return
        clamped = max(0.0, min(position_seconds, self._duration))
        if self._is_playing and self._duration > 0 and clamped >= self._duration - 0.25:
            self._on_track_finished()
            return
        self.seek(clamped)
        if self._is_playing:
            if not self._mock_mode:
                self._active_deck.set_state(Gst.State.PLAYING)
            self._ensure_tick_timer()

    def seek(self, position_seconds: float) -> None:
        if self.current_track is None:
            return
        self._cancel_crossfade()
        with self._gapless_lock:
            had_queued_next = any(d is self._active_deck for d, _i in self._gapless_pending_queue)
            self._gapless_pending_queue.clear()
            self._gapless_pending_index = None
            self._gapless_pending_deck = None
            self._gapless_stale_queued = False
        clamped = max(0.0, min(position_seconds, self._duration))
        self._position = clamped
        self._last_tick = time.monotonic()
        self._seek_guard_until = time.monotonic() + 0.25

        if not self._mock_mode:
            if had_queued_next and self.current_track.uri:
                # Re-sync active deck URI if about-to-finish had already queued the next track
                was_playing = self._is_playing
                self._active_deck.stop()
                self._active_deck.awaiting_initial_stream_start = True
                self._active_deck.set_uri(self.current_track.uri)
                self._active_deck.set_volume(self._volume)
                self._active_deck.set_state(
                    Gst.State.PLAYING if was_playing else Gst.State.PAUSED
                )
                expected_uri = self.current_track.uri
                target_pos = clamped

                def _seek_after_reset() -> bool:
                    cur = self.current_track
                    if cur is not None and cur.uri == expected_uri:
                        self._active_deck.seek(target_pos)
                        self._seek_guard_until = time.monotonic() + 0.25
                    return False

                GLib.timeout_add(60, _seek_after_reset)
            else:
                self._active_deck.seek(clamped)

        self.emit("progress-changed", self._position, self._duration)
        self.emit("seeked", self._position)

    def set_volume(self, value: float) -> None:
        clamped = max(0.0, min(1.0, float(value)))
        if abs(clamped - self._volume) < 1e-4:
            return
        self._volume = clamped
        if not self._crossfade_active and self._sleep_fade_timer_id == 0:
            self._active_deck.set_volume(clamped)
        self.emit("volume-changed", clamped)

    def shutdown(self) -> None:
        self._emit_save_position()
        self.cancel_sleep_timer()
        self._cancel_crossfade()
        self._clear_gapless_pending()
        self._cancel_tick_timer()
        self._deck_a.shutdown()
        self._deck_b.shutdown()

    # ------------------------------------------------------------------
    # Crossfade & Gapless internals
    # ------------------------------------------------------------------

    def _clear_gapless_pending(self) -> None:
        with self._gapless_lock:
            self._gapless_pending_queue.clear()
            self._gapless_pending_index = None
            self._gapless_pending_deck = None
            self._gapless_stale_queued = False

    def _start_crossfade(self, next_idx: int, fade_duration: float) -> None:
        next_track = self._queue[next_idx]
        if not next_track.uri:
            return

        self._cancel_crossfade()
        self._clear_gapless_pending()
        self._mark_current_track_played()
        self._record_session_history(self.current_track)

        outgoing = self._active_deck
        incoming = self._standby_deck
        self._active_deck = incoming
        self._standby_deck = outgoing

        incoming.stop()
        incoming.awaiting_initial_stream_start = True
        incoming.set_uri(next_track.uri)
        incoming.set_volume(0.0)
        incoming.set_state(Gst.State.PLAYING)

        self._current_index = next_idx
        self._position = 0.0
        self._duration = float(max(1, next_track.duration))
        self._played_elapsed = 0.0
        self._play_counted = False
        self._mock_mode = False
        self._last_tick = time.monotonic()

        self._crossfade_active = True
        self._crossfade_start_time = time.monotonic()
        self._crossfade_duration = max(0.5, fade_duration)
        self._crossfade_outgoing = outgoing
        self._crossfade_timer_id = GLib.timeout_add(33, self._on_crossfade_step)

        self.emit("track-changed", next_track)
        self.emit("progress-changed", self._position, self._duration)
        self.emit("queue-changed")

    def _on_crossfade_step(self) -> bool:
        if not self._crossfade_active or self._crossfade_outgoing is None:
            self._crossfade_timer_id = 0
            return False

        elapsed = time.monotonic() - self._crossfade_start_time
        t = max(0.0, min(1.0, elapsed / self._crossfade_duration))
        # Equal-power crossfade curve (prevents volume dip at the midpoint)
        in_gain = math.sin(t * math.pi * 0.5)
        out_gain = math.cos(t * math.pi * 0.5)

        self._active_deck.set_volume(self._volume * in_gain)
        self._crossfade_outgoing.set_volume(self._volume * out_gain)

        if t >= 1.0:
            self._active_deck.set_volume(self._volume)
            self._crossfade_outgoing.stop()
            self._crossfade_outgoing = None
            self._crossfade_active = False
            self._crossfade_timer_id = 0
            return False
        return True

    def _cancel_crossfade(self) -> None:
        if self._crossfade_timer_id != 0:
            GLib.source_remove(self._crossfade_timer_id)
            self._crossfade_timer_id = 0
        if self._crossfade_outgoing is not None:
            self._crossfade_outgoing.stop()
            self._crossfade_outgoing = None
        self._crossfade_active = False
        self._active_deck.set_volume(self._volume)

    # ------------------------------------------------------------------
    # Internal helpers & GStreamer callbacks
    # ------------------------------------------------------------------

    def _set_playing_state(self, playing: bool) -> None:
        if self._is_playing != playing:
            self._is_playing = playing
            self.emit("state-changed", playing)

    def _stop_gst(self) -> None:
        self._deck_a.stop()
        self._deck_b.stop()

    def _ensure_tick_timer(self) -> None:
        if self._tick_source_id == 0:
            self._tick_source_id = GLib.timeout_add(150, self._on_tick)

    def _cancel_tick_timer(self) -> None:
        if self._tick_source_id != 0:
            GLib.source_remove(self._tick_source_id)
            self._tick_source_id = 0

    def _on_tick(self) -> bool:
        if not self._is_playing or self.current_track is None:
            self._tick_source_id = 0
            return False

        if self._scrubbing:
            self._last_tick = time.monotonic()
            return True

        now = time.monotonic()
        delta = max(0.0, min(1.0, now - self._last_tick))
        self._last_tick = now

        if not self._play_counted:
            self._played_elapsed += delta
            threshold = min(30.0, max(5.0, self._duration * 0.5))
            if self._played_elapsed >= threshold:
                self._mark_current_track_played()

        if self._mock_mode:
            self._position += delta
            eff_end = self._effective_end_time()
            if self._position >= eff_end:
                self._on_track_finished()
                return True
            self.emit("progress-changed", self._position, self._duration)
            return True

        if time.monotonic() < self._seek_guard_until:
            return True

        ok_pos, pos_ns = self._active_deck.query_position()
        ok_dur, dur_ns = self._active_deck.query_duration()
        if ok_dur and dur_ns > 0:
            self._duration = dur_ns / Gst.SECOND
        if ok_pos and pos_ns >= 0:
            self._position = pos_ns / Gst.SECOND
            self.emit("progress-changed", self._position, self._duration)

            cur_track = self.current_track
            eff_end = self._effective_end_time(cur_track)
            if cur_track is not None and cur_track.end_time > 0.0 and self._position >= eff_end - 0.15:
                self._on_track_finished()
                return True

            # Trigger dual-deck crossfade when entering the final window
            if (
                self._crossfade_enabled
                and self._crossfade_seconds >= CROSSFADE_MIN_SECONDS
                and not self._crossfade_active
                and not self._sleep_end_of_track
                and self._sleep_fade_timer_id == 0
                and eff_end > max(4.0, self._crossfade_seconds + 2.0)
            ):
                remaining = eff_end - self._position
                if 0.15 < remaining <= float(self._crossfade_seconds):
                    next_idx = self._peek_next_index_for_auto_advance()
                    if next_idx is not None and self._queue[next_idx].uri:
                        self._start_crossfade(
                            next_idx,
                            fade_duration=min(float(self._crossfade_seconds), remaining),
                        )

        return True

    def _on_deck_about_to_finish(self, deck: _AudioDeck) -> None:
        """Queue next URI directly inside GStreamer streaming thread for sample-accurate gapless."""
        cur = self.current_track
        if (
            deck is not self._active_deck
            or not self._gapless_enabled
            or self._crossfade_enabled
            or self._repeat_mode == "one"
            or self._sleep_end_of_track
            or self._scrubbing
            or self._mock_mode
            or (cur is not None and cur.end_time > 0.0)
        ):
            return

        with self._gapless_lock:
            # Base index is the last queued gapless track (if rapid short-track chaining) or current
            base_idx = (
                self._gapless_pending_queue[-1][1]
                if self._gapless_pending_queue and self._gapless_pending_queue[-1][0] is deck
                else self._current_index
            )
            next_idx = self._peek_next_index_from(base_idx)
            if next_idx is None:
                return
            next_track = self._queue[next_idx]
            if not next_track.uri or next_track.start_time > 0.0 or (
                next_track.remember_position and next_track.saved_position > 1.0
            ):
                return
            self._gapless_pending_queue.append((deck, next_idx))
            self._gapless_pending_deck, self._gapless_pending_index = self._gapless_pending_queue[0]
            deck.set_uri(next_track.uri)

    def _on_deck_stream_start(self, deck: _AudioDeck) -> None:
        """Advance track metadata on the main thread when a gapless next stream starts."""
        if deck is not self._active_deck:
            return
        if deck.awaiting_initial_stream_start:
            deck.awaiting_initial_stream_start = False
            return

        should_restart_repeat = False
        next_idx = -1
        with self._gapless_lock:
            stale = self._gapless_stale_queued
            self._gapless_stale_queued = False
            if self._gapless_pending_queue and self._gapless_pending_queue[0][0] is deck:
                _d, next_idx = self._gapless_pending_queue.popleft()
                if self._gapless_pending_queue:
                    self._gapless_pending_deck, self._gapless_pending_index = self._gapless_pending_queue[0]
                else:
                    self._gapless_pending_deck = None
                    self._gapless_pending_index = None
            elif stale and self._repeat_mode == "one" and self.current_track is not None:
                should_restart_repeat = True
            else:
                return

        if should_restart_repeat:
            self._mark_current_track_played()
            self._load_track(self._current_index, autoplay=True)
            return

        if not (0 <= next_idx < len(self._queue)):
            return

        self._mark_current_track_played()
        self._record_session_history(self.current_track)
        self._current_index = next_idx
        track = self._queue[next_idx]
        self._position = 0.0
        self._duration = float(max(1, track.duration))
        self._played_elapsed = 0.0
        self._play_counted = False
        self._last_tick = time.monotonic()

        self.emit("track-changed", track)
        self.emit("progress-changed", self._position, self._duration)
        self.emit("queue-changed")

    def _on_deck_eos(self, deck: _AudioDeck) -> None:
        if deck is self._crossfade_outgoing:
            deck.stop()
            return
        if deck is not self._active_deck:
            return
        self._clear_gapless_pending()
        if not self._scrubbing:
            self._on_track_finished()

    def _on_deck_error(self, deck: _AudioDeck, message: Gst.Message) -> None:
        err, debug = message.parse_error()
        logger.warning("Erro no GStreamer (%s): %s (%s)", deck.deck_name, err, debug)
        if deck is self._crossfade_outgoing:
            deck.stop()
            return
        if deck is self._active_deck:
            self.pause()
