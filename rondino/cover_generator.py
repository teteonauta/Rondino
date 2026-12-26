"""Dynamic Apple Music (iOS 17.1+) style typographic playlist cover generator.

Generates crisp 600x600 square PNG playlist artwork using PyCairo + PangoCairo
(with Pillow for dominant color palette extraction from track covers). Supports:
- Intelligent saturated color extraction from up to 4 playlist tracks
- Live GNOME / Libadwaita system accent color gradients for 'Favoritas' & empty playlists
- 4 distinct Apple Music-inspired geometric/gradient visual presets
- WCAG 2.1 relative-luminance contrast guarantee for crisp typography
- Asynchronous disk-cached loading in ~/.cache/rondino/playlist_covers/
- Automatic live updates when the GNOME accent color changes
"""

from __future__ import annotations

from collections import OrderedDict
import colorsys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import io
import logging
import math
import os
from pathlib import Path
import re
import threading
from typing import Callable

import cairo
import gi
from PIL import Image, ImageFilter, ImageOps

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("GLib", "2.0")
gi.require_version("GObject", "2.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, Gdk, GLib, GObject, Gtk, Pango, PangoCairo

from rondino.artwork import (
    decode_square_rgb_bytes,
    load_square_image_async,
    load_square_image_texture,
    rgb_bytes_to_texture,
)
from rondino.models import Playlist

logger = logging.getLogger(__name__)

COVER_RENDER_SIZE = 600
COVER_TITLE_FONT_SIZE = 92  # fixed large Apple Music editorial size at 600x600
COVER_TITLE_MIN_FONT_SIZE = 38  # progressive shrink floor only after exceeding 3 lines
_RENDER_VERSION = "v5"

# 4 Apple Music-inspired visual composition presets
COVER_STYLE_PRESETS: tuple[tuple[str, str], ...] = (
    ("style-aurora", "Ondas Suaves"),
    ("style-radial", "Esferas Difusas"),
    ("style-prism", "Blocos Geométricos"),
    ("style-horizon", "Degradê Editorial"),
)
COVER_STYLE_IDS: tuple[str, ...] = tuple(sid for sid, _ in COVER_STYLE_PRESETS)

RGB = tuple[float, float, float]  # normalized 0.0..1.0

_DEFAULT_ACCENT_RGB: RGB = (0.2078, 0.5176, 0.8941)  # Adwaita Blue (#3584e4)
_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_-]+")

# Curated vivid base colors for common music genres (keywords matched case-insensitively)
_GENRE_KEYWORD_COLORS: tuple[tuple[tuple[str, ...], RGB], ...] = (
    (("psychedelic", "psicodél", "psicodel", "shoegaze"), (0.55, 0.18, 0.79)),
    (("rock", "punk", "grunge", "garage"), (0.84, 0.16, 0.22)),
    (("pop", "dance", "disco", "k-pop", "j-pop"), (0.90, 0.22, 0.45)),
    (("electronic", "eletrôn", "eletron", "synth", "edm", "house", "techno", "trance"), (0.04, 0.58, 0.78)),
    (("jazz", "blues", "swing"), (0.85, 0.47, 0.04)),
    (("soul", "funk", "r&b", "rnb"), (0.64, 0.11, 0.69)),
    (("hip-hop", "hip hop", "rap", "trap"), (0.92, 0.35, 0.05)),
    (("classical", "clássic", "classic", "orchestr", "erudit", "piano"), (0.58, 0.15, 0.28)),
    (("indie", "alternative", "alternativ"), (0.08, 0.60, 0.44)),
    (("metal", "heavy", "hardcore", "thrash"), (0.30, 0.15, 0.60)),
    (("folk", "acoustic", "acústic", "acustic", "country", "sertanej"), (0.72, 0.35, 0.07)),
    (("mpb", "bossa", "samba", "pagode", "reggae", "latin", "salsa"), (0.05, 0.58, 0.53)),
    (("soundtrack", "trilha", "score", "cinematic", "ost"), (0.12, 0.34, 0.82)),
    (("ambient", "lo-fi", "lofi", "chill", "new age"), (0.16, 0.45, 0.62)),
)

_GENRE_FALLBACK_COLORS: tuple[RGB, ...] = (
    (0.84, 0.18, 0.32),
    (0.14, 0.54, 0.82),
    (0.56, 0.20, 0.78),
    (0.08, 0.62, 0.48),
    (0.90, 0.38, 0.08),
    (0.76, 0.16, 0.56),
    (0.18, 0.40, 0.84),
    (0.82, 0.52, 0.06),
    (0.06, 0.56, 0.66),
    (0.46, 0.24, 0.76),
    (0.74, 0.24, 0.18),
    (0.16, 0.58, 0.32),
)


def _genre_color_and_style(genre_name: str, accent_rgb: RGB) -> tuple[RGB, str, bool]:
    """Choose a distinct vibrant base color and visual preset for a music genre."""
    norm = genre_name.strip().casefold()
    if not norm or norm == "sem gênero":
        return accent_rgb, "style-horizon", True

    digest = hashlib.sha256(norm.encode("utf-8")).digest()
    style_id = COVER_STYLE_IDS[digest[1] % len(COVER_STYLE_IDS)]

    for keywords, rgb in _GENRE_KEYWORD_COLORS:
        if any(kw in norm for kw in keywords):
            return rgb, style_id, False

    return _GENRE_FALLBACK_COLORS[digest[0] % len(_GENRE_FALLBACK_COLORS)], style_id, False


@dataclass(frozen=True)
class CoverSpec:
    """Immutable render specification captured on the GTK main thread for worker threads."""

    playlist_id: str
    title: str
    style_id: str
    is_favorites: bool
    custom_cover_path: str
    track_cover_paths: tuple[str, ...]
    track_fingerprint: str
    accent_rgb: RGB
    accent_hex: str
    font_family: str
    uses_accent: bool


# ------------------------------------------------------------------
# Color science & WCAG contrast helpers
# ------------------------------------------------------------------


def _rgb_to_hex(rgb: RGB) -> str:
    r = max(0, min(255, int(round(rgb[0] * 255))))
    g = max(0, min(255, int(round(rgb[1] * 255))))
    b = max(0, min(255, int(round(rgb[2] * 255))))
    return f"#{r:02x}{g:02x}{b:02x}"


def _srgb_channel_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb: RGB) -> float:
    """Compute WCAG 2.1 relative luminance (0.0 black .. 1.0 white)."""
    r = _srgb_channel_to_linear(max(0.0, min(1.0, rgb[0])))
    g = _srgb_channel_to_linear(max(0.0, min(1.0, rgb[1])))
    b = _srgb_channel_to_linear(max(0.0, min(1.0, rgb[2])))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def normalize_surface_palette(palette: list[RGB] | None) -> list[RGB]:
    """Build a unified 4-color [base, primary, secondary, accent] palette shared by all tinted surfaces."""
    if palette and len(palette) >= 2:
        out = list(palette[:4])
        while len(out) < 4:
            out.append(out[-1])

        hsvs = [colorsys.rgb_to_hsv(*c) for c in out]
        avg_sat = sum(s for _h, s, _v in hsvs) / 4.0
        if avg_sat < 0.14:
            # Preserve true monochrome / grayscale / silver tones extracted from B&W covers
            # instead of falling back to the generic system accent color!
            weighted_h = sum(h * s for h, s, _v in hsvs)
            total_s = sum(s for _h, s, _v in hsvs)
            base_h = (weighted_h / total_s) if total_s > 0.005 else 0.0
            tint_s = min(0.07, avg_sat)
            lums = sorted(v for _h, _s, v in hsvs)
            v0 = min(0.24, max(0.10, lums[0] * 0.72))
            v1 = min(0.56, max(0.32, lums[1] * 0.95 + 0.08))
            v2 = min(0.68, max(0.42, lums[2] * 0.95 + 0.10))
            v3 = min(0.78, max(0.50, lums[3] * 0.95 + 0.10))
            return [
                colorsys.hsv_to_rgb(base_h, tint_s * 0.7, v0),
                colorsys.hsv_to_rgb(base_h, tint_s, v1),
                colorsys.hsv_to_rgb(base_h, tint_s * 0.85, v2),
                colorsys.hsv_to_rgb(base_h, tint_s * 0.65, v3),
            ]

        h0, s0, v0 = hsvs[0]
        h1, s1, v1 = hsvs[1]
        h2, s2, v2 = hsvs[2]
        h3, s3, v3 = hsvs[3]
        if abs(h1 - h2) < 0.04:
            h2 = (h2 + 0.09) % 1.0
        if abs(h3 - h1) < 0.04:
            h3 = (h3 - 0.08) % 1.0
        return [
            colorsys.hsv_to_rgb(h0, s0, v0),
            colorsys.hsv_to_rgb(h1, s1, v1),
            colorsys.hsv_to_rgb(h2, s2, v2),
            colorsys.hsv_to_rgb(h3, s3, v3),
        ]

    acc = get_system_accent_rgb()
    h, s, v = colorsys.rgb_to_hsv(*acc)
    return [
        colorsys.hsv_to_rgb((h - 0.06) % 1.0, min(0.85, s * 0.85), max(0.26, v * 0.60)),
        acc,
        colorsys.hsv_to_rgb((h + 0.10) % 1.0, min(0.92, s * 1.15), max(0.36, v * 0.85)),
        colorsys.hsv_to_rgb((h + 0.20) % 1.0, min(0.85, s * 0.90), max(0.30, v * 0.70)),
    ]


