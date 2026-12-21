"""Native MPRIS2 D-Bus service for GNOME Shell notification & media controls."""

from __future__ import annotations

import hashlib
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

from rondino import APP_ID, APP_NAME
from rondino.library import LibraryManager
from rondino.models import Track
from rondino.player import PlayerController

MPRIS_OBJECT_PATH = "/org/mpris/MediaPlayer2"
MPRIS_BUS_NAME = f"org.mpris.MediaPlayer2.{APP_ID}"
MPRIS_IFACE = "org.mpris.MediaPlayer2"
MPRIS_PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
NO_TRACK_PATH = "/org/mpris/MediaPlayer2/TrackList/NoTrack"

_REPEAT_TO_MPRIS: dict[str, str] = {
    "off": "None",
    "all": "Playlist",
    "one": "Track",
}
_MPRIS_TO_REPEAT: dict[str, str] = {v: k for k, v in _REPEAT_TO_MPRIS.items()}

MPRIS_XML = """
<node>
  <interface name="org.mpris.MediaPlayer2">
    <method name="Raise"/>
    <method name="Quit"/>
    <property name="CanQuit" type="b" access="read"/>
    <property name="Fullscreen" type="b" access="readwrite"/>
    <property name="CanSetFullscreen" type="b" access="read"/>
    <property name="CanRaise" type="b" access="read"/>
    <property name="HasTrackList" type="b" access="read"/>
    <property name="Identity" type="s" access="read"/>
    <property name="DesktopEntry" type="s" access="read"/>
    <property name="SupportedUriSchemes" type="as" access="read"/>
    <property name="SupportedMimeTypes" type="as" access="read"/>
  </interface>
  <interface name="org.mpris.MediaPlayer2.Player">
    <method name="Next"/>
    <method name="Previous"/>
    <method name="Pause"/>
    <method name="PlayPause"/>
    <method name="Stop"/>
    <method name="Play"/>
    <method name="Seek">
      <arg direction="in" name="Offset" type="x"/>
    </method>
    <method name="SetPosition">
      <arg direction="in" name="TrackId" type="o"/>
      <arg direction="in" name="Position" type="x"/>
    </method>
    <method name="OpenUri">
      <arg direction="in" name="Uri" type="s"/>
    </method>
    <signal name="Seeked">
      <arg name="Position" type="x"/>
    </signal>
    <property name="PlaybackStatus" type="s" access="read"/>
    <property name="LoopStatus" type="s" access="readwrite"/>
    <property name="Rate" type="d" access="readwrite"/>
    <property name="Shuffle" type="b" access="readwrite"/>
    <property name="Metadata" type="a{sv}" access="read"/>
    <property name="Volume" type="d" access="readwrite"/>
    <property name="Position" type="x" access="read"/>
    <property name="MinimumRate" type="d" access="read"/>
    <property name="MaximumRate" type="d" access="read"/>
    <property name="CanGoNext" type="b" access="read"/>
    <property name="CanGoPrevious" type="b" access="read"/>
    <property name="CanPlay" type="b" access="read"/>
    <property name="CanPause" type="b" access="read"/>
    <property name="CanSeek" type="b" access="read"/>
    <property name="CanControl" type="b" access="read"/>
  </interface>
</node>
"""

SUPPORTED_MIME_TYPES: list[str] = [
    "audio/mpeg",
    "audio/flac",
    "audio/ogg",
    "audio/opus",
    "audio/mp4",
    "audio/aac",
    "audio/x-wav",
    "audio/x-m4a",
]


def _track_object_path(track: Track | None) -> str:
    if track is None:
        return NO_TRACK_PATH
    digest = hashlib.sha1(track.track_id.encode("utf-8")).hexdigest()[:16]
    return f"/io/github/teteonauta/Rondino/track/t_{digest}"


