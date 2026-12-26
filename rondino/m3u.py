"""M3U / M3U8 playlist import and export helpers."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlparse

from rondino.models import Playlist
from rondino.tag_writer import uri_to_local_path


def export_m3u8(playlist: Playlist, dest_path: Path) -> int:
    """Export `playlist` as a UTF-8 M3U8 playlist file. Returns number of exported tracks."""
    lines: list[str] = ["#EXTM3U", f"#PLAYLIST:{playlist.name}"]
    count = 0
    dest_dir = dest_path.resolve().parent

    for track in playlist.tracks:
        local_path = uri_to_local_path(track.uri)
        if local_path is None:
            continue
        dur = max(-1, int(track.duration or 0))
        artist = (track.artist or "").strip()
        title = (track.title or local_path.stem).strip()
        display = f"{artist} - {title}" if artist else title
        lines.append(f"#EXTINF:{dur},{display}")
        try:
            rel = local_path.resolve().relative_to(dest_dir)
            lines.append(rel.as_posix())
        except ValueError:
            lines.append(str(local_path.resolve()))
        count += 1

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return count


def parse_m3u_file(src_path: Path) -> tuple[str, list[Path]]:
    """Parse an M3U / M3U8 playlist file into `(playlist_name, resolved_paths)`."""
    raw = src_path.read_text(encoding="utf-8-sig", errors="replace")
    base_dir = src_path.resolve().parent
    name = src_path.stem.strip() or "Playlist Importada"
    paths: list[Path] = []

    for line in raw.splitlines():
        entry = line.strip()
        if not entry:
            continue
        if entry.startswith("#PLAYLIST:"):
            candidate = entry[len("#PLAYLIST:") :].strip()
            if candidate:
                name = candidate
            continue
        if entry.startswith("#"):
            continue
        if entry.startswith("file://"):
            parsed = urlparse(entry)
            p = Path(unquote(parsed.path))
        else:
            p = Path(entry.replace("\\", "/"))
            if not p.is_absolute():
                p = (base_dir / p).resolve()
        paths.append(p)

    return name, paths