def tune_surface_color(
    rgb: RGB,
    *,
    is_dark: bool,
    sat_mult: float = 1.0,
    val_cap: float = 0.72,
    val_floor: float = 0.28,
) -> RGB:
    """Apply Rondino's unified HSV vibrancy/contrast tuning for Dark & Light GNOME themes."""
    h, s, v = colorsys.rgb_to_hsv(*rgb)
    if is_dark:
        if s >= 0.11:
            s = min(0.94, max(0.46, s * 1.55 * sat_mult))
        v = min(val_cap, max(val_floor, v * 0.82))
    else:
        if s >= 0.11:
            s = min(0.72, max(0.30, s * 1.15 * sat_mult))
        v = min(0.96, max(0.80, 0.84 + v * 0.12))
    return colorsys.hsv_to_rgb(h, s, v)


def rgb_to_u8(rgb: RGB) -> tuple[int, int, int]:
    return (
        max(0, min(255, int(round(rgb[0] * 255)))),
        max(0, min(255, int(round(rgb[1] * 255)))),
        max(0, min(255, int(round(rgb[2] * 255)))),
    )


def contrast_ratio(l1: float, l2: float) -> float:
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def _color_distance(a: RGB, b: RGB) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def get_system_accent_rgb() -> RGB:
    """Read the current GNOME / Libadwaita accent color (must be called on GTK main thread)."""
    try:
        sm = Adw.StyleManager.get_default()
        if hasattr(sm, "get_accent_color_rgba"):
            rgba = sm.get_accent_color_rgba()
            if rgba is not None:
                return (float(rgba.red), float(rgba.green), float(rgba.blue))
        if hasattr(sm, "get_accent_color"):
            ac = sm.get_accent_color()
            if ac is not None and hasattr(ac, "to_rgba"):
                rgba = ac.to_rgba()
                return (float(rgba.red), float(rgba.green), float(rgba.blue))
    except Exception:
        pass
    return _DEFAULT_ACCENT_RGB


def get_system_font_family() -> str:
    """Read the active GNOME UI font family (must be called on GTK main thread)."""
    try:
        settings = Gtk.Settings.get_default()
        if settings is not None:
            font_name = settings.get_property("gtk-font-name")
            if isinstance(font_name, str) and font_name.strip():
                desc = Pango.FontDescription.from_string(font_name)
                family = desc.get_family()
                if family:
                    return family
    except Exception:
        pass
    return "Adwaita Sans"


def build_accent_palette(accent_rgb: RGB) -> list[RGB]:
    """Build a rich 4-color Apple Music gradient palette derived from a base accent color."""
    h, s, v = colorsys.rgb_to_hsv(*accent_rgb)

    # Handle low-saturation accents (e.g., GNOME Slate) gracefully while keeping rich depth
    is_slate = s < 0.22
    if is_slate:
        c0 = colorsys.hsv_to_rgb(h, min(0.32, s + 0.10), max(0.24, v * 0.52))
        c1 = colorsys.hsv_to_rgb(h, min(0.26, s + 0.06), max(0.38, v * 0.78))
        c2 = colorsys.hsv_to_rgb((h + 0.03) % 1.0, min(0.22, s + 0.04), min(0.72, v * 1.05))
        c3 = colorsys.hsv_to_rgb((h + 0.05) % 1.0, max(0.08, s * 0.75), min(0.84, v * 1.20))
        return [c0, c1, c2, c3]

    c0 = colorsys.hsv_to_rgb(
        (h - 0.035) % 1.0,
        min(0.94, max(0.58, s * 1.12)),
        max(0.30, min(0.62, v * 0.62)),
    )
    c1 = colorsys.hsv_to_rgb(
        h,
        min(0.92, max(0.55, s * 1.04)),
        max(0.48, min(0.86, v * 0.94)),
    )
    c2 = colorsys.hsv_to_rgb(
        (h + 0.055) % 1.0,
        min(0.88, max(0.48, s * 0.94)),
        min(0.94, max(0.62, v * 1.10)),
    )
    c3 = colorsys.hsv_to_rgb(
        (h + 0.095) % 1.0,
        min(0.74, max(0.34, s * 0.72)),
        min(0.98, max(0.74, v * 1.22)),
    )
    return [c0, c1, c2, c3]


def _file_mtime_ns(path_str: str) -> int:
    if not path_str:
        return 0
    try:
        return os.stat(path_str).st_mtime_ns
    except OSError:
        return 0


@lru_cache(maxsize=128)
def _extract_palette_cached(keyed_paths: tuple[tuple[str, int], ...]) -> tuple[RGB, ...] | None:
    """Cached immutable dominant palette extractor keyed by (path, mtime_ns)."""
    cover_paths = tuple(p for p, _mt in keyed_paths)
    scored: list[tuple[float, RGB]] = []
    neutral_scored: list[tuple[float, RGB]] = []
    chromatic_weight_total = 0.0
    total_images = 0
    seen_files: set[str] = set()

    for path_str in cover_paths:
        if not path_str or path_str in seen_files:
            continue
        p = Path(path_str)
        if not p.is_file():
            continue
        seen_files.add(path_str)
        try:
            with Image.open(p) as raw:
                img = raw.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR)
                quantized = img.quantize(colors=14, method=Image.Quantize.MEDIANCUT)
                raw_palette = quantized.getpalette() or []
                counts = quantized.getcolors() or []
                total_px = max(1, sum(c for c, _ in counts))
                total_images += 1

                for count, idx in counts:
                    base = idx * 3
                    if base + 2 >= len(raw_palette):
                        continue
                    r = raw_palette[base] / 255.0
                    g = raw_palette[base + 1] / 255.0
                    b = raw_palette[base + 2] / 255.0
                    h, s, v = colorsys.rgb_to_hsv(r, g, b)
                    weight = count / total_px

                    # Collect neutral grayscale / silver / charcoal tones for B&W album covers
                    if 0.05 <= v <= 0.94:
                        neutral_val_score = 1.0 - abs(v - 0.50) * 0.70
                        neutral_scored.append(((weight ** 0.55) * max(0.30, neutral_val_score), (r, g, b)))

                    # Reject pure black, overly dark muddy shades, dead grays, and washed-out whites
                    if v < 0.14 or (v > 0.94 and s < 0.14) or s < 0.14:
                        continue

                    chromatic_weight_total += weight
                    # Favor vivid saturation and mid-bright studio vibrancy
                    sat_score = 0.35 + (s ** 1.35) * 1.8
                    val_score = 1.0 - abs(v - 0.62) * 0.85
                    score = (weight ** 0.55) * sat_score * max(0.25, val_score)
                    scored.append((score, (r, g, b)))
        except Exception as exc:
            logger.debug("Falha ao extrair paleta de %s: %s", p, exc)
            continue

    avg_chromatic_share = chromatic_weight_total / max(1, total_images)
    if not scored or avg_chromatic_share < 0.035:
        # Monochrome / grayscale / B&W cover: extract authentic charcoal-to-silver tones
        if not neutral_scored:
            return None
        neutral_scored.sort(key=lambda item: item[0], reverse=True)
        mono_chosen: list[RGB] = []
        for _sc, rgb in neutral_scored:
            if all(abs(relative_luminance(rgb) - relative_luminance(prev)) >= 0.08 for prev in mono_chosen):
                h, s, v = colorsys.rgb_to_hsv(*rgb)
                mono_chosen.append(colorsys.hsv_to_rgb(h, min(s, 0.07), v))
                if len(mono_chosen) == 4:
                    break
        if not mono_chosen:
            mono_chosen.append(neutral_scored[0][1])
        # Anchor subtle tonal steps around the cover's dominant gray
        h0, s0, v0 = colorsys.rgb_to_hsv(*mono_chosen[0])
        tint_s = min(s0, 0.06)
        fallback_vals = (
            max(0.14, min(0.24, v0 * 0.45)),
            max(0.32, min(0.54, v0 * 0.88 + 0.06)),
            max(0.46, min(0.68, v0 * 1.05 + 0.12)),
            max(0.58, min(0.80, v0 * 1.18 + 0.18)),
        )
        idx_fb = 0
        while len(mono_chosen) < 4:
            mono_chosen.append(colorsys.hsv_to_rgb(h0, tint_s, fallback_vals[idx_fb % 4]))
            idx_fb += 1
        mono_chosen.sort(key=relative_luminance)
        return tuple(mono_chosen[:4])

    scored.sort(key=lambda item: item[0], reverse=True)

    chosen: list[RGB] = []
    for _score, rgb in scored:
        if all(_color_distance(rgb, prev) >= 0.18 for prev in chosen):
            chosen.append(rgb)
            if len(chosen) == 4:
                break

    if not chosen:
        return None

    # Sort palette from deeper anchor to brighter highlight for clean layered composition
    if len(chosen) == 1:
        return tuple(build_accent_palette(chosen[0]))

    while len(chosen) < 4:
        base_rgb = chosen[-1]
        h, s, v = colorsys.rgb_to_hsv(*base_rgb)
        if len(chosen) == 2:
            # Add a deeper anchor shade derived from primary color
            h0, s0, v0 = colorsys.rgb_to_hsv(*chosen[0])
            derived = colorsys.hsv_to_rgb(
                (h0 - 0.04) % 1.0, min(0.95, s0 * 1.1), max(0.22, v0 * 0.58)
            )
        else:
            # Add a luminous highlight derived from secondary color
            derived = colorsys.hsv_to_rgb(
                (h + 0.06) % 1.0, max(0.35, s * 0.82), min(0.95, max(0.68, v * 1.18))
            )
        chosen.append(derived)

    # Order: [deepest anchor, primary mid, vivid accent, luminous highlight]
    chosen.sort(key=relative_luminance)
    return tuple(chosen)


