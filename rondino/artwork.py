"""Procedural high-DPI album cover generator using Cairo and Gdk.Texture.

Produces crisp, visually distinct artwork for mock albums and playlists without
requiring external image assets or extra Python dependencies.
"""

from __future__ import annotations

from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import logging
import math
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cairo
import gi
from PIL import Image

gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ArtworkStyle:
    bg_start: tuple[float, float, float]
    bg_end: tuple[float, float, float]
    accent_a: tuple[float, float, float]
    accent_b: tuple[float, float, float]
    motif: str
    monogram: str = ""


def _hex(code: str) -> tuple[float, float, float]:
    code = code.lstrip("#")
    return (
        int(code[0:2], 16) / 255.0,
        int(code[2:4], 16) / 255.0,
        int(code[4:6], 16) / 255.0,
    )


PRESET_STYLES: dict[str, ArtworkStyle] = {
    "alb-aurora": ArtworkStyle(
        bg_start=_hex("#0f2027"),
        bg_end=_hex("#2c5364"),
        accent_a=_hex("#38ef7d"),
        accent_b=_hex("#7f7fd5"),
        motif="aurora",
        monogram="AU",
    ),
    "alb-horizonte": ArtworkStyle(
        bg_start=_hex("#e65c00"),
        bg_end=_hex("#f9d423"),
        accent_a=_hex("#ff3d68"),
        accent_b=_hex("#fff3c4"),
        motif="sunburst",
        monogram="HO",
    ),
    "alb-nocturne": ArtworkStyle(
        bg_start=_hex("#141e30"),
        bg_end=_hex("#243b55"),
        accent_a=_hex("#c084fc"),
        accent_b=_hex("#60a5fa"),
        motif="vinyl",
        monogram="NO",
    ),
    "alb-verao": ArtworkStyle(
        bg_start=_hex("#11998e"),
        bg_end=_hex("#38ef7d"),
        accent_a=_hex("#ffe259"),
        accent_b=_hex("#ffffff"),
        motif="waves",
        monogram="VE",
    ),
    "alb-cidades": ArtworkStyle(
        bg_start=_hex("#232526"),
        bg_end=_hex("#414345"),
        accent_a=_hex("#ff6b6b"),
        accent_b=_hex("#feca57"),
        motif="bauhaus",
        monogram="CI",
    ),
    "alb-analogico": ArtworkStyle(
        bg_start=_hex("#4b134f"),
        bg_end=_hex("#c94b4b"),
        accent_a=_hex("#f8b500"),
        accent_b=_hex("#fceabb"),
        motif="rings",
        monogram="AN",
    ),
    "alb-serra": ArtworkStyle(
        bg_start=_hex("#1d4350"),
        bg_end=_hex("#a43931"),
        accent_a=_hex("#f5af19"),
        accent_b=_hex("#f1f5f9"),
        motif="mountains",
        monogram="SE",
    ),
    "alb-sinais": ArtworkStyle(
        bg_start=_hex("#000428"),
        bg_end=_hex("#004e92"),
        accent_a=_hex("#00d2ff"),
        accent_b=_hex("#928dab"),
        motif="bars",
        monogram="SI",
    ),
    "alb-jardim": ArtworkStyle(
        bg_start=_hex("#355c7d"),
        bg_end=_hex("#c06c84"),
        accent_a=_hex("#f8b195"),
        accent_b=_hex("#f67280"),
        motif="petals",
        monogram="JA",
    ),
    "alb-cosmos": ArtworkStyle(
        bg_start=_hex("#0f0c29"),
        bg_end=_hex("#302b63"),
        accent_a=_hex("#f953c6"),
        accent_b=_hex("#4facfe"),
        motif="orbit",
        monogram="CO",
    ),
    "pl-favoritas": ArtworkStyle(
        bg_start=_hex("#1a5fb4"),  # Libadwaita Blue 5
        bg_end=_hex("#62a0ea"),    # Libadwaita Blue 2
        accent_a=_hex("#ffffff"),
        accent_b=_hex("#99c1f1"),  # Libadwaita Blue 1
        motif="star",
        monogram="FA",
    ),
    "pl-foco": ArtworkStyle(
        bg_start=_hex("#1e3c72"),
        bg_end=_hex("#2a5298"),
        accent_a=_hex("#56ccf2"),
        accent_b=_hex("#bb6bd9"),
        motif="bars",
        monogram="FO",
    ),
    "pl-chuva": ArtworkStyle(
        bg_start=_hex("#2c3e50"),
        bg_end=_hex("#4ca1af"),
        accent_a=_hex("#a8edea"),
        accent_b=_hex("#fed6e3"),
        motif="waves",
        monogram="CH",
    ),
    "no-cover": ArtworkStyle(
        bg_start=_hex("#2e2f34"),
        bg_end=_hex("#3f4148"),
        accent_a=_hex("#8b8e99"),
        accent_b=_hex("#b5b8c2"),
        motif="vinyl",
        monogram="",
    ),
}

