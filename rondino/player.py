"""GStreamer-backed audio playback engine with Shuffle, Repeat, and Up Next queue."""

from __future__ import annotations

import logging
import random
import time

import gi

gi.require_version("GLib", "2.0")
gi.require_version("GObject", "2.0")
gi.require_version("Gst", "1.0")
from gi.repository import GLib, GObject, Gst

from rondino.models import Track

logger = logging.getLogger(__name__)

REPEAT_MODES: tuple[str, ...] = ("off", "all", "one")


class PlayerController(GObject.Object):
    """Manages audio playback via GStreamer playbin with Apple Music queue semantics.

    Supports real local URIs via GStreamer and timer-driven simulation for mock
    tracks, plus Shuffle, Repeat (off/all/one), Play Next, Play Later, and scrub
    holding (never skips to next track while the user is dragging the slider).
    """

    __gsignals__ = {
        "track-changed": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "track-played": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "state-changed": (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
        "progress-changed": (GObject.SignalFlags.RUN_FIRST, None, (float, float)),
        "volume-changed": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
        "queue-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "shuffle-changed": (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
        "repeat-changed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "seeked": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
    }

    def __init__(self) -> None:
        super().__init__()
        if not Gst.is_initialized():
            Gst.init(None)

        self._bus: Gst.Bus | None = None
        self._playbin = Gst.ElementFactory.make("playbin", "rondino-playbin")
        if self._playbin is not None:
            # Never open a video window when playing MP3/FLAC/M4A files with embedded cover art
            null_vsink = Gst.ElementFactory.make("fakesink", "rondino-null-videosink")
            if null_vsink is not None:
                self._playbin.set_property("video-sink", null_vsink)
            self._playbin.set_property("volume", 0.8)
            bus = self._playbin.get_bus()
            if bus is not None:
                self._bus = bus
                bus.add_signal_watch()
                bus.connect("message::eos", self._on_gst_eos)
                bus.connect("message::error", self._on_gst_error)

        self._original_queue: list[Track] = []
        self._queue: list[Track] = []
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

    # ------------------------------------------------------------------
    # Queue management (Apple Music semantics)
    # ------------------------------------------------------------------

    def set_queue(self, tracks: list[Track], start_index: int = 0, autoplay: bool = True) -> None:
        """Replace the playback queue and optionally start playing `start_index`."""
        self._original_queue = list(tracks)
        if not self._original_queue:
            self._queue = []
            self.stop()
            self.emit("queue-changed")
            return

        index = max(0, min(start_index, len(self._original_queue) - 1))
        chosen = self._original_queue[index]

        if self._shuffle:
            others = [t for i, t in enumerate(self._original_queue) if i != index]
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
        start_idx = random.randrange(len(tracks))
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
        removed = self._queue.pop(index)
        if index < self._current_index:
            self._current_index -= 1
        if removed in self._original_queue:
            self._original_queue.remove(removed)
        self.emit("queue-changed")

    def clear_upcoming(self) -> None:
        """Remove all tracks after the currently playing track."""
        if self._current_index < 0:
            return
        self._queue = self._queue[: self._current_index + 1]
        self._original_queue = list(self._queue)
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
        self._shuffle = enabled
        current = self.current_track
        if self._queue:
            if enabled:
                if current is not None:
                    others = [t for i, t in enumerate(self._queue) if i != self._current_index]
                    random.shuffle(others)
                    self._queue = [current, *others]
                    self._current_index = 0
                else:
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
        self._repeat_mode = mode
        self.emit("repeat-changed", mode)

    def cycle_repeat_mode(self) -> str:
        idx = REPEAT_MODES.index(self._repeat_mode)
        next_mode = REPEAT_MODES[(idx + 1) % len(REPEAT_MODES)]
        self.set_repeat_mode(next_mode)
        return next_mode

    # ------------------------------------------------------------------
    # Transport controls & Scrubbing
    # ------------------------------------------------------------------

    def _load_track(self, index: int, autoplay: bool = True) -> None:
        self._stop_gst()
        self._current_index = index
        track = self.current_track
        if track is None:
            self.stop()
            return

        self._position = 0.0
        self._duration = float(max(1, track.duration))
        self._played_elapsed = 0.0
        self._play_counted = False
        self._mock_mode = not bool(track.uri)

        if not self._mock_mode and self._playbin is not None:
            self._playbin.set_property("uri", track.uri)
            self._playbin.set_property("volume", self._volume)

        self.emit("track-changed", track)
        self.emit("progress-changed", self._position, self._duration)

        if autoplay:
            self.play()
        else:
            if not self._mock_mode and self._playbin is not None:
                self._playbin.set_state(Gst.State.PAUSED)
            self._set_playing_state(False)

    def play(self) -> None:
        if self.current_track is None:
            if self._queue:
                self._load_track(0, autoplay=True)
            return

        if not self._mock_mode and self._playbin is not None:
            self._playbin.set_state(Gst.State.PLAYING)

        self._last_tick = time.monotonic()
        self._set_playing_state(True)
        self._ensure_tick_timer()

    def pause(self) -> None:
        if not self._is_playing:
            return
        if not self._mock_mode and self._playbin is not None:
            self._playbin.set_state(Gst.State.PAUSED)
        self._set_playing_state(False)
        self._cancel_tick_timer()

    def toggle_play_pause(self) -> None:
        if self._is_playing:
            self.pause()
        else:
            self.play()

    def stop(self) -> None:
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
        if self._current_index + 1 < len(self._queue):
            self._load_track(self._current_index + 1, autoplay=True)
        else:
            self._load_track(0, autoplay=True)
        self.emit("queue-changed")

    def previous_track(self) -> None:
        if not self._queue:
            return
        if self._position > 3.0 and self.current_track is not None:
            self.seek(0.0)
            return
        prev_idx = (self._current_index - 1) % len(self._queue)
        self._load_track(prev_idx, autoplay=True)
        self.emit("queue-changed")

    def _on_track_finished(self) -> None:
        """Handle natural end-of-track respecting Repeat mode."""
        if not self._queue:
            return
        self._mark_current_track_played()
        if self._repeat_mode == "one":
            self._played_elapsed = 0.0
            self._play_counted = False
            self.seek(0.0)
            if not self._mock_mode and self._playbin is not None:
                self._playbin.set_state(Gst.State.PLAYING)
            return
        if self._current_index + 1 < len(self._queue):
            self._load_track(self._current_index + 1, autoplay=True)
            self.emit("queue-changed")
        elif self._repeat_mode == "all":
            self._load_track(0, autoplay=True)
            self.emit("queue-changed")
        else:
            self.pause()
            self.seek(0.0)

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
            if not self._mock_mode and self._playbin is not None:
                self._playbin.set_state(Gst.State.PLAYING)
            self._ensure_tick_timer()

    def seek(self, position_seconds: float) -> None:
        if self.current_track is None:
            return
        clamped = max(0.0, min(position_seconds, self._duration))
        self._position = clamped
        self._last_tick = time.monotonic()
        self._seek_guard_until = time.monotonic() + 0.25

        if not self._mock_mode and self._playbin is not None:
            self._playbin.seek_simple(
                Gst.Format.TIME,
                Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT,
                int(clamped * Gst.SECOND),
            )

        self.emit("progress-changed", self._position, self._duration)
        self.emit("seeked", self._position)

    def set_volume(self, value: float) -> None:
        clamped = max(0.0, min(1.0, float(value)))
        if abs(clamped - self._volume) < 1e-4:
            return
        self._volume = clamped
        if self._playbin is not None:
            self._playbin.set_property("volume", clamped)
        self.emit("volume-changed", clamped)

    def shutdown(self) -> None:
        self._cancel_tick_timer()
        self._stop_gst()
        if self._bus is not None:
            try:
                self._bus.remove_signal_watch()
            except Exception:
                pass
            self._bus = None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _set_playing_state(self, playing: bool) -> None:
        if self._is_playing != playing:
            self._is_playing = playing
            self.emit("state-changed", playing)

    def _stop_gst(self) -> None:
        if self._playbin is not None:
            self._playbin.set_state(Gst.State.NULL)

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
            if self._position >= self._duration:
                self._on_track_finished()
                return True
            self.emit("progress-changed", self._position, self._duration)
            return True

        if self._playbin is not None:
            if time.monotonic() < self._seek_guard_until:
                return True
            ok_pos, pos_ns = self._playbin.query_position(Gst.Format.TIME)
            ok_dur, dur_ns = self._playbin.query_duration(Gst.Format.TIME)
            if ok_dur and dur_ns > 0:
                self._duration = dur_ns / Gst.SECOND
            if ok_pos and pos_ns >= 0:
                self._position = pos_ns / Gst.SECOND
                self.emit("progress-changed", self._position, self._duration)

        return True

    def _on_gst_eos(self, _bus: Gst.Bus, _message: Gst.Message) -> None:
        if not self._scrubbing:
            self._on_track_finished()

    def _on_gst_error(self, _bus: Gst.Bus, message: Gst.Message) -> None:
        err, debug = message.parse_error()
        logger.warning("Erro no GStreamer: %s (%s)", err, debug)
        self.pause()