def extract_palette_from_covers(cover_paths: tuple[str, ...]) -> list[RGB] | None:
    """Extract 2..4 vibrant, well-saturated dominant colors from up to 4 track cover images.

    Returns a fresh list (so callers never mutate cached state) and invalidates when
    underlying files change on disk.
    """
    keyed = tuple((p, _file_mtime_ns(p)) for p in cover_paths if p)
    if not keyed:
        return None
    res = _extract_palette_cached(keyed)
    return list(res) if res is not None else None


def resolve_style_id(playlist: Playlist, override_style: str | None = None) -> str:
    """Resolve visual style preset deterministically (with exclusive Southern Cross for Favoritas)."""
    if playlist.is_favorites:
        return "style-crux"
    if override_style in COVER_STYLE_IDS:
        return override_style
    if playlist.cover_id in COVER_STYLE_IDS:
        return playlist.cover_id
    seed = (playlist.playlist_id or playlist.name or "rondino").encode("utf-8")
    idx = hashlib.sha256(seed).digest()[0] % len(COVER_STYLE_IDS)
    return COVER_STYLE_IDS[idx]


def _draw_astronomical_star(
    ctx: cairo.Context,
    x: float,
    y: float,
    glow_r: float,
    core_r: float,
    brightness: float = 1.0,
    with_rays: bool = False,
) -> None:
    """Render a subtle, refined astronomical star with soft radial halo and delicate light core."""
    # Wide atmospheric bloom
    bloom = cairo.RadialGradient(x, y, 0, x, y, glow_r)
    bloom.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.42 * brightness)
    bloom.add_color_stop_rgba(0.28, 1.0, 1.0, 1.0, 0.16 * brightness)
    bloom.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
    ctx.set_source(bloom)
    ctx.arc(x, y, glow_r, 0, math.tau)
    ctx.fill()

    # Whisper-soft diffraction rays only on the brightest stars
    if with_rays:
        ray_len = glow_r * 0.72
        for dx, dy in ((ray_len, 0.0), (0.0, ray_len)):
            lg = cairo.LinearGradient(x - dx, y - dy, x + dx, y + dy)
            lg.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.0)
            lg.add_color_stop_rgba(0.5, 1.0, 1.0, 1.0, 0.32 * brightness)
            lg.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
            ctx.set_source(lg)
            ctx.set_line_width(max(1.0, core_r * 0.45))
            ctx.move_to(x - dx, y - dy)
            ctx.line_to(x + dx, y + dy)
            ctx.stroke()

    # Soft luminous core
    core = cairo.RadialGradient(x, y, 0, x, y, core_r * 1.45)
    core.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.96 * brightness)
    core.add_color_stop_rgba(0.55, 1.0, 1.0, 1.0, 0.78 * brightness)
    core.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
    ctx.set_source(core)
    ctx.arc(x, y, core_r * 1.45, 0, math.tau)
    ctx.fill()


# ------------------------------------------------------------------
# Cairo + PangoCairo Apple Music-style rendering engine
# ------------------------------------------------------------------