class MprisService:
    """Exposes Rondino playback state & controls to GNOME Shell via MPRIS2 on session D-Bus."""

    def __init__(
        self,
        window: Gtk.Window,
        player: PlayerController,
        library: LibraryManager,
    ) -> None:
        self._window = window
        self._player = player
        self._library = library
        self._connection: Gio.DBusConnection | None = None
        self._reg_ids: list[int] = []
        self._owner_id: int = 0
        self._signal_handlers: list[tuple[object, int]] = []
        self._node_info = Gio.DBusNodeInfo.new_for_xml(MPRIS_XML)

        self._owner_id = Gio.bus_own_name(
            Gio.BusType.SESSION,
            MPRIS_BUS_NAME,
            Gio.BusNameOwnerFlags.NONE,
            self._on_bus_acquired,
            None,
            None,
        )

        self._connect_signals()

    def _connect_signals(self) -> None:
        pairs = [
            (self._player, self._player.connect("track-changed", self._on_track_changed)),
            (self._player, self._player.connect("state-changed", self._on_state_changed)),
            (self._player, self._player.connect("queue-changed", self._on_queue_changed)),
            (self._player, self._player.connect("shuffle-changed", self._on_shuffle_changed)),
            (self._player, self._player.connect("repeat-changed", self._on_repeat_changed)),
            (self._player, self._player.connect("volume-changed", self._on_volume_changed)),
            (self._player, self._player.connect("seeked", self._on_player_seeked)),
            (self._library, self._library.connect("track-updated", self._on_library_track_updated)),
        ]
        self._signal_handlers.extend(pairs)

    def shutdown(self) -> None:
        for obj, hid in self._signal_handlers:
            try:
                obj.disconnect(hid)
            except Exception:
                pass
        self._signal_handlers.clear()

        if self._connection is not None:
            for reg_id in self._reg_ids:
                try:
                    self._connection.unregister_object(reg_id)
                except Exception:
                    pass
            self._reg_ids.clear()
            self._connection = None

        if self._owner_id:
            Gio.bus_unown_name(self._owner_id)
            self._owner_id = 0

    # ------------------------------------------------------------------
    # D-Bus registration & dispatch
    # ------------------------------------------------------------------

    def _on_bus_acquired(self, connection: Gio.DBusConnection, _name: str) -> None:
        self._connection = connection
        for iface in self._node_info.interfaces:
            reg_id = connection.register_object(
                MPRIS_OBJECT_PATH,
                iface,
                self._on_method_call,
                self._on_get_property,
                self._on_set_property,
            )
            if reg_id:
                self._reg_ids.append(reg_id)

    def _on_method_call(
        self,
        _connection: Gio.DBusConnection,
        _sender: str,
        _object_path: str,
        interface_name: str,
        method_name: str,
        parameters: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        try:
            if interface_name == MPRIS_IFACE:
                if method_name == "Raise":
                    if hasattr(self._window, "restore_from_background"):
                        self._window.restore_from_background()
                    else:
                        self._window.present()
                elif method_name == "Quit":
                    app = self._window.get_application()
                    if app is not None and hasattr(app, "quit_app"):
                        app.quit_app()
                    elif app is not None:
                        app.quit()
                    else:
                        self._window.close()
                invocation.return_value(None)
                return

            if interface_name == MPRIS_PLAYER_IFACE:
                if method_name == "Play":
                    if self._player.current_track is None and self._library.tracks:
                        self._player.set_queue(self._library.tracks, start_index=0, autoplay=True)
                    else:
                        self._player.play()
                elif method_name == "Pause":
                    self._player.pause()
                elif method_name == "PlayPause":
                    if self._player.current_track is None and self._library.tracks:
                        self._player.set_queue(self._library.tracks, start_index=0, autoplay=True)
                    else:
                        self._player.toggle_play_pause()
                elif method_name == "Stop":
                    self._player.stop()
                elif method_name == "Next":
                    self._player.next_track()
                elif method_name == "Previous":
                    self._player.previous_track()
                elif method_name == "Seek":
                    (offset_us,) = parameters.unpack()
                    target = self._player.position + (offset_us / 1_000_000.0)
                    dur = self._player.duration
                    if dur > 0 and target >= dur:
                        self._player.next_track()
                    else:
                        self._player.seek(max(0.0, target))
                elif method_name == "SetPosition":
                    track_path, pos_us = parameters.unpack()
                    if track_path == _track_object_path(self._player.current_track):
                        pos_s = pos_us / 1_000_000.0
                        dur = self._player.duration
                        if 0.0 <= pos_s <= dur:
                            self._player.seek(pos_s)
                elif method_name == "OpenUri":
                    (uri,) = parameters.unpack()
                    for trk in self._library.tracks:
                        if trk.uri == uri:
                            self._player.play_track(trk, context_tracks=self._library.tracks)
                            break
                invocation.return_value(None)
                return

            invocation.return_dbus_error(
                "org.freedesktop.DBus.Error.UnknownMethod",
                f"Unknown method {interface_name}.{method_name}",
            )
        except Exception as exc:
            invocation.return_dbus_error("org.freedesktop.DBus.Error.Failed", str(exc))

    def _on_get_property(
        self,
        _connection: Gio.DBusConnection,
        _sender: str,
        _object_path: str,
        interface_name: str,
        property_name: str,
    ) -> GLib.Variant | None:
        if interface_name == MPRIS_IFACE:
            return self._get_root_property(property_name)
        if interface_name == MPRIS_PLAYER_IFACE:
            return self._get_player_property(property_name)
        return None

    def _on_set_property(
        self,
        _connection: Gio.DBusConnection,
        _sender: str,
        _object_path: str,
        interface_name: str,
        property_name: str,
        value: GLib.Variant,
    ) -> bool:
        if interface_name == MPRIS_PLAYER_IFACE:
            if property_name == "LoopStatus":
                mode = _MPRIS_TO_REPEAT.get(value.get_string())
                if mode is not None:
                    self._player.set_repeat_mode(mode)
                    return True
            elif property_name == "Shuffle":
                self._player.set_shuffle(bool(value.get_boolean()))
                return True
            elif property_name == "Volume":
                self._player.set_volume(float(value.get_double()))
                return True
            elif property_name == "Rate":
                return True
        return False

    # ------------------------------------------------------------------
    # Property builders
    # ------------------------------------------------------------------

    def _get_root_property(self, name: str) -> GLib.Variant | None:
        mapping: dict[str, GLib.Variant] = {
            "CanQuit": GLib.Variant("b", True),
            "Fullscreen": GLib.Variant("b", False),
            "CanSetFullscreen": GLib.Variant("b", False),
            "CanRaise": GLib.Variant("b", True),
            "HasTrackList": GLib.Variant("b", False),
            "Identity": GLib.Variant("s", APP_NAME),
            "DesktopEntry": GLib.Variant("s", APP_ID),
            "SupportedUriSchemes": GLib.Variant("as", ["file"]),
            "SupportedMimeTypes": GLib.Variant("as", SUPPORTED_MIME_TYPES),
        }
        return mapping.get(name)

    def _playback_status(self) -> str:
        if self._player.current_track is None:
            return "Stopped"
        return "Playing" if self._player.is_playing else "Paused"

    def _build_metadata(self) -> GLib.Variant:
        track = self._player.current_track
        if track is None:
            return GLib.Variant(
                "a{sv}",
                {"mpris:trackid": GLib.Variant("o", NO_TRACK_PATH)},
            )

        dur_sec = self._player.duration if self._player.duration > 0 else float(max(0, track.duration))
        meta: dict[str, GLib.Variant] = {
            "mpris:trackid": GLib.Variant("o", _track_object_path(track)),
            "mpris:length": GLib.Variant("x", int(dur_sec * 1_000_000)),
            "xesam:title": GLib.Variant("s", track.title or "Faixa Desconhecida"),
            "xesam:artist": GLib.Variant("as", [track.artist or "Artista Desconhecido"]),
            "xesam:album": GLib.Variant("s", track.album or ""),
        }

        if track.album_artist or track.artist:
            meta["xesam:albumArtist"] = GLib.Variant(
                "as", [track.album_artist or track.artist]
            )
        if track.genre:
            meta["xesam:genre"] = GLib.Variant("as", [track.genre])
        if track.track_number > 0:
            meta["xesam:trackNumber"] = GLib.Variant("i", track.track_number)
        if track.disc_number > 0:
            meta["xesam:discNumber"] = GLib.Variant("i", track.disc_number)
        if track.uri:
            meta["xesam:url"] = GLib.Variant("s", track.uri)
        if track.cover_path:
            p = Path(track.cover_path)
            if p.is_file():
                meta["mpris:artUrl"] = GLib.Variant("s", p.resolve().as_uri())

        return GLib.Variant("a{sv}", meta)

    def _can_go_next(self) -> bool:
        return len(self._player.queue) > 1 or (
            self._player.current_track is not None and self._player.repeat_mode == "all"
        )

    def _can_go_previous(self) -> bool:
        return self._player.current_track is not None

    def _can_play(self) -> bool:
        return bool(
            self._player.current_track is not None
            or self._player.queue
            or self._library.tracks
        )

    def _can_pause(self) -> bool:
        return self._player.current_track is not None

    def _can_seek(self) -> bool:
        return self._player.current_track is not None and self._player.duration > 0

    def _get_player_property(self, name: str) -> GLib.Variant | None:
        if name == "PlaybackStatus":
            return GLib.Variant("s", self._playback_status())
        if name == "LoopStatus":
            return GLib.Variant("s", _REPEAT_TO_MPRIS.get(self._player.repeat_mode, "None"))
        if name == "Rate":
            return GLib.Variant("d", 1.0)
        if name == "Shuffle":
            return GLib.Variant("b", self._player.shuffle)
        if name == "Metadata":
            return self._build_metadata()
        if name == "Volume":
            return GLib.Variant("d", float(self._player.volume))
        if name == "Position":
            return GLib.Variant("x", int(max(0.0, self._player.position) * 1_000_000))
        if name == "MinimumRate":
            return GLib.Variant("d", 1.0)
        if name == "MaximumRate":
            return GLib.Variant("d", 1.0)
        if name == "CanGoNext":
            return GLib.Variant("b", self._can_go_next())
        if name == "CanGoPrevious":
            return GLib.Variant("b", self._can_go_previous())
        if name == "CanPlay":
            return GLib.Variant("b", self._can_play())
        if name == "CanPause":
            return GLib.Variant("b", self._can_pause())
        if name == "CanSeek":
            return GLib.Variant("b", self._can_seek())
        if name == "CanControl":
            return GLib.Variant("b", True)
        return None

    # ------------------------------------------------------------------
    # Property change / Seeked signal emitters
    # ------------------------------------------------------------------

    def _emit_properties_changed(self, changed: dict[str, GLib.Variant]) -> None:
        if self._connection is None or not changed:
            return
        try:
            self._connection.emit_signal(
                None,
                MPRIS_OBJECT_PATH,
                "org.freedesktop.DBus.Properties",
                "PropertiesChanged",
                GLib.Variant("(sa{sv}as)", (MPRIS_PLAYER_IFACE, changed, [])),
            )
        except Exception:
            pass

    def _on_track_changed(self, _player: PlayerController, _track: Track | None) -> None:
        self._emit_properties_changed(
            {
                "Metadata": self._build_metadata(),
                "PlaybackStatus": GLib.Variant("s", self._playback_status()),
                "CanPlay": GLib.Variant("b", self._can_play()),
                "CanPause": GLib.Variant("b", self._can_pause()),
                "CanGoNext": GLib.Variant("b", self._can_go_next()),
                "CanGoPrevious": GLib.Variant("b", self._can_go_previous()),
                "CanSeek": GLib.Variant("b", self._can_seek()),
            }
        )

    def _on_state_changed(self, _player: PlayerController, _playing: bool) -> None:
        self._emit_properties_changed(
            {
                "PlaybackStatus": GLib.Variant("s", self._playback_status()),
                "CanPlay": GLib.Variant("b", self._can_play()),
                "CanPause": GLib.Variant("b", self._can_pause()),
            }
        )

    def _on_queue_changed(self, _player: PlayerController) -> None:
        self._emit_properties_changed(
            {
                "CanGoNext": GLib.Variant("b", self._can_go_next()),
                "CanGoPrevious": GLib.Variant("b", self._can_go_previous()),
                "CanPlay": GLib.Variant("b", self._can_play()),
            }
        )

    def _on_shuffle_changed(self, _player: PlayerController, enabled: bool) -> None:
        self._emit_properties_changed({"Shuffle": GLib.Variant("b", enabled)})

    def _on_repeat_changed(self, _player: PlayerController, mode: str) -> None:
        self._emit_properties_changed(
            {
                "LoopStatus": GLib.Variant("s", _REPEAT_TO_MPRIS.get(mode, "None")),
                "CanGoNext": GLib.Variant("b", self._can_go_next()),
            }
        )

    def _on_volume_changed(self, _player: PlayerController, volume: float) -> None:
        self._emit_properties_changed({"Volume": GLib.Variant("d", float(volume))})

    def _on_player_seeked(self, _player: PlayerController, position_sec: float) -> None:
        if self._connection is None:
            return
        try:
            self._connection.emit_signal(
                None,
                MPRIS_OBJECT_PATH,
                MPRIS_PLAYER_IFACE,
                "Seeked",
                GLib.Variant("(x)", (int(max(0.0, position_sec) * 1_000_000),)),
            )
        except Exception:
            pass

    def _on_library_track_updated(self, _lib: LibraryManager, track: Track) -> None:
        cur = self._player.current_track
        if cur is not None and cur.track_id == track.track_id:
            self._emit_properties_changed({"Metadata": self._build_metadata()})