_FALLBACK_PALETTES = [
    (_hex("#3a1c71"), _hex("#d76d77"), _hex("#ffaf7b"), _hex("#ffffff"), "orbit"),
    (_hex("#134e5e"), _hex("#71b280"), _hex("#e8f5e9"), _hex("#ffe082"), "waves"),
    (_hex("#283c86"), _hex("#45a247"), _hex("#a8ff78"), _hex("#ffffff"), "bauhaus"),
    (_hex("#536976"), _hex("#292e49"), _hex("#bbd2c5"), _hex("#f7971e"), "vinyl"),
    (_hex("#833ab4"), _hex("#fd1d1d"), _hex("#fcb045"), _hex("#ffffff"), "rings"),
]

_TEXTURE_CACHE: OrderedDict[tuple[str, int], Gdk.Texture] = OrderedDict()
_TEXTURE_CACHE_MAX: int = 48
_FILE_TEXTURE_CACHE: OrderedDict[tuple[str, int], tuple[Gdk.Texture, int]] = OrderedDict()
_FILE_TEXTURE_CACHE_BYTES: int = 0
_FILE_TEXTURE_CACHE_MAX_BYTES: int = 18 * 1024 * 1024  # 18 MB RAM cap (lean & crisp)
_CACHE_LOCK = threading.Lock()
_IN_FLIGHT: dict[tuple[str, int], list[Callable[[Gdk.Texture | None], None]]] = {}
_PENDING_QUEUE: deque[tuple[str, int]] = deque()
_ACTIVE_DECODES: int = 0
_MAX_CONCURRENT_DECODES: int = 12  # caps in-flight RGB buffers while saturating fast CPUs
_DECODE_POOL = ThreadPoolExecutor(
    max_workers=min(4, max(2, (os.cpu_count() or 4) // 2)),
    thread_name_prefix="rondino-art",
)
_SHUTDOWN: bool = False
_THUMB_CACHE_DIR: Path | None = None
_PLACEHOLDER_TEX: Gdk.Texture | None = None

PLAYLIST_COVER_PRESETS: list[str] = [
    "pl-foco",
    "pl-chuva",
    "alb-aurora",
    "alb-horizonte",
    "alb-nocturne",
    "alb-verao",
    "alb-cidades",
    "alb-analogico",
    "alb-cosmos",
]


def _bucket_size(size: int) -> int:
    """Snap cover requests to 4 crisp tiers (96px lists / 256px grids / 512px banners / 1000px stage HD)."""
    if size <= 96:
        return 96
    if size <= 420:
        return 256
    if size <= 640:
        return 512
    return 1000


def trim_texture_cache(target_bytes: int = 8 * 1024 * 1024) -> None:
    """Evict least-recently-used decoded cover textures down to `target_bytes`."""
    global _FILE_TEXTURE_CACHE_BYTES
    with _CACHE_LOCK:
        while _FILE_TEXTURE_CACHE_BYTES > target_bytes and len(_FILE_TEXTURE_CACHE) > 8:
            _ev_key, (_ev_tex, ev_bytes) = _FILE_TEXTURE_CACHE.popitem(last=False)
            _FILE_TEXTURE_CACHE_BYTES -= ev_bytes
        while len(_TEXTURE_CACHE) > 20:
            _TEXTURE_CACHE.popitem(last=False)


def _get_thumb_cache_dir() -> Path:
    global _THUMB_CACHE_DIR
    if _THUMB_CACHE_DIR is None:
        d = Path(GLib.get_user_cache_dir()) / "rondino" / "thumbs"
        d.mkdir(parents=True, exist_ok=True)
        _THUMB_CACHE_DIR = d
    return _THUMB_CACHE_DIR


def get_placeholder_texture() -> Gdk.Texture:
    """Return a shared, zero-cost neutral placeholder texture while async covers load."""
    global _PLACEHOLDER_TEX
    if _PLACEHOLDER_TEX is None:
        # 4x4 soft neutral RGBA block (scaled smoothly on GPU)
        rgba = bytes([128, 128, 136, 36] * 16)
        _PLACEHOLDER_TEX = Gdk.MemoryTexture.new(
            4, 4, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(rgba), 16
        )
    return _PLACEHOLDER_TEX


def _cache_put_file_texture(key: tuple[str, int], tex: Gdk.Texture) -> None:
    global _FILE_TEXTURE_CACHE_BYTES
    est_bytes = max(1, tex.get_width() * tex.get_height() * 3)
    with _CACHE_LOCK:
        old = _FILE_TEXTURE_CACHE.pop(key, None)
        if old is not None:
            _FILE_TEXTURE_CACHE_BYTES -= old[1]
        _FILE_TEXTURE_CACHE[key] = (tex, est_bytes)
        _FILE_TEXTURE_CACHE_BYTES += est_bytes
        while (
            _FILE_TEXTURE_CACHE_BYTES > _FILE_TEXTURE_CACHE_MAX_BYTES
            and len(_FILE_TEXTURE_CACHE) > 16
        ):
            _ev_key, (_ev_tex, ev_bytes) = _FILE_TEXTURE_CACHE.popitem(last=False)
            _FILE_TEXTURE_CACHE_BYTES -= ev_bytes


def _cache_get_file_texture(key: tuple[str, int]) -> Gdk.Texture | None:
    with _CACHE_LOCK:
        entry = _FILE_TEXTURE_CACHE.get(key)
        if entry is not None:
            _FILE_TEXTURE_CACHE.move_to_end(key)
            return entry[0]
        return None


def decode_square_rgb_bytes(image_path: str, size: int) -> tuple[bytes, int] | None:
    """Decode `image_path` to bucketed square RGB bytes (safe on worker threads)."""
    bucket = _bucket_size(size)
    return _decode_square_rgb_bytes(image_path, bucket)


def rgb_bytes_to_texture(rgb_bytes: bytes, side: int) -> Gdk.Texture:
    """Create a Gdk.MemoryTexture from RGB bytes (call on the GTK main thread)."""
    return _rgb_bytes_to_texture(rgb_bytes, side)


def _decode_square_rgb_bytes(image_path: str, bucket: int) -> tuple[bytes, int] | None:
    """Decode & center-crop `image_path` up to `bucket x bucket` RGB bytes (never upscaling)."""
    if not image_path:
        return None
    try:
        st = os.stat(image_path)
    except OSError:
        return None

    thumb_dir = _get_thumb_cache_dir()
    key_str = f"{image_path}|{st.st_mtime_ns}|{st.st_size}|{bucket}"
    thumb_name = f"{hashlib.sha1(key_str.encode('utf-8')).hexdigest()[:20]}_{bucket}.jpg"
    thumb_path = thumb_dir / thumb_name

    # Fast path: pre-scaled disk thumbnail
    if thumb_path.is_file():
        try:
            with Image.open(thumb_path) as tim:
                if tim.mode != "RGB":
                    tim = tim.convert("RGB")
                tw, th = tim.size
                if tw > 0 and tw == th and tw <= bucket:
                    return tim.tobytes(), tw
                target_side = min(max(1, min(tw, th)), bucket)
                if tw != th:
                    s = min(tw, th)
                    tim = tim.crop(((tw - s) // 2, (th - s) // 2, (tw + s) // 2, (th + s) // 2))
                if tim.size != (target_side, target_side):
                    tim = tim.resize((target_side, target_side), Image.Resampling.LANCZOS)
                return tim.tobytes(), target_side
        except Exception:
            pass

    # Slow path (runs once per unique cover & bucket): decode using JPEG draft + LANCZOS
    try:
        with Image.open(image_path) as img:
            if bucket <= 256:
                try:
                    img.draft("RGB", (bucket * 2, bucket * 2))
                except Exception:
                    pass
            if img.mode != "RGB":
                img = img.convert("RGB")
            w, h = img.size
            if w <= 0 or h <= 0:
                return None
            side = min(w, h)
            left = (w - side) // 2
            top = (h - side) // 2
            if w != h:
                img = img.crop((left, top, left + side, top + side))
            target_side = min(side, bucket)
            if side > target_side:
                img = img.resize((target_side, target_side), Image.Resampling.LANCZOS)
            rgb_bytes = img.tobytes()
            tmp_path = thumb_path.with_name(
                f".{thumb_path.name}.{threading.get_ident()}.tmp"
            )
            try:
                if bucket >= 512:
                    img.save(tmp_path, format="JPEG", quality=95, subsampling=0)
                else:
                    img.save(tmp_path, format="JPEG", quality=88)
                os.replace(tmp_path, thumb_path)
            except OSError as exc:
                logger.debug("Falha ao gravar thumbnail %s: %s", thumb_path, exc)
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            return rgb_bytes, target_side
    except Exception:
        # Fallback to GdkPixbuf for exotic formats (e.g. SVG), preserving aspect ratio via center-crop
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(image_path)
            if pixbuf is None:
                return None
            pw, ph = pixbuf.get_width(), pixbuf.get_height()
            if pw <= 0 or ph <= 0:
                return None
            mode = "RGBA" if pixbuf.get_has_alpha() else "RGB"
            im = Image.frombytes(
                mode, (pw, ph), pixbuf.get_pixels(),
                "raw", mode, pixbuf.get_rowstride(),
            )
            if mode != "RGB":
                im = im.convert("RGB")
            side = min(pw, ph)
            if pw != ph:
                left = (pw - side) // 2
                top = (ph - side) // 2
                im = im.crop((left, top, left + side, top + side))
            target_side = min(side, bucket)
            if side > target_side:
                im = im.resize((target_side, target_side), Image.Resampling.LANCZOS)
            return im.tobytes(), target_side
        except Exception as exc:
            logger.debug("Falha ao decodificar imagem %s: %s", image_path, exc)
            return None


def _rgb_bytes_to_texture(rgb_bytes: bytes, side: int) -> Gdk.Texture:
    return Gdk.MemoryTexture.new(
        side,
        side,
        Gdk.MemoryFormat.R8G8B8,
        GLib.Bytes.new(rgb_bytes),
        side * 3,
    )


def load_square_image_texture(image_path: str, size: int = 256) -> Gdk.Texture | None:
    """Load an image from disk (using RAM + disk thumb cache), center-cropped square."""
    if not image_path:
        return None
    bucket = _bucket_size(size)
    cache_key = (image_path, bucket)
    cached = _cache_get_file_texture(cache_key)
    if cached is not None:
        return cached

    decoded = _decode_square_rgb_bytes(image_path, bucket)
    if decoded is None:
        return None
    rgb, actual_side = decoded
    tex = _rgb_bytes_to_texture(rgb, actual_side)
    _cache_put_file_texture(cache_key, tex)
    return tex


def shutdown_artwork_pool() -> None:
    """Stop background artwork decoding cleanly on application shutdown."""
    global _SHUTDOWN
    _SHUTDOWN = True
    with _CACHE_LOCK:
        _PENDING_QUEUE.clear()
        _IN_FLIGHT.clear()
    _DECODE_POOL.shutdown(wait=False, cancel_futures=True)


def _pump_decode_queue() -> None:
    """Submit pending thumbnail decodes up to _MAX_CONCURRENT_DECODES (main-thread driven)."""
    global _ACTIVE_DECODES
    if _SHUTDOWN:
        return
    while _ACTIVE_DECODES < _MAX_CONCURRENT_DECODES and _PENDING_QUEUE:
        cache_key = _PENDING_QUEUE.popleft()
        image_path, bucket = cache_key
        _ACTIVE_DECODES += 1

        def _worker(path=image_path, bkt=bucket, key=cache_key) -> None:
            if _SHUTDOWN:
                return
            try:
                decoded = _decode_square_rgb_bytes(path, bkt)
            except Exception as exc:
                logger.debug("Erro no worker de capa %s: %s", path, exc)
                decoded = None

            def _deliver() -> bool:
                global _ACTIVE_DECODES
                _ACTIVE_DECODES = max(0, _ACTIVE_DECODES - 1)
                if _SHUTDOWN:
                    return False
                tex = (
                    _rgb_bytes_to_texture(decoded[0], decoded[1])
                    if decoded is not None
                    else None
                )
                if tex is not None:
                    _cache_put_file_texture(key, tex)
                with _CACHE_LOCK:
                    cbs = _IN_FLIGHT.pop(key, [])
                for cb in cbs:
                    try:
                        cb(tex)
                    except Exception as exc:
                        logger.debug("Erro no callback de capa %s: %s", path, exc)
                _pump_decode_queue()
                return False

            GLib.idle_add(_deliver, priority=GLib.PRIORITY_LOW)

        try:
            _DECODE_POOL.submit(_worker)
        except RuntimeError:
            _ACTIVE_DECODES = max(0, _ACTIVE_DECODES - 1)
            break


def load_square_image_async(
    image_path: str,
    size: int,
    on_ready: Callable[[Gdk.Texture | None], None],
) -> Gdk.Texture | None:
    """Return cached texture immediately if in RAM, else decode off the main thread."""
    if not image_path or _SHUTDOWN:
        return None
    bucket = _bucket_size(size)
    cache_key = (image_path, bucket)
    cached = _cache_get_file_texture(cache_key)
    if cached is not None:
        return cached

    with _CACHE_LOCK:
        waiters = _IN_FLIGHT.get(cache_key)
        if waiters is not None:
            waiters.append(on_ready)
            return None
        _IN_FLIGHT[cache_key] = [on_ready]

    _PENDING_QUEUE.append(cache_key)
    _pump_decode_queue()
    return None


def load_item_cover_async(
    item: object,
    size: int,
    on_ready: Callable[[Gdk.Texture], None],
) -> Gdk.Texture:
    """Return immediate texture (RAM hit or lightweight placeholder) and resolve async if needed."""
    cover_id = getattr(item, "cover_id", "") or ""
    cover_path = getattr(item, "cover_path", "") or ""
    if not cover_path:
        return get_cover_texture(cover_id, size=_bucket_size(size))

    def _cb(tex: Gdk.Texture | None) -> None:
        on_ready(tex if tex is not None else get_cover_texture(cover_id, size=_bucket_size(size)))

    hit = load_square_image_async(cover_path, size=size, on_ready=_cb)
    if hit is not None:
        return hit
    return get_placeholder_texture()


def get_playlist_cover_texture(
    cover_id: str, cover_path: str = "", size: int = 256
) -> Gdk.Texture:
    """Return custom image texture if set and valid, otherwise the procedural cover."""
    if cover_path:
        custom = load_square_image_texture(cover_path, size=size)
        if custom is not None:
            return custom
    return get_cover_texture(cover_id, size=_bucket_size(size))


def get_item_cover_texture(item: object, size: int = 256) -> Gdk.Texture:
    """Resolve cover texture for a Track, Album, or Playlist (supports custom cover_path)."""
    cover_id = getattr(item, "cover_id", "") or ""
    cover_path = getattr(item, "cover_path", "") or ""
    return get_playlist_cover_texture(cover_id, cover_path, size=size)


def _style_for_id(cover_id: str) -> ArtworkStyle:
    if cover_id in PRESET_STYLES:
        return PRESET_STYLES[cover_id]
    digest = hashlib.sha256(cover_id.encode("utf-8")).digest()
    bg_s, bg_e, acc_a, acc_b, motif = _FALLBACK_PALETTES[digest[0] % len(_FALLBACK_PALETTES)]
    return ArtworkStyle(bg_s, bg_e, acc_a, acc_b, motif, "")


def _draw_motif(ctx: cairo.Context, style: ArtworkStyle, size: float) -> None:
    r1, g1, b1 = style.accent_a
    r2, g2, b2 = style.accent_b
    motif = style.motif

    if motif == "star":
        # Crisp 5-pointed star matching GTK's starred-symbolic icon over Adwaita blue
        cx, cy = size * 0.5, size * 0.51
        outer_r = size * 0.30
        inner_r = size * 0.135

        # Subtle luminous halo behind the star
        glow = cairo.RadialGradient(cx, cy, outer_r * 0.15, cx, cy, size * 0.48)
        glow.add_color_stop_rgba(0.0, r2, g2, b2, 0.36)
        glow.add_color_stop_rgba(1.0, r2, g2, b2, 0.0)
        ctx.set_source(glow)
        ctx.arc(cx, cy, size * 0.48, 0, math.tau)
        ctx.fill()

        def _star_path(ox: float, oy: float, r_out: float, r_in: float) -> None:
            ctx.new_path()
            for i in range(10):
                angle = -math.pi / 2.0 + i * (math.pi / 5.0)
                rad = r_out if i % 2 == 0 else r_in
                px = ox + math.cos(angle) * rad
                py = oy + math.sin(angle) * rad
                if i == 0:
                    ctx.move_to(px, py)
                else:
                    ctx.line_to(px, py)
            ctx.close_path()

        # Soft drop shadow for subtle depth
        ctx.save()
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        _star_path(cx, cy + size * 0.02, outer_r, inner_r)
        ctx.set_source_rgba(0.05, 0.18, 0.42, 0.24)
        ctx.fill_preserve()
        ctx.set_line_width(size * 0.032)
        ctx.stroke()

        # Main crisp white star with softly rounded corners
        _star_path(cx, cy, outer_r, inner_r)
        ctx.set_source_rgba(r1, g1, b1, 0.96)
        ctx.fill_preserve()
        ctx.set_line_width(size * 0.028)
        ctx.stroke()
        ctx.restore()

    elif motif == "vinyl":
        cx, cy = size * 0.5, size * 0.5
        ctx.set_source_rgba(0.06, 0.07, 0.10, 0.78)
        ctx.arc(cx, cy, size * 0.37, 0, math.tau)
        ctx.fill()
        for frac in (0.33, 0.28, 0.23):
            ctx.set_source_rgba(1, 1, 1, 0.12)
            ctx.set_line_width(size * 0.008)
            ctx.arc(cx, cy, size * frac, 0, math.tau)
            ctx.stroke()
        ctx.set_source_rgba(r1, g1, b1, 0.92)
        ctx.arc(cx, cy, size * 0.14, 0, math.tau)
        ctx.fill()
        ctx.set_source_rgba(0.1, 0.12, 0.16, 0.95)
        ctx.arc(cx, cy, size * 0.035, 0, math.tau)
        ctx.fill()

    elif motif == "sunburst":
        ctx.set_source_rgba(r2, g2, b2, 0.90)
        ctx.arc(size * 0.5, size * 0.48, size * 0.24, 0, math.tau)
        ctx.fill()
        ctx.set_source_rgba(r1, g1, b1, 0.65)
        ctx.rectangle(0, size * 0.62, size, size * 0.38)
        ctx.fill()
        for i in range(4):
            y = size * (0.67 + i * 0.075)
            ctx.set_source_rgba(1, 1, 1, 0.35 - i * 0.06)
            ctx.rectangle(size * (0.14 + i * 0.07), y, size * (0.72 - i * 0.14), size * 0.025)
            ctx.fill()

    elif motif == "aurora":
        for idx, (col, offset, amp) in enumerate(
            [
                ((r1, g1, b1, 0.58), 0.42, 0.12),
                ((r2, g2, b2, 0.50), 0.56, 0.14),
                ((1.0, 1.0, 1.0, 0.22), 0.68, 0.08),
            ]
        ):
            ctx.set_source_rgba(*col)
            ctx.move_to(0, size)
            steps = 24
            for s in range(steps + 1):
                x = (s / steps) * size
                y = size * offset + math.sin((s / steps) * math.tau + idx * 1.1) * (size * amp)
                ctx.line_to(x, y)
            ctx.line_to(size, size)
            ctx.close_path()
            ctx.fill()

    elif motif == "waves":
        for i in range(5):
            ctx.set_source_rgba(r2, g2, b2, 0.16 + i * 0.08)
            ctx.set_line_width(size * 0.035)
            ctx.move_to(-size * 0.05, size * (0.28 + i * 0.13))
            ctx.curve_to(
                size * 0.30,
                size * (0.12 + i * 0.13),
                size * 0.65,
                size * (0.44 + i * 0.13),
                size * 1.05,
                size * (0.26 + i * 0.13),
            )
            ctx.stroke()
        ctx.set_source_rgba(r1, g1, b1, 0.85)
        ctx.arc(size * 0.72, size * 0.28, size * 0.12, 0, math.tau)
        ctx.fill()

    elif motif == "bauhaus":
        ctx.set_source_rgba(r1, g1, b1, 0.90)
        ctx.rectangle(size * 0.14, size * 0.14, size * 0.34, size * 0.34)
        ctx.fill()
        ctx.set_source_rgba(r2, g2, b2, 0.90)
        ctx.arc(size * 0.65, size * 0.62, size * 0.23, 0, math.tau)
        ctx.fill()
        ctx.set_source_rgba(1, 1, 1, 0.20)
        ctx.rectangle(size * 0.48, size * 0.14, size * 0.38, size * 0.18)
        ctx.fill()
        ctx.set_source_rgba(0, 0, 0, 0.28)
        ctx.rectangle(size * 0.14, size * 0.56, size * 0.28, size * 0.30)
        ctx.fill()

    elif motif == "rings":
        cx, cy = size * 0.5, size * 0.5
        for idx, frac in enumerate((0.40, 0.30, 0.20, 0.10)):
            col = (r1, g1, b1) if idx % 2 == 0 else (r2, g2, b2)
            ctx.set_source_rgba(*col, 0.72 - idx * 0.10)
            ctx.set_line_width(size * 0.045)
            ctx.arc(cx, cy, size * frac, 0, math.tau)
            ctx.stroke()

    elif motif == "mountains":
        ctx.set_source_rgba(r1, g1, b1, 0.85)
        ctx.arc(size * 0.72, size * 0.26, size * 0.13, 0, math.tau)
        ctx.fill()
        ctx.set_source_rgba(0.08, 0.12, 0.18, 0.52)
        ctx.move_to(0, size)
        ctx.line_to(size * 0.32, size * 0.44)
        ctx.line_to(size * 0.68, size * 0.80)
        ctx.line_to(size, size * 0.54)
        ctx.line_to(size, size)
        ctx.close_path()
        ctx.fill()
        ctx.set_source_rgba(r2, g2, b2, 0.22)
        ctx.move_to(0, size)
        ctx.line_to(size * 0.56, size * 0.52)
        ctx.line_to(size, size * 0.88)
        ctx.line_to(size, size)
        ctx.close_path()
        ctx.fill()

    elif motif == "bars":
        heights = (0.28, 0.52, 0.72, 0.44, 0.64, 0.36, 0.54)
        bar_w = size * 0.075
        gap = size * 0.035
        total_w = len(heights) * bar_w + (len(heights) - 1) * gap
        start_x = (size - total_w) / 2.0
        for idx, h in enumerate(heights):
            x = start_x + idx * (bar_w + gap)
            bh = size * h * 0.68
            y = (size - bh) / 2.0
            col = (r1, g1, b1, 0.88) if idx % 2 == 0 else (r2, g2, b2, 0.68)
            ctx.set_source_rgba(*col)
            rad = bar_w / 2.0
            ctx.new_sub_path()
            ctx.arc(x + rad, y + rad, rad, math.pi, 0)
            ctx.arc(x + rad, y + bh - rad, rad, 0, math.pi)
            ctx.close_path()
            ctx.fill()

    elif motif == "petals":
        cx, cy = size * 0.5, size * 0.5
        for i in range(6):
            angle = i * (math.tau / 6.0)
            px = cx + math.cos(angle) * size * 0.17
            py = cy + math.sin(angle) * size * 0.17
            col = (r1, g1, b1, 0.56) if i % 2 == 0 else (r2, g2, b2, 0.56)
            ctx.set_source_rgba(*col)
            ctx.arc(px, py, size * 0.17, 0, math.tau)
            ctx.fill()
        ctx.set_source_rgba(1, 1, 1, 0.82)
        ctx.arc(cx, cy, size * 0.08, 0, math.tau)
        ctx.fill()

    else:  # orbit
        cx, cy = size * 0.5, size * 0.5
        ctx.set_source_rgba(1, 1, 1, 0.22)
        ctx.set_line_width(size * 0.015)
        for frac in (0.24, 0.36):
            ctx.arc(cx, cy, size * frac, 0, math.tau)
            ctx.stroke()
        ctx.set_source_rgba(r1, g1, b1, 0.90)
        ctx.arc(cx, cy, size * 0.13, 0, math.tau)
        ctx.fill()
        ctx.set_source_rgba(r2, g2, b2, 0.95)
        ctx.arc(cx + size * 0.24, cy - size * 0.12, size * 0.055, 0, math.tau)
        ctx.fill()
        ctx.set_source_rgba(1, 1, 1, 0.90)
        ctx.arc(cx - size * 0.26, cy + size * 0.22, size * 0.038, 0, math.tau)
        ctx.fill()


def get_cover_texture(cover_id: str, size: int = 256) -> Gdk.Texture:
    """Return a cached Gdk.Texture for the given cover_id and pixel size."""
    key = (cover_id, size)
    cached = _TEXTURE_CACHE.get(key)
    if cached is not None:
        _TEXTURE_CACHE.move_to_end(key)
        return cached

    style = _style_for_id(cover_id)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    ctx = cairo.Context(surface)

    # Diagonal gradient background
    grad = cairo.LinearGradient(0, 0, size, size)
    grad.add_color_stop_rgb(0.0, *style.bg_start)
    grad.add_color_stop_rgb(1.0, *style.bg_end)
    ctx.set_source(grad)
    ctx.rectangle(0, 0, size, size)
    ctx.fill()

    # Artistic geometric motif
    _draw_motif(ctx, style, float(size))

    # Subtle top-left gloss highlight for depth
    gloss = cairo.LinearGradient(0, 0, 0, size * 0.55)
    gloss.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.14)
    gloss.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
    ctx.set_source(gloss)
    ctx.rectangle(0, 0, size, size * 0.55)
    ctx.fill()

    buf = io.BytesIO()
    try:
        surface.write_to_png(buf)
    finally:
        surface.finish()
    texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(buf.getvalue()))
    _TEXTURE_CACHE[key] = texture
    _TEXTURE_CACHE.move_to_end(key)
    while len(_TEXTURE_CACHE) > _TEXTURE_CACHE_MAX:
        _TEXTURE_CACHE.popitem(last=False)
    return texture