def _render_background(
    ctx: cairo.Context,
    size: float,
    palette: list[RGB],
    style_id: str,
) -> None:
    c0, c1, c2, c3 = palette[0], palette[1], palette[2], palette[3]

    if style_id == "style-crux":
        # Exclusive Favoritas art: fluid silky accent gradient + subtle Southern Cross (Cruzeiro do Sul)
        base = cairo.LinearGradient(size * 0.08, size, size * 0.92, 0)
        base.add_color_stop_rgb(0.0, *c0)
        base.add_color_stop_rgb(0.48, *c1)
        base.add_color_stop_rgb(1.0, *c2)
        ctx.set_source(base)
        ctx.rectangle(0, 0, size, size)
        ctx.fill()

        # Fluid diffused mesh blooms (same refined softness as the other editorial presets)
        orbs = [
            (size * 0.78, size * 0.20, size * 0.74, c3, 0.56),
            (size * 0.24, size * 0.16, size * 0.62, c2, 0.36),
            (size * 0.70, size * 0.78, size * 0.68, c1, 0.42),
            (size * 0.12, size * 0.90, size * 0.58, c0, 0.52),
        ]
        for ox, oy, rad, col, alpha in orbs:
            rg = cairo.RadialGradient(ox, oy, 0, ox, oy, rad)
            rg.add_color_stop_rgba(0.0, col[0], col[1], col[2], alpha)
            rg.add_color_stop_rgba(0.55, col[0], col[1], col[2], alpha * 0.32)
            rg.add_color_stop_rgba(1.0, col[0], col[1], col[2], 0.0)
            ctx.set_source(rg)
            ctx.rectangle(0, 0, size, size)
            ctx.fill()

        # Delicate flowing silk nebula ribbon sweeping softly across the sky
        ctx.save()
        nebula = cairo.LinearGradient(0, size * 0.55, size, size * 0.08)
        nebula.add_color_stop_rgba(0.0, c3[0], c3[1], c3[2], 0.0)
        nebula.add_color_stop_rgba(0.45, c3[0], c3[1], c3[2], 0.18)
        nebula.add_color_stop_rgba(0.78, 1.0, 1.0, 1.0, 0.14)
        nebula.add_color_stop_rgba(1.0, c3[0], c3[1], c3[2], 0.0)
        ctx.set_source(nebula)
        ctx.move_to(0, size * 0.62)
        ctx.curve_to(size * 0.30, size * 0.42, size * 0.62, size * 0.36, size, size * 0.14)
        ctx.line_to(size, size * 0.42)
        ctx.curve_to(size * 0.66, size * 0.58, size * 0.34, size * 0.64, 0, size * 0.84)
        ctx.close_path()
        ctx.fill()

        # Subtle Cruzeiro do Sul (Southern Cross) asterism in the upper-right sky
        gacrux = (size * 0.66, size * 0.14)       # γ Crucis (top)
        acrux = (size * 0.58, size * 0.50)        # α Crucis (bottom, brightest)
        mimosa = (size * 0.80, size * 0.30)       # β Crucis (right)
        imai = (size * 0.48, size * 0.27)         # δ Crucis (left)
        intrometida = (size * 0.545, size * 0.365)  # ε Crucis (delicate 5th star)

        # Whisper-thin translucent celestial lines joining the cross
        ctx.set_line_width(max(1.0, size * 0.0024))
        for p1, p2 in ((gacrux, acrux), (imai, mimosa)):
            lg = cairo.LinearGradient(p1[0], p1[1], p2[0], p2[1])
            lg.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.04)
            lg.add_color_stop_rgba(0.5, 1.0, 1.0, 1.0, 0.17)
            lg.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.04)
            ctx.set_source(lg)
            ctx.move_to(*p1)
            ctx.line_to(*p2)
            ctx.stroke()

        # Render the 5 stars with realistic relative magnitudes
        _draw_astronomical_star(ctx, acrux[0], acrux[1], size * 0.095, size * 0.0115, 1.0, with_rays=True)
        _draw_astronomical_star(ctx, mimosa[0], mimosa[1], size * 0.082, size * 0.0100, 0.94, with_rays=True)
        _draw_astronomical_star(ctx, gacrux[0], gacrux[1], size * 0.072, size * 0.0090, 0.88, with_rays=False)
        _draw_astronomical_star(ctx, imai[0], imai[1], size * 0.056, size * 0.0072, 0.78, with_rays=False)
        _draw_astronomical_star(ctx, intrometida[0], intrometida[1], size * 0.040, size * 0.0052, 0.68, with_rays=False)

        # Very faint ambient background starlight dust (barely perceptible depth)
        for dx, dy, dr, da in (
            (0.24, 0.18, 0.0028, 0.34),
            (0.38, 0.12, 0.0022, 0.28),
            (0.86, 0.16, 0.0024, 0.30),
            (0.84, 0.48, 0.0022, 0.26),
            (0.34, 0.42, 0.0020, 0.24),
        ):
            _draw_astronomical_star(ctx, size * dx, size * dy, size * 0.022, size * dr, da, with_rays=False)

        ctx.restore()

    elif style_id == "style-radial":
        # Apple Music mesh-like luminous diffused orbs
        base = cairo.LinearGradient(0, 0, size, size)
        base.add_color_stop_rgb(0.0, *c1)
        base.add_color_stop_rgb(0.55, *c0)
        base.add_color_stop_rgb(1.0, *c1)
        ctx.set_source(base)
        ctx.rectangle(0, 0, size, size)
        ctx.fill()

        orbs = [
            (size * 0.82, size * 0.18, size * 0.68, c3, 0.78),
            (size * 0.16, size * 0.24, size * 0.58, c2, 0.62),
            (size * 0.72, size * 0.84, size * 0.62, c2, 0.52),
            (size * 0.20, size * 0.86, size * 0.52, c0, 0.45),
        ]
        for ox, oy, rad, col, alpha in orbs:
            rg = cairo.RadialGradient(ox, oy, 0, ox, oy, rad)
            rg.add_color_stop_rgba(0.0, col[0], col[1], col[2], alpha)
            rg.add_color_stop_rgba(0.55, col[0], col[1], col[2], alpha * 0.35)
            rg.add_color_stop_rgba(1.0, col[0], col[1], col[2], 0.0)
            ctx.set_source(rg)
            ctx.rectangle(0, 0, size, size)
            ctx.fill()

        # Crisp translucent concentric editorial arcs
        ctx.save()
        for frac, alpha, lw in ((0.30, 0.14, 2.0), (0.46, 0.10, 1.8), (0.64, 0.07, 1.5)):
            ctx.set_source_rgba(1.0, 1.0, 1.0, alpha)
            ctx.set_line_width(lw)
            ctx.arc(size * 0.78, size * 0.22, size * frac, 0, math.tau)
            ctx.stroke()
        ctx.restore()

    elif style_id == "style-prism":
        # Editorial minimalist overlapping translucent geometric planes
        base = cairo.LinearGradient(0, 0, size, size)
        base.add_color_stop_rgb(0.0, *c0)
        base.add_color_stop_rgb(0.5, *c1)
        base.add_color_stop_rgb(1.0, *c2)
        ctx.set_source(base)
        ctx.rectangle(0, 0, size, size)
        ctx.fill()

        # Large diagonal translucent prism pane
        ctx.save()
        grad1 = cairo.LinearGradient(size * 0.2, 0, size, size * 0.8)
        grad1.add_color_stop_rgba(0.0, c3[0], c3[1], c3[2], 0.46)
        grad1.add_color_stop_rgba(1.0, c2[0], c2[1], c2[2], 0.08)
        ctx.set_source(grad1)
        ctx.move_to(size * 0.32, 0)
        ctx.line_to(size, 0)
        ctx.line_to(size, size * 0.74)
        ctx.line_to(size * 0.06, size * 0.48)
        ctx.close_path()
        ctx.fill()

        # Overlapping soft rounded geometric block top-right
        ctx.set_source_rgba(c3[0], c3[1], c3[2], 0.24)
        ctx.arc(size * 0.78, size * 0.26, size * 0.32, 0, math.tau)
        ctx.fill()

        # Subtle dark anchor diagonal plane at lower-right for depth
        ctx.set_source_rgba(c0[0], c0[1], c0[2], 0.34)
        ctx.move_to(size * 0.42, size)
        ctx.line_to(size, size * 0.42)
        ctx.line_to(size, size)
        ctx.close_path()
        ctx.fill()

        # Subtle glass highlight band
        ctx.set_source_rgba(1.0, 1.0, 1.0, 0.12)
        ctx.move_to(0, size * 0.18)
        ctx.line_to(size * 0.62, 0)
        ctx.line_to(size * 0.74, 0)
        ctx.line_to(0, size * 0.30)
        ctx.close_path()
        ctx.fill()
        ctx.restore()

    elif style_id == "style-horizon":
        # Sleek studio multi-stop gradient with organic translucent horizon bands
        base = cairo.LinearGradient(size * 0.15, 0, size * 0.85, size)
        base.add_color_stop_rgb(0.0, *c3)
        base.add_color_stop_rgb(0.36, *c2)
        base.add_color_stop_rgb(0.72, *c1)
        base.add_color_stop_rgb(1.0, *c0)
        ctx.set_source(base)
        ctx.rectangle(0, 0, size, size)
        ctx.fill()

        # Soft upper luminous sheen
        sheen = cairo.RadialGradient(size * 0.5, size * 0.08, 0, size * 0.5, size * 0.08, size * 0.75)
        sheen.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.22)
        sheen.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
        ctx.set_source(sheen)
        ctx.rectangle(0, 0, size, size)
        ctx.fill()

        # Translucent overlapping curved bands
        bands = [
            (0.34, 0.09, c2, 0.34),
            (0.50, 0.08, c1, 0.32),
            (0.66, 0.07, c0, 0.36),
        ]
        for y_frac, amp, col, alpha in bands:
            ctx.set_source_rgba(col[0], col[1], col[2], alpha)
            ctx.move_to(0, size)
            steps = 28
            for s in range(steps + 1):
                t = s / steps
                x = t * size
                y = size * y_frac + math.sin(t * math.pi * 1.5 + y_frac * 5.0) * (size * amp)
                ctx.line_to(x, y)
            ctx.line_to(size, size)
            ctx.close_path()
            ctx.fill()

    else:  # "style-aurora"
        # Diagonal rich gradient + flowing layered translucent organic waves
        base = cairo.LinearGradient(0, 0, size, size)
        base.add_color_stop_rgb(0.0, *c0)
        base.add_color_stop_rgb(0.48, *c1)
        base.add_color_stop_rgb(1.0, *c2)
        ctx.set_source(base)
        ctx.rectangle(0, 0, size, size)
        ctx.fill()

        # Ambient radial glow top-right
        glow = cairo.RadialGradient(
            size * 0.76, size * 0.24, 0, size * 0.76, size * 0.24, size * 0.65
        )
        glow.add_color_stop_rgba(0.0, c3[0], c3[1], c3[2], 0.72)
        glow.add_color_stop_rgba(0.6, c2[0], c2[1], c2[2], 0.25)
        glow.add_color_stop_rgba(1.0, c2[0], c2[1], c2[2], 0.0)
        ctx.set_source(glow)
        ctx.rectangle(0, 0, size, size)
        ctx.fill()

        # Translucent organic silk waves
        wave_specs = [
            (0.30, 0.10, 0.4, c3, 0.28),
            (0.46, 0.11, 1.7, c2, 0.26),
            (0.62, 0.08, 3.0, c0, 0.30),
        ]
        for offset, amp, phase, col, alpha in wave_specs:
            ctx.set_source_rgba(col[0], col[1], col[2], alpha)
            ctx.move_to(0, size)
            steps = 32
            for s in range(steps + 1):
                t = s / steps
                x = t * size
                y = size * offset + math.sin(t * math.tau + phase) * (size * amp)
                ctx.line_to(x, y)
            ctx.line_to(size, size)
            ctx.close_path()
            ctx.fill()


def _sample_region_luminance(
    surface: cairo.ImageSurface,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
) -> float:
    """Compute mean WCAG relative luminance of a Cairo ARGB32 surface region."""
    surface.flush()
    w = surface.get_width()
    h = surface.get_height()
    stride = surface.get_stride()
    buf = surface.get_data()

    x0 = max(0, min(w - 1, x0))
    x1 = max(x0 + 1, min(w, x1))
    y0 = max(0, min(h - 1, y0))
    y1 = max(y0 + 1, min(h, y1))

    lum_sum = 0.0
    count = 0
    step = 6
    for y in range(y0, y1, step):
        row_off = y * stride
        for x in range(x0, x1, step):
            px = row_off + x * 4
            # Cairo ARGB32 on little-endian Linux is BGRA in memory
            b = buf[px] / 255.0
            g = buf[px + 1] / 255.0
            r = buf[px + 2] / 255.0
            lum_sum += relative_luminance((r, g, b))
            count += 1

    return lum_sum / max(1, count)


