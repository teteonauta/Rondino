"""Color science, WCAG contrast helpers, and dominant/monochrome palette extraction."""

from __future__ import annotations

import colorsys
from functools import lru_cache
import logging
import math
import os
from pathlib import Path

import gi
from PIL import Image

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gtk, Pango

logger = logging.getLogger(__name__)

RGB = tuple[float, float, float]  # normalized 0.0..1.0

_DEFAULT_ACCENT_RGB: RGB = (0.2078, 0.5176, 0.8941)  # Adwaita Blue (#3584e4)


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


def build_accent_palette(accent_rgb: RGB) -> list[RGB]:
    """Build a rich 4-color gradient palette derived from a base accent color."""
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
                    sat_score = 0.35 + (s ** 1.35) * 1.8
                    val_score = 1.0 - abs(v - 0.62) * 0.85
                    score = (weight ** 0.55) * sat_score * max(0.25, val_score)
                    scored.append((score, (r, g, b)))
        except Exception as exc:
            logger.debug("Falha ao extrair paleta de %s: %s", p, exc)
            continue

    avg_chromatic_share = chromatic_weight_total / max(1, total_images)
    if not scored or avg_chromatic_share < 0.035:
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

    if len(chosen) == 1:
        return tuple(build_accent_palette(chosen[0]))

    while len(chosen) < 4:
        base_rgb = chosen[-1]
        h, s, v = colorsys.rgb_to_hsv(*base_rgb)
        if len(chosen) == 2:
            h0, s0, v0 = colorsys.rgb_to_hsv(*chosen[0])
            derived = colorsys.hsv_to_rgb(
                (h0 - 0.04) % 1.0, min(0.95, s0 * 1.1), max(0.22, v0 * 0.58)
            )
        else:
            derived = colorsys.hsv_to_rgb(
                (h + 0.06) % 1.0, max(0.35, s * 0.82), min(0.95, max(0.68, v * 1.18))
            )
        chosen.append(derived)

    chosen.sort(key=relative_luminance)
    return tuple(chosen)


def extract_palette_from_covers(cover_paths: tuple[str, ...]) -> list[RGB] | None:
    """Extract 2..4 vibrant or monochrome dominant colors from up to 4 cover images."""
    keyed = tuple((p, _file_mtime_ns(p)) for p in cover_paths if p)
    if not keyed:
        return None
    res = _extract_palette_cached(keyed)
    return list(res) if res is not None else None
