<p align="center">
  <img src="data/icons/hicolor/128x128/apps/io.github.teteonauta.Rondino.png" alt="Rondino" width="128" height="128" />
</p>

<h1 align="center">Rondino</h1>

<p align="center">
  Local music player and library manager for GNOME, built with GTK 4, Libadwaita, and GStreamer.
</p>

<p align="center">
  <a href="https://github.com/teteonauta/Rondino/releases">
    <img src="https://img.shields.io/badge/release-v1.0.0-blue?style=flat-square" alt="Release v1.0.0" />
  </a>
  <a href="https://github.com/teteonauta/Rondino/wiki">
    <img src="https://img.shields.io/badge/docs-Wiki-2d7d46?style=flat-square" alt="Wiki Documentation" />
  </a>
  <img src="https://img.shields.io/badge/GTK-4%20%2B%20Libadwaita-4a86cf?style=flat-square" alt="GTK 4 + Libadwaita" />
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-orange?style=flat-square" alt="GPL-3.0 License" />
  </a>
</p>

---

Rondino is a local audio player for the GNOME desktop. It combines library organization, gapless playback, tag editing, and synchronized lyrics in a native GTK 4 / Libadwaita interface. The UI automatically adapts to English (default) or Portuguese based on your system language.

Full usage documentation is available in the [project Wiki](https://github.com/teteonauta/Rondino/wiki).

---

## Features

### Playback & Audio
- **Gapless playback** and configurable **equal-power crossfade** between tracks.
- **ReplayGain volume normalization** (per track or per album) with a soft limiter.
- **10-band live equalizer** with built-in presets and custom tuning.
- **Sleep timer** by duration or at the end of the current track.
- **Per-track playback options**: custom start/end timestamps, remember playback position, and skip when shuffling.
- **Audio quality detection**: displays codec, sample rate, bit depth, and *Lossless* / *Hi-Res* badges.

### Library & Organization
- **Home view**: listening summary, top picks, 10 locally generated personalized mixes, most played tracks, top artists, recently played, playlists, and genres.
- **Library views**: *Recently Added*, *Artists* (with photo and biography), *Albums* (with multi-disc support), *Songs*, *Genres*, *Composers*, and *Playlists*.
- **Customizable sidebar**: reorder or hide library sections, with 3 independent zoom levels per view.
- **Multi-selection**: select multiple tracks or albums with `Ctrl`, `Shift`, or rubberband drag to queue, add to playlists, or remove in batch.
- **Managed drag-and-drop import**: dropping audio files or folders onto the window copies tracks and matching `.lrc` sidecars into `Rondino/Músicas/<Artist>/<Album>` while avoiding duplicates.
- **Library maintenance**: find duplicate tracks and clean up references to missing files.

### Playlists
- **Regular playlists and Playlist Folders** with drag-and-drop track reordering.
- **Smart Playlists** updated dynamically by rules (artist, album, genre, year, 1–5 star rating, plays, skips, format, and Lossless/Hi-Res quality).
- **`.m3u` / `.m3u8` import and export**.

### Now Playing, Lyrics & Online Services
- **Now Playing** in windowed or fullscreen mode (`F11`), with high-resolution artwork, adaptive album backdrop, centered lyrics, and an *Up Next* queue with recent history.
- **Synchronized lyrics**: word/syllable-synced (Enhanced LRC and TTML), line-synced (`.lrc`), and plain text.
- **Optional online services** (*Preferences → Services*): individually toggleable free providers for lyrics (**BetterLyrics**, **Unison**, **LRCMUX**, **LRCLIB**), covers and metadata (**iTunes**, **Deezer**, **MusicBrainz**), and artist photos/biographies (**Deezer**, **Wikipedia**) — per-item or in batch, always with a preview before applying.
- **Metadata & tag editing**: edit individual tracks or whole albums (tags, covers, lyrics, ratings, `E`/`C` advisories) and write changes directly back to `.mp3`, `.flac`, `.m4a`, `.ogg`, and `.opus` files.

### GNOME Integration
- Follows the system light/dark theme and accent color.
- MPRIS2 media controls, optional background playback when closing the window, and track-change notifications.
- Direct file opening for audio files and `.m3u`/`.m3u8` playlists from the file manager.

---

## Screenshots

| Home | Mixes & Top Artists |
| :---: | :---: |
| ![Home](docs/screenshots/01-home.png) | ![Personalized Mixes](docs/screenshots/02-home-mixes.png) |

| Now Playing & Synchronized Lyrics | Album Detail |
| :---: | :---: |
| ![Now Playing](docs/screenshots/03-now-playing.png) | ![Album Detail](docs/screenshots/04-album-detail.png) |

| Artists | Albums Grid |
| :---: | :---: |
| ![Artists](docs/screenshots/05-artists.png) | ![Albums](docs/screenshots/06-albums-grid.png) |

| Preferences | Audio & Equalizer |
| :---: | :---: |
| ![Preferences](docs/screenshots/07-preferences.png) | ![Equalizer](docs/screenshots/08-audio-eq.png) |

| Online Services | Smart Playlists |
| :---: | :---: |
| ![Online Services](docs/screenshots/09-services.png) | ![Smart Playlists](docs/screenshots/10-smart-playlist.png) |

---

## Installation

Prebuilt packages are available on [Releases](https://github.com/teteonauta/Rondino/releases):

### Flatpak
```bash
flatpak install rondino-1.0.0-x86_64.flatpak
flatpak run io.github.teteonauta.Rondino
```

### Fedora (RPM)
```bash
sudo dnf install ./rondino-1.0.0-1.noarch.rpm
```

### Ubuntu / Debian (DEB)
```bash
sudo apt install ./rondino_1.0.0-1_all.deb
```

### Running from source

Dependencies on Fedora:
```bash
sudo dnf install python3-gobject python3-cairo python3-pillow gtk4 libadwaita \
  gstreamer1 gstreamer1-plugins-base gstreamer1-plugins-good gstreamer1-plugins-ugly
```

Dependencies on Ubuntu / Debian:
```bash
sudo apt install python3-gi python3-gi-cairo python3-pil gir1.2-gtk-4.0 gir1.2-adw-1 \
  gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-base \
  gstreamer1.0-plugins-good gstreamer1.0-plugins-ugly
```

Run locally:
```bash
./run.sh
```

---

## Keyboard Shortcuts

Press `Ctrl + ?` inside Rondino to open the shortcuts dialog.

| Shortcut | Action |
| :--- | :--- |
| `Space` | Play / Pause |
| `Ctrl + →` / `Ctrl + ←` | Next / Previous track |
| `F11` | Toggle fullscreen in *Now Playing* |
| `Ctrl + F` | Search |
| `Ctrl + L` | Toggle Lyrics |
| `Ctrl + U` | Toggle *Up Next* queue |
| `Ctrl + N` | New playlist |
| `Ctrl + ,` | Preferences |
| `Ctrl + ?` | Keyboard shortcuts |
| `F5` / `Ctrl + R` | Refresh library |
| `Ctrl + +` / `Ctrl + -` / `Ctrl + 0` | Adjust icon size |
| `Ctrl + A` / `Delete` / `Esc` | Select all / Remove selected / Clear selection |
| `Ctrl + W` / `Ctrl + Q` | Close window / Quit |

---

## Tests and Packaging (`rondino-testing` branch)

```bash
python3 -m unittest discover -s tests -v
```

Packaging scripts (`.rpm`, `.deb`, and `.flatpak`) live under [`packaging/`](packaging/).

---

## License

Licensed under the **GNU General Public License v3.0 or later (GPL-3.0-or-later)**. See [LICENSE](LICENSE).