def _render_cover_surface(
    title: str,
    palette: list[RGB],
    style_id: str,
    font_family: str = "Adwaita Sans",
    size: int = COVER_RENDER_SIZE,
) -> cairo.ImageSurface:
    """Render an Apple Music-style playlist cover onto an in-memory Cairo surface."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    ctx = cairo.Context(surface)

    # 1. Stylized background composition (no icons, even for Favoritas)
    _render_background(ctx, float(size), palette, style_id)

    # 2. Sample text region luminance (lower-left area where the title sits)
    margin = int(round(size * 0.073))  # 44px at 600px -> 512px text column
    bg_lum = _sample_region_luminance(surface, margin, int(size * 0.42), size - margin, size - margin)

    white_cr = contrast_ratio(1.0, bg_lum)
    dark_lum = relative_luminance((0.07, 0.08, 0.11))
    dark_cr = contrast_ratio(bg_lum, dark_lum)

    # Prefer white text (Apple Music signature) unless the background is genuinely light
    use_dark_text = bg_lum > 0.48 and dark_cr > white_cr

    # 3. Subtle contrast vignette over the text zone to guarantee crisp WCAG legibility
    scrim = cairo.LinearGradient(0, size * 0.24, 0, size)
    if use_dark_text:
        scrim_alpha = 0.24 if dark_cr < 5.5 else 0.10
        scrim.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.0)
        scrim.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, scrim_alpha)
        text_rgba = (0.07, 0.08, 0.11, 0.94)
        shadow_rgba = (1.0, 1.0, 1.0, 0.22)
    else:
        scrim_alpha = 0.42 if white_cr < 4.8 else 0.22
        scrim.add_color_stop_rgba(0.0, 0.0, 0.0, 0.0, 0.0)
        scrim.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, scrim_alpha)
        text_rgba = (1.0, 1.0, 1.0, 0.98)
        shadow_rgba = (0.0, 0.0, 0.0, 0.22)

    ctx.set_source(scrim)
    ctx.rectangle(0, size * 0.24, size, size * 0.76)
    ctx.fill()

    # 4. Crisp PangoCairo typography aligned cleanly in the lower-left (max 3 lines).
    # Keeps full large font size until text would overflow 3 lines; only then shrinks
    # progressively so the full title fits within 3 lines (line 1 Bold, lines 2+ Normal).
    display_title = title.strip() or "Playlist"
    total_bytes = len(display_title.encode("utf-8"))
    layout = PangoCairo.create_layout(ctx)
    layout.set_width((size - 2 * margin) * Pango.SCALE)
    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    layout.set_ellipsize(Pango.EllipsizeMode.END)
    layout.set_height(-3)  # Pango negative height = max 3 lines
    layout.set_alignment(Pango.Alignment.LEFT)
    layout.set_spacing(-int(size * 0.010 * Pango.SCALE))

    scale = size / 600.0
    max_pt = COVER_TITLE_FONT_SIZE
    min_pt = COVER_TITLE_MIN_FONT_SIZE

    def _apply_font_and_weights(pt: int) -> None:
        px = max(12, int(round(pt * scale)))
        font_desc = Pango.FontDescription()
        font_desc.set_family(font_family)
        font_desc.set_weight(Pango.Weight.BOLD)
        font_desc.set_absolute_size(px * Pango.SCALE)
        layout.set_font_description(font_desc)

        base_attrs = Pango.AttrList()
        base_attrs.insert(Pango.attr_letter_spacing_new(int(-0.6 * Pango.SCALE)))
        layout.set_attributes(base_attrs)
        layout.set_text(display_title, -1)

        if layout.get_line_count() > 1:
            line0 = layout.get_line_readonly(0)
            if line0 is not None:
                split_byte = line0.start_index + line0.length
                if 0 < split_byte < total_bytes:
                    raw_bytes = display_title.encode("utf-8")
                    part1 = raw_bytes[:split_byte].decode("utf-8", errors="ignore").rstrip()
                    part2 = raw_bytes[split_byte:].decode("utf-8", errors="ignore").lstrip()
                    if part1 and part2:
                        # Lock the exact line break so making line 2+ Normal weight never
                        # pulls words back up onto line 1 (preventing mixed Bold+Normal on 1 line!).
                        broken_text = f"{part1}\n{part2}"
                        split_idx = len(part1.encode("utf-8"))
                        broken_total = len(broken_text.encode("utf-8"))

                        styled_attrs = Pango.AttrList()
                        styled_attrs.insert(Pango.attr_letter_spacing_new(int(-0.6 * Pango.SCALE)))

                        bold_attr = Pango.attr_weight_new(Pango.Weight.BOLD)
                        bold_attr.start_index = 0
                        bold_attr.end_index = split_idx
                        styled_attrs.insert(bold_attr)

                        normal_attr = Pango.attr_weight_new(Pango.Weight.NORMAL)
                        normal_attr.start_index = split_idx
                        normal_attr.end_index = broken_total
                        styled_attrs.insert(normal_attr)

                        layout.set_text(broken_text, -1)
                        layout.set_attributes(styled_attrs)

    chosen_pt = max_pt
    _apply_font_and_weights(chosen_pt)
    while layout.is_ellipsized() and chosen_pt > min_pt:
        chosen_pt = max(min_pt, chosen_pt - 4)
        _apply_font_and_weights(chosen_pt)

    _ink_rect, logical_rect = layout.get_pixel_extents()
    text_h = logical_rect.height
    text_x = float(margin)
    text_y = float(size - margin - text_h)

    # Subtle ambient drop shadow behind text
    ctx.save()
    ctx.move_to(text_x, text_y + max(1.0, size / 300.0))
    ctx.set_source_rgba(*shadow_rgba)
    PangoCairo.show_layout(ctx, layout)
    ctx.restore()

    # Primary title text
    ctx.save()
    ctx.move_to(text_x, text_y)
    ctx.set_source_rgba(*text_rgba)
    PangoCairo.show_layout(ctx, layout)
    ctx.restore()

    # Subtle top sheen border for modern polish
    top_gloss = cairo.LinearGradient(0, 0, 0, size * 0.25)
    top_gloss.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.08)
    top_gloss.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
    ctx.set_source(top_gloss)
    ctx.rectangle(0, 0, size, size * 0.25)
    ctx.fill()

    return surface


def render_playlist_cover_png(
    output_path: Path,
    title: str,
    palette: list[RGB],
    style_id: str,
    font_family: str = "Adwaita Sans",
    size: int = COVER_RENDER_SIZE,
) -> Path:
    """Render a 600x600 Apple Music-style playlist cover PNG and save atomically to disk."""
    surface = _render_cover_surface(
        title=title,
        palette=palette,
        style_id=style_id,
        font_family=font_family,
        size=size,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(f".{output_path.name}.{threading.get_ident()}.tmp.png")
    try:
        surface.write_to_png(str(tmp_path))
    finally:
        surface.finish()
    tmp_path.replace(output_path)
    return output_path


# ------------------------------------------------------------------
# Cache manager & asynchronous GTK integration
# ------------------------------------------------------------------


class PlaylistCoverManager(GObject.Object):
    """Generates, caches, and serves dynamic playlist covers asynchronously.

    Listens to Adw.StyleManager accent color changes and notifies UI widgets so
    'Favoritas' and coverless/empty playlists adapt live to GNOME theme accent changes.
    """

    __gsignals__ = {
        "accent-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self) -> None:
        super().__init__()
        self._cache_dir = Path(GLib.get_user_cache_dir()) / "rondino" / "playlist_covers"
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._genre_cache_dir = Path(GLib.get_user_cache_dir()) / "rondino" / "genre_covers"
        self._genre_cache_dir.mkdir(parents=True, exist_ok=True)
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="rondino-cover")
        self._shutdown = False
        self._gen_lock = threading.Lock()
        self._latest_cache_paths: dict[str, Path] = {}
        self._memory_cache: OrderedDict[tuple[str, int], Gdk.Texture] = OrderedDict()
        self._memory_cache_max = 64
        self._poster_cache: OrderedDict[tuple[str, int], tuple[Gdk.Texture, bool]] = OrderedDict()
        self._poster_cache_max = 32
        self._palette_cache: OrderedDict[tuple[str, int], list[RGB] | None] = OrderedDict()
        self._palette_cache_max = 128
        self._last_accent_hex = _rgb_to_hex(get_system_accent_rgb())

        try:
            sm = Adw.StyleManager.get_default()
            if hasattr(sm, "props") and hasattr(sm.props, "accent_color"):
                sm.connect("notify::accent-color", self._on_style_accent_changed)
            if hasattr(sm, "props") and hasattr(sm.props, "accent_color_rgba"):
                sm.connect("notify::accent-color-rgba", self._on_style_accent_changed)
        except Exception as exc:
            logger.debug("Não foi possível observar cor de destaque do sistema: %s", exc)

    def shutdown(self) -> None:
        """Stop background cover generation cleanly on application exit."""
        self._shutdown = True
        self._executor.shutdown(wait=False, cancel_futures=True)

    @property
    def cache_dir(self) -> Path:
        return self._cache_dir

    def _on_style_accent_changed(self, *_args: object) -> None:
        new_hex = _rgb_to_hex(get_system_accent_rgb())
        if new_hex != self._last_accent_hex:
            self._last_accent_hex = new_hex
            self.emit("accent-changed")

    def build_spec(
        self,
        playlist: Playlist,
        override_title: str | None = None,
        override_style: str | None = None,
        override_cover_path: str | None = None,
    ) -> CoverSpec:
        """Capture an immutable CoverSpec on the GTK main thread."""
        title = (override_title if override_title is not None else playlist.name).strip() or "Playlist"
        style_id = resolve_style_id(playlist, override_style=override_style)
        custom_path = (
            override_cover_path if override_cover_path is not None else playlist.cover_path
        )
        accent_rgb = get_system_accent_rgb()
        accent_hex = _rgb_to_hex(accent_rgb)
        font_family = get_system_font_family()

        cover_paths: list[str] = []
        fp_parts: list[str] = []
        if not playlist.is_favorites:
            for trk in playlist.tracks[:4]:
                cp = trk.cover_path or ""
                if cp and Path(cp).is_file():
                    cover_paths.append(cp)
                    try:
                        mtime = int(Path(cp).stat().st_mtime)
                    except OSError:
                        mtime = 0
                    fp_parts.append(f"{trk.track_id}:{cp}:{mtime}")
                else:
                    fp_parts.append(f"{trk.track_id}:")

        uses_accent = playlist.is_favorites or (len(cover_paths) == 0)

        return CoverSpec(
            playlist_id=playlist.playlist_id,
            title=title,
            style_id=style_id,
            is_favorites=playlist.is_favorites,
            custom_cover_path=custom_path,
            track_cover_paths=tuple(cover_paths),
            track_fingerprint="|".join(fp_parts),
            accent_rgb=accent_rgb,
            accent_hex=accent_hex,
            font_family=font_family,
            uses_accent=uses_accent,
        )

    def get_cache_path(self, spec: CoverSpec) -> Path:
        """Compute deterministic cache file path for `spec`."""
        safe_id = _SAFE_ID_RE.sub("-", spec.playlist_id or "preview").strip("-") or "playlist"
        key_parts = [
            _RENDER_VERSION,
            spec.title,
            spec.style_id,
            "fav" if spec.is_favorites else "pl",
            spec.font_family,
            spec.accent_hex if spec.uses_accent else "track-palette",
            spec.track_fingerprint,
        ]
        digest = hashlib.sha256("||".join(key_parts).encode("utf-8")).hexdigest()[:14]
        return self._cache_dir / f"{safe_id}_{digest}.png"

    def _cleanup_stale_files(self, playlist_id: str, keep_path: Path) -> None:
        if not playlist_id or playlist_id == "preview":
            return
        safe_id = _SAFE_ID_RE.sub("-", playlist_id).strip("-")
        if not safe_id:
            return
        prefix = f"{safe_id}_"
        try:
            for entry in self._cache_dir.iterdir():
                if (
                    entry.is_file()
                    and entry.name.startswith(prefix)
                    and entry.suffix == ".png"
                    and entry != keep_path
                ):
                    entry.unlink(missing_ok=True)
        except OSError:
            pass

    def _mem_cache_get(self, key: tuple[str, int]) -> Gdk.Texture | None:
        tex = self._memory_cache.get(key)
        if tex is not None:
            self._memory_cache.move_to_end(key)
        return tex

    def _mem_cache_put(self, key: tuple[str, int], tex: Gdk.Texture) -> None:
        self._memory_cache[key] = tex
        self._memory_cache.move_to_end(key)
        while len(self._memory_cache) > self._memory_cache_max:
            self._memory_cache.popitem(last=False)

    def ensure_generated_png(self, spec: CoverSpec, cleanup: bool = True) -> Path:
        """Ensure the 600x600 PNG exists on disk (race-free across concurrent workers)."""
        cache_path = self.get_cache_path(spec)
        with self._gen_lock:
            if not cache_path.is_file():
                palette: list[RGB] | None = None
                if not spec.is_favorites and spec.track_cover_paths:
                    palette = extract_palette_from_covers(spec.track_cover_paths)
                if palette is None:
                    palette = build_accent_palette(spec.accent_rgb)

                render_playlist_cover_png(
                    output_path=cache_path,
                    title=spec.title,
                    palette=palette,
                    style_id=spec.style_id,
                    font_family=spec.font_family,
                    size=COVER_RENDER_SIZE,
                )
            if cleanup:
                latest = self._latest_cache_paths.get(spec.playlist_id)
                if latest is None or latest == cache_path:
                    self._cleanup_stale_files(spec.playlist_id, cache_path)
            return cache_path

    def get_texture_sync(
        self,
        playlist: Playlist,
        size: int = 256,
        override_title: str | None = None,
        override_style: str | None = None,
        override_cover_path: str | None = None,
        cleanup: bool = True,
    ) -> Gdk.Texture:
        """Synchronously resolve a playlist cover texture (respects custom cover_path first)."""
        spec = self.build_spec(
            playlist,
            override_title=override_title,
            override_style=override_style,
            override_cover_path=override_cover_path,
        )
        if spec.custom_cover_path and not spec.is_favorites:
            custom = load_square_image_texture(spec.custom_cover_path, size=size)
            if custom is not None:
                return custom

        png_path = self.ensure_generated_png(spec, cleanup=cleanup)
        key = (str(png_path), size)
        cached = self._mem_cache_get(key)
        if cached is not None:
            return cached

        tex = load_square_image_texture(str(png_path), size=size)
        if tex is None:
            tex = Gdk.Texture.new_from_filename(str(png_path))
        self._mem_cache_put(key, tex)
        return tex

    def load_texture_async(
        self,
        playlist: Playlist,
        size: int,
        on_ready: Callable[[Gdk.Texture], None],
        override_title: str | None = None,
        override_style: str | None = None,
        override_cover_path: str | None = None,
    ) -> None:
        """Load or generate a playlist cover off the UI thread and deliver via GLib.idle_add."""
        spec = self.build_spec(
            playlist,
            override_title=override_title,
            override_style=override_style,
            override_cover_path=override_cover_path,
        )

        # Custom user-chosen image always takes top priority (loaded asynchronously)
        if spec.custom_cover_path and not spec.is_favorites:
            def _on_custom_ready(tex: Gdk.Texture | None) -> None:
                if self._shutdown:
                    return
                if tex is not None:
                    on_ready(tex)
                else:
                    # Fall back to generated dynamic cover if custom image is missing/corrupt
                    self.load_texture_async(
                        playlist,
                        size=size,
                        on_ready=on_ready,
                        override_title=override_title,
                        override_style=override_style,
                        override_cover_path="",
                    )

            hit = load_square_image_async(
                spec.custom_cover_path,
                size=size,
                on_ready=_on_custom_ready,
            )
            if hit is not None:
                on_ready(hit)
            return

        if self._shutdown:
            return

        cache_path = self.get_cache_path(spec)
        if spec.playlist_id and spec.playlist_id != "preview":
            with self._gen_lock:
                self._latest_cache_paths[spec.playlist_id] = cache_path

        mem_key = (str(cache_path), size)
        mem_cached = self._mem_cache_get(mem_key)
        if mem_cached is not None:
            on_ready(mem_cached)
            return

        def _worker() -> None:
            if self._shutdown:
                return
            try:
                png_path = self.ensure_generated_png(spec, cleanup=True)
                decoded = decode_square_rgb_bytes(str(png_path), size)
            except Exception as exc:
                logger.debug("Falha ao gerar capa da playlist %s: %s", spec.title, exc)
                return

            def _deliver() -> bool:
                if self._shutdown:
                    return False
                try:
                    if decoded is not None:
                        tex = rgb_bytes_to_texture(decoded[0], decoded[1])
                    else:
                        tex = Gdk.Texture.new_from_filename(str(png_path))
                except Exception as exc:
                    logger.debug("Falha ao carregar textura da playlist %s: %s", spec.title, exc)
                    return False
                self._mem_cache_put((str(png_path), size), tex)
                on_ready(tex)
                return False

            GLib.idle_add(_deliver, priority=GLib.PRIORITY_LOW)

        try:
            self._executor.submit(_worker)
        except RuntimeError:
            return

    def render_style_preview_sync(
        self,
        title: str,
        style_id: str,
        tracks: list,
        is_favorites: bool = False,
        size: int = 120,
    ) -> Gdk.Texture:
        """Render an in-memory preview swatch for PlaylistEditorDialog without touching disk cache."""
        cover_paths = tuple(
            t.cover_path for t in tracks[:4] if getattr(t, "cover_path", "") and Path(t.cover_path).is_file()
        )
        palette: list[RGB] | None = None
        if not is_favorites and cover_paths:
            palette = extract_palette_from_covers(cover_paths)
        if palette is None:
            palette = build_accent_palette(get_system_accent_rgb())

        font_family = get_system_font_family()
        with self._gen_lock:
            surface = _render_cover_surface(
                title=title.strip() or "Nova Playlist",
                palette=palette,
                style_id=style_id if style_id in COVER_STYLE_IDS else COVER_STYLE_IDS[0],
                font_family=font_family,
                size=max(96, size),
            )
            buf = io.BytesIO()
            try:
                surface.write_to_png(buf)
            finally:
                surface.finish()
        return Gdk.Texture.new_from_bytes(GLib.Bytes.new(buf.getvalue()))

    # ------------------------------------------------------------------
    # Dynamic Apple Music-style Genre Covers
    # ------------------------------------------------------------------

    def _genre_cache_path(
        self, genre_name: str, style_id: str, color_hex: str, font_family: str
    ) -> Path:
        safe = _SAFE_ID_RE.sub("-", genre_name.casefold()).strip("-") or "genre"
        key = "||".join([_RENDER_VERSION, "genre", genre_name, style_id, color_hex, font_family])
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
        return self._genre_cache_dir / f"{safe}_{digest}.png"

    def load_genre_texture_async(
        self,
        genre_name: str,
        size: int,
        on_ready: Callable[[Gdk.Texture], None],
    ) -> None:
        """Load or generate a styled cover for a music genre off the UI thread."""
        title = genre_name.strip() or "Sem Gênero"
        accent_rgb = get_system_accent_rgb()
        font_family = get_system_font_family()
        base_rgb, style_id, _uses_accent = _genre_color_and_style(title, accent_rgb)
        color_hex = _rgb_to_hex(base_rgb)
        cache_path = self._genre_cache_path(title, style_id, color_hex, font_family)

        mem_key = (str(cache_path), size)
        cached = self._mem_cache_get(mem_key)
        if cached is not None:
            on_ready(cached)
            return

        if self._shutdown:
            return

        def _worker() -> None:
            if self._shutdown:
                return
            try:
                with self._gen_lock:
                    if not cache_path.is_file():
                        palette = build_accent_palette(base_rgb)
                        render_playlist_cover_png(
                            output_path=cache_path,
                            title=title,
                            palette=palette,
                            style_id=style_id,
                            font_family=font_family,
                            size=COVER_RENDER_SIZE,
                        )
                decoded = decode_square_rgb_bytes(str(cache_path), size)
            except Exception as exc:
                logger.debug("Falha ao gerar capa do gênero %s: %s", title, exc)
                return

            def _deliver() -> bool:
                if self._shutdown:
                    return False
                try:
                    if decoded is not None:
                        tex = rgb_bytes_to_texture(decoded[0], decoded[1])
                    else:
                        tex = Gdk.Texture.new_from_filename(str(cache_path))
                except Exception as exc:
                    logger.debug("Falha ao carregar textura do gênero %s: %s", title, exc)
                    return False
                self._mem_cache_put(mem_key, tex)
                on_ready(tex)
                return False

            GLib.idle_add(_deliver, priority=GLib.PRIORITY_LOW)

        try:
            self._executor.submit(_worker)
        except RuntimeError:
            return

    # ------------------------------------------------------------------
    # Apple Music–style tall rectangular Featured Poster cards (Top Picks)
    # ------------------------------------------------------------------

    @staticmethod
    def _sample_footer_rgb(
        sq_img: Image.Image, fallback_rgb: RGB = _DEFAULT_ACCENT_RGB
    ) -> tuple[int, int, int]:
        """Extract a rich, velvety ambient footer color from the cover's lower band."""
        w, h = sq_img.size
        strip = sq_img.crop((0, int(h * 0.72), w, h)).resize((48, 24), Image.Resampling.BILINEAR)
        q_strip = strip.quantize(colors=6, method=Image.Quantize.MEDIANCUT)
        pal = q_strip.getpalette() or []
        counts = q_strip.getcolors() or []

        best_rgb: RGB | None = None
        best_score = -1.0
        total = max(1, sum(c for c, _ in counts))
        for cnt, idx in counts:
            base = idx * 3
            if base + 2 >= len(pal):
                continue
            r, g, b = pal[base] / 255.0, pal[base + 1] / 255.0, pal[base + 2] / 255.0
            _h, s, v = colorsys.rgb_to_hsv(r, g, b)
            score = (cnt / total) ** 0.6 * (0.45 + s * 1.15) * (0.4 + min(v, 0.85))
            if score > best_score:
                best_score = score
                best_rgb = (r, g, b)

        if best_rgb is None:
            best_rgb = fallback_rgb

        # Enrich & gently deepen the footer hue so white text pops cleanly like Apple Music cards
        hue, sat, val = colorsys.rgb_to_hsv(*best_rgb)
        if sat > 0.12:
            sat = min(0.88, sat * 1.08)
        if val > 0.56:
            val = 0.34 + (val - 0.56) * 0.30
        elif val < 0.14:
            val = 0.16
        r, g, b = colorsys.hsv_to_rgb(hue, sat, val)
        return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))

    @classmethod
    def _build_poster_rgb_bytes(
        cls,
        image_path: str,
        width: int,
        height: int,
        fallback_rgb: RGB,
    ) -> tuple[bytes, bool]:
        """Compose a tall Apple Music–style poster (artwork + seamless blurred ambient footer)."""
        sq_img: Image.Image | None = None
        if image_path and Path(image_path).is_file():
            try:
                with Image.open(image_path) as raw:
                    rgb = raw.convert("RGB")
                    sq_img = ImageOps.fit(
                        rgb,
                        (width, width),
                        method=Image.Resampling.LANCZOS,
                        centering=(0.5, 0.5),
                    )
            except Exception as exc:
                logger.debug("Falha ao abrir imagem do poster %s: %s", image_path, exc)
                sq_img = None

        if sq_img is None:
            # Clean fallback gradient artwork derived from system accent
            palette = build_accent_palette(fallback_rgb)
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, width)
            try:
                ctx = cairo.Context(surface)
                _render_background(ctx, float(width), palette, "style-horizon")
                buf = io.BytesIO()
                surface.write_to_png(buf)
            finally:
                surface.finish()
            buf.seek(0)
            with Image.open(buf) as gen:
                sq_img = gen.convert("RGB")

        footer_rgb = cls._sample_footer_rgb(sq_img, fallback_rgb=fallback_rgb)
        footer_norm: RGB = (footer_rgb[0] / 255.0, footer_rgb[1] / 255.0, footer_rgb[2] / 255.0)
        is_dark_footer = relative_luminance(footer_norm) < 0.42

        canvas = Image.new("RGB", (width, height), footer_rgb)
        canvas.paste(sq_img, (0, 0))

        # Mirror & heavily blur the lower portion of the artwork downward so colors bleed naturally
        footer_h = max(1, height - width)
        bleed_src_h = min(width, max(64, int(width * 0.34)))
        lower_strip = sq_img.crop((0, width - bleed_src_h, width, width))
        mirrored = ImageOps.flip(lower_strip).resize((width, footer_h), Image.Resampling.BILINEAR)
        canvas.paste(mirrored, (0, width))

        # Blur the transition & footer zone seamlessly
        blur_start = max(0, int(width * 0.74))
        blur_region = canvas.crop((0, blur_start, width, height)).filter(
            ImageFilter.GaussianBlur(radius=24)
        )

        # Build vertical alpha mask for silky color-bleed transition (zero hard seam!)
        mask_img = Image.new("L", (1, height - blur_start), 0)
        mask_px = mask_img.load()
        span = max(1, height - blur_start)
        seam_y = width - blur_start
        for y in range(span):
            if y < seam_y:
                t = y / max(1, seam_y)
                a = int(round((t * t) * 235))
            else:
                a = 255
            mask_px[0, y] = max(0, min(255, a))
        blur_mask = mask_img.resize((width, span), Image.Resampling.NEAREST)
        canvas.paste(blur_region, (0, blur_start), blur_mask)

        # Smooth ambient footer scrim tinted with extracted dominant color
        tint_layer = Image.new("RGB", (width, span), footer_rgb)
        tint_mask_1d = Image.new("L", (1, span), 0)
        tpx = tint_mask_1d.load()
        for y in range(span):
            if y < seam_y:
                t = y / max(1, seam_y)
                a = int(round((t ** 1.8) * 192))
            else:
                t2 = (y - seam_y) / max(1, span - seam_y)
                a = int(round(192 + t2 * 48))
            tpx[0, y] = max(0, min(255, a))
        tint_mask = tint_mask_1d.resize((width, span), Image.Resampling.NEAREST)
        canvas.paste(tint_layer, (0, blur_start), tint_mask)

        return canvas.tobytes(), is_dark_footer

    def load_featured_poster_async(
        self,
        *,
        playlist: Playlist | None = None,
        image_path: str = "",
        width: int = 448,
        height: int = 584,
        on_ready: Callable[[Gdk.Texture, bool], None],
    ) -> None:
        """Render & cache a tall Apple Music–style poster card off the main thread.

        Delivers ``(texture, is_dark_footer)`` via ``GLib.idle_add``.
        """
        if self._shutdown:
            return
        accent_rgb = get_system_accent_rgb()
        spec = self.build_spec(playlist) if playlist is not None else None
        if spec is not None:
            custom_mtime = _file_mtime_ns(spec.custom_cover_path) if spec.custom_cover_path else 0
            cache_key_id = f"poster-pl:{self.get_cache_path(spec).name}:{custom_mtime}"
        else:
            img_mtime = _file_mtime_ns(image_path)
            cache_key_id = f"poster-img:{image_path or _rgb_to_hex(accent_rgb)}:{img_mtime}"
        poster_key = (cache_key_id, width * 10000 + height)
        cached = self._poster_cache.get(poster_key)
        if cached is not None:
            self._poster_cache.move_to_end(poster_key)
            on_ready(cached[0], cached[1])
            return

        def _worker() -> None:
            if self._shutdown:
                return
            try:
                resolved_path = image_path
                if spec is not None:
                    if spec.custom_cover_path and not spec.is_favorites and Path(spec.custom_cover_path).is_file():
                        resolved_path = spec.custom_cover_path
                    else:
                        resolved_path = str(self.ensure_generated_png(spec, cleanup=True))
                raw_rgb, is_dark = self._build_poster_rgb_bytes(
                    resolved_path, width, height, accent_rgb
                )
            except Exception as exc:
                logger.debug("Falha ao renderizar poster %s: %s", cache_key_id, exc)
                return

            def _deliver() -> bool:
                if self._shutdown:
                    return False
                try:
                    gbytes = GLib.Bytes.new(raw_rgb)
                    tex = Gdk.MemoryTexture.new(
                        width,
                        height,
                        Gdk.MemoryFormat.R8G8B8,
                        gbytes,
                        width * 3,
                    )
                except Exception as exc:
                    logger.debug("Falha ao criar textura do poster: %s", exc)
                    return False
                self._poster_cache[poster_key] = (tex, is_dark)
                self._poster_cache.move_to_end(poster_key)
                while len(self._poster_cache) > self._poster_cache_max:
                    self._poster_cache.popitem(last=False)
                on_ready(tex, is_dark)
                return False

            GLib.idle_add(_deliver, priority=GLib.PRIORITY_LOW)

        try:
            self._executor.submit(_worker)
        except RuntimeError:
            return

    @classmethod
    def _sample_right_edge_rgb(cls, sq_img: Image.Image, fallback_rgb: RGB) -> tuple[int, int, int]:
        """Extract a rich ambient editorial color from the cover's right-hand band."""
        w, h = sq_img.size
        strip = sq_img.crop((int(w * 0.68), 0, w, h)).resize((24, 48), Image.Resampling.BILINEAR)
        q_strip = strip.quantize(colors=6, method=Image.Quantize.MEDIANCUT)
        pal = q_strip.getpalette() or []
        counts = q_strip.getcolors() or []

        best_rgb: RGB | None = None
        best_score = -1.0
        total = max(1, sum(c for c, _ in counts))
        for cnt, idx in counts:
            base = idx * 3
            if base + 2 >= len(pal):
                continue
            r, g, b = pal[base] / 255.0, pal[base + 1] / 255.0, pal[base + 2] / 255.0
            _h, s, v = colorsys.rgb_to_hsv(r, g, b)
            score = (cnt / total) ** 0.6 * (0.45 + s * 1.25) * (0.35 + min(v, 0.85))
            if score > best_score:
                best_score = score
                best_rgb = (r, g, b)

        if best_rgb is None:
            best_rgb = fallback_rgb

        hue, sat, val = colorsys.rgb_to_hsv(*best_rgb)
        if sat > 0.10:
            sat = min(0.90, sat * 1.12)
        if val > 0.54:
            val = 0.30 + (val - 0.54) * 0.28
        elif val < 0.14:
            val = 0.16
        r, g, b = colorsys.hsv_to_rgb(hue, sat, val)
        return (int(round(r * 255)), int(round(g * 255)), int(round(b * 255)))

    @classmethod
    def _build_hero_backdrop_rgb_bytes(
        cls,
        image_path: str,
        width: int,
        height: int,
        fallback_rgb: RGB,
    ) -> tuple[bytes, bool]:
        """Compose a wide full-bleed Apple Music split editorial card.

        Left `height x height`: razor-sharp edge-to-edge album/playlist artwork (zero cropping).
        Right `width - height`: seamless horizontal color-bleed melting out of the artwork's
        right edge into a rich tinted editorial typography surface.
        """
        sq_img: Image.Image | None = None
        if image_path and Path(image_path).is_file():
            try:
                with Image.open(image_path) as raw:
                    sq_img = ImageOps.fit(
                        raw.convert("RGB"),
                        (height, height),
                        method=Image.Resampling.LANCZOS,
                        centering=(0.5, 0.5),
                    )
            except Exception as exc:
                logger.debug("Falha ao abrir imagem do hero %s: %s", image_path, exc)
                sq_img = None

        if sq_img is None:
            palette = build_accent_palette(fallback_rgb)
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, height, height)
            try:
                ctx = cairo.Context(surface)
                _render_background(ctx, float(height), palette, "style-aurora")
                buf = io.BytesIO()
                surface.write_to_png(buf)
            finally:
                surface.finish()
            buf.seek(0)
            with Image.open(buf) as gen:
                sq_img = gen.convert("RGB")

        panel_rgb = cls._sample_right_edge_rgb(sq_img, fallback_rgb=fallback_rgb)
        panel_norm: RGB = (panel_rgb[0] / 255.0, panel_rgb[1] / 255.0, panel_rgb[2] / 255.0)
        is_dark_panel = relative_luminance(panel_norm) < 0.42

        canvas = Image.new("RGB", (width, height), panel_rgb)
        canvas.paste(sq_img, (0, 0))

        # Mirror & heavily blur the right band of the cover horizontally so it melts into the panel
        right_w = max(1, width - height)
        bleed_src_w = min(height, max(64, int(height * 0.36)))
        right_strip = sq_img.crop((height - bleed_src_w, 0, height, height))
        mirrored = ImageOps.mirror(right_strip).resize((right_w, height), Image.Resampling.BILINEAR)
        canvas.paste(mirrored, (height, 0))

        blur_start = max(0, int(height * 0.72))
        span = max(1, width - blur_start)
        seam_x = height - blur_start

        blur_region = canvas.crop((blur_start, 0, width, height)).filter(
            ImageFilter.GaussianBlur(radius=28)
        )

        # Horizontal alpha feather mask (0% at blur_start -> smooth melt across seam -> 100% on right)
        mask_1d = Image.new("L", (span, 1), 0)
        mpx = mask_1d.load()
        for x in range(span):
            if x < seam_x:
                t = x / max(1, seam_x)
                a = int(round((t * t) * 238))
            else:
                a = 255
            mpx[x, 0] = max(0, min(255, a))
        blur_mask = mask_1d.resize((span, height), Image.Resampling.NEAREST)
        canvas.paste(blur_region, (blur_start, 0), blur_mask)

        # Smooth dominant-color tint wash over the right panel for guaranteed crisp typography
        tint_layer = Image.new("RGB", (span, height), panel_rgb)
        tint_1d = Image.new("L", (span, 1), 0)
        tpx = tint_1d.load()
        for x in range(span):
            if x < seam_x:
                t = x / max(1, seam_x)
                a = int(round((t ** 1.7) * 195))
            else:
                t2 = (x - seam_x) / max(1, span - seam_x)
                a = int(round(195 + t2 * 45))
            tpx[x, 0] = max(0, min(255, a))
        tint_mask = tint_1d.resize((span, height), Image.Resampling.NEAREST)
        canvas.paste(tint_layer, (blur_start, 0), tint_mask)

        return canvas.tobytes(), is_dark_panel

    def load_editorial_hero_async(
        self,
        *,
        playlist: Playlist | None = None,
        image_path: str = "",
        width: int = 752,
        height: int = 376,
        on_ready: Callable[[Gdk.Texture, bool], None],
    ) -> None:
        """Render & cache a wide full-bleed split editorial hero card off the main thread."""
        if self._shutdown:
            return
        accent_rgb = get_system_accent_rgb()
        spec = self.build_spec(playlist) if playlist is not None else None
        if spec is not None:
            custom_mtime = _file_mtime_ns(spec.custom_cover_path) if spec.custom_cover_path else 0
            cache_key_id = f"hero2-pl:{self.get_cache_path(spec).name}:{custom_mtime}"
        else:
            img_mtime = _file_mtime_ns(image_path)
            cache_key_id = f"hero2-img:{image_path or _rgb_to_hex(accent_rgb)}:{img_mtime}"
        hero_key = (cache_key_id, width * 10000 + height)
        cached = self._poster_cache.get(hero_key)
        if cached is not None:
            self._poster_cache.move_to_end(hero_key)
            on_ready(cached[0], cached[1])
            return

        def _worker() -> None:
            if self._shutdown:
                return
            try:
                resolved_path = image_path
                if spec is not None:
                    if spec.custom_cover_path and not spec.is_favorites and Path(spec.custom_cover_path).is_file():
                        resolved_path = spec.custom_cover_path
                    else:
                        resolved_path = str(self.ensure_generated_png(spec, cleanup=True))
                raw_rgb, is_dark = self._build_hero_backdrop_rgb_bytes(
                    resolved_path, width, height, accent_rgb
                )
            except Exception as exc:
                logger.debug("Falha ao renderizar hero %s: %s", cache_key_id, exc)
                return

            def _deliver() -> bool:
                if self._shutdown:
                    return False
                try:
                    gbytes = GLib.Bytes.new(raw_rgb)
                    tex = Gdk.MemoryTexture.new(
                        width,
                        height,
                        Gdk.MemoryFormat.R8G8B8,
                        gbytes,
                        width * 3,
                    )
                except Exception as exc:
                    logger.debug("Falha ao criar textura do hero: %s", exc)
                    return False
                self._poster_cache[hero_key] = (tex, is_dark)
                self._poster_cache.move_to_end(hero_key)
                while len(self._poster_cache) > self._poster_cache_max:
                    self._poster_cache.popitem(last=False)
                on_ready(tex, is_dark)
                return False

            GLib.idle_add(_deliver, priority=GLib.PRIORITY_LOW)

        try:
            self._executor.submit(_worker)
        except RuntimeError:
            return

    def load_track_palette_async(
        self,
        cover_path: str,
        on_ready: Callable[[list[RGB] | None], None],
    ) -> None:
        """Extract and cache a 4-color dominant palette from a track's cover image off-thread."""
        if not cover_path or self._shutdown:
            on_ready(None)
            return

        pal_key = (cover_path, _file_mtime_ns(cover_path))
        if pal_key in self._palette_cache:
            self._palette_cache.move_to_end(pal_key)
            cached = self._palette_cache[pal_key]
            on_ready(list(cached) if cached is not None else None)
            return

        def _worker() -> None:
            if self._shutdown:
                return
            palette: list[RGB] | None = None
            try:
                palette = extract_palette_from_covers((cover_path,))
            except Exception as exc:
                logger.debug("Falha ao extrair paleta da faixa %s: %s", cover_path, exc)
                palette = None

            def _deliver() -> bool:
                if self._shutdown:
                    return False
                self._palette_cache[pal_key] = list(palette) if palette is not None else None
                self._palette_cache.move_to_end(pal_key)
                while len(self._palette_cache) > self._palette_cache_max:
                    self._palette_cache.popitem(last=False)
                on_ready(list(palette) if palette is not None else None)
                return False

            GLib.idle_add(_deliver, priority=GLib.PRIORITY_LOW)

        try:
            self._executor.submit(_worker)
        except RuntimeError:
            return


_COVER_MANAGER: PlaylistCoverManager | None = None


def get_playlist_cover_manager() -> PlaylistCoverManager:
    """Return the process-wide PlaylistCoverManager singleton."""
    global _COVER_MANAGER
    if _COVER_MANAGER is None:
        _COVER_MANAGER = PlaylistCoverManager()
    return _COVER_MANAGER
