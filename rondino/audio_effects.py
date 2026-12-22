"""Audio effects constants, 10-band equalizer presets, ReplayGain modes, and Sleep Timer options."""

from __future__ import annotations

# Standard GStreamer `equalizer-10bands` center frequencies
EQ_BAND_FREQUENCIES: tuple[str, ...] = (
    "29 Hz",
    "59 Hz",
    "119 Hz",
    "237 Hz",
    "474 Hz",
    "947 Hz",
    "1.9 kHz",
    "3.8 kHz",
    "7.5 kHz",
    "15 kHz",
)

EQ_BAND_SHORT_LABELS: tuple[str, ...] = (
    "29",
    "59",
    "119",
    "237",
    "474",
    "947",
    "1.9k",
    "3.8k",
    "7.5k",
    "15k",
)

EQ_MIN_DB: float = -12.0
EQ_MAX_DB: float = 12.0

# Musical 10-band presets (dB values for band0..band9)
EQ_PRESETS: tuple[tuple[str, str, tuple[float, ...]], ...] = (
    ("flat", "Plano (Flat)", (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)),
    ("rock", "Rock", (4.5, 3.5, 2.0, 0.5, -1.0, -0.5, 1.5, 3.0, 4.0, 4.5)),
    ("pop", "Pop", (-1.0, 1.5, 3.0, 3.5, 2.0, 0.0, -1.0, -1.0, 1.5, 2.5)),
    ("electronic", "Eletrônica", (5.0, 4.0, 1.5, 0.0, -1.5, 1.0, 2.0, 3.0, 4.0, 4.5)),
    ("acoustic", "Acústico", (3.0, 2.5, 1.5, 0.5, 1.5, 2.0, 2.5, 3.0, 2.5, 1.5)),
    ("jazz", "Jazz", (2.5, 2.0, 1.0, 1.5, -1.0, -1.0, 0.5, 1.5, 2.5, 3.0)),
    ("classical", "Clássica", (3.0, 2.5, 1.5, 0.5, -0.5, -0.5, 0.0, 1.5, 2.5, 3.5)),
    ("bass-boost", "Grave Intenso", (6.5, 5.5, 4.0, 2.0, 0.5, 0.0, 0.0, 0.0, 0.5, 0.5)),
    ("vocal", "Voz", (-2.0, -1.5, 0.0, 2.0, 4.0, 4.5, 3.5, 2.0, 0.5, -1.0)),
    ("custom", "Personalizado", (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)),
)

EQ_PRESET_IDS: tuple[str, ...] = tuple(pid for pid, _lbl, _vals in EQ_PRESETS)
EQ_PRESET_LABELS: dict[str, str] = {pid: lbl for pid, lbl, _vals in EQ_PRESETS}
EQ_PRESET_BANDS: dict[str, tuple[float, ...]] = {
    pid: vals for pid, _lbl, vals in EQ_PRESETS if pid != "custom"
}

CROSSFADE_MIN_SECONDS: int = 1
CROSSFADE_MAX_SECONDS: int = 12

REPLAYGAIN_MODES: tuple[tuple[str, str], ...] = (
    ("track", "Por faixa"),
    ("album", "Por álbum"),
)
REPLAYGAIN_MODE_IDS: tuple[str, ...] = tuple(mid for mid, _lbl in REPLAYGAIN_MODES)

SLEEP_TIMER_OPTIONS: tuple[tuple[str, str, int], ...] = (
    ("off", "Desativado", 0),
    ("15", "15 minutos", 15),
    ("30", "30 minutos", 30),
    ("45", "45 minutos", 45),
    ("60", "1 hora", 60),
    ("end-of-track", "Ao fim da faixa atual", -1),
)


def clamp_eq_gain(value: object) -> float:
    """Clamp a single EQ band gain value to [EQ_MIN_DB, EQ_MAX_DB]."""
    if isinstance(value, bool):
        return 0.0
    try:
        num = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    if num != num:  # NaN guard
        return 0.0
    return round(max(EQ_MIN_DB, min(EQ_MAX_DB, num)), 1)


def normalize_eq_bands(raw: object) -> list[float]:
    """Ensure a 10-element list of clamped float dB gains."""
    out = [0.0] * 10
    if isinstance(raw, (list, tuple)):
        for i in range(min(10, len(raw))):
            out[i] = clamp_eq_gain(raw[i])
    return out


def get_preset_bands(preset_id: str) -> list[float]:
    """Return a mutable 10-band gain list for a named preset."""
    vals = EQ_PRESET_BANDS.get(preset_id)
    if vals is None:
        return [0.0] * 10
    return list(vals)


def detect_matching_preset(bands: list[float] | tuple[float, ...]) -> str:
    """Return the preset ID matching `bands`, or 'custom' if modified."""
    norm = normalize_eq_bands(bands)
    for pid, vals in EQ_PRESET_BANDS.items():
        if all(abs(norm[i] - vals[i]) < 0.05 for i in range(10)):
            return pid
    return "custom"
