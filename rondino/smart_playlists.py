"""Smart Playlists (iTunes-style): serializable rule models and reactive evaluator."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
import random
import time
import unicodedata
from typing import Any

from rondino.i18n import _, n_
from rondino.models import Track, natural_sort_key

# ------------------------------------------------------------------
# Field, Operator, and Sort Registries (shared by evaluator & UI)
# ------------------------------------------------------------------

# (field_id, label, field_type)  where field_type in {"text", "number", "duration", "date", "bool", "quality"}
SMART_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("artist", _("Artist"), "text"),
    ("title", _("Title"), "text"),
    ("album", _("Album"), "text"),
    ("genre", _("Genre"), "text"),
    ("composer", _("Composer"), "text"),
    ("audio_quality", _("Audio Quality"), "quality"),
    ("audio_codec", _("Format / Codec"), "text"),
    ("bit_depth", _("Bit Depth"), "number"),
    ("sample_rate", _("Sample Rate (Hz)"), "number"),
    ("year", _("Year"), "number"),
    ("rating", _("Rating (0–5 stars)"), "number"),
    ("play_count", _("Plays"), "number"),
    ("skip_count", _("Skips"), "number"),
    ("duration", _("Duration (seconds)"), "duration"),
    ("added_order", _("Date Added"), "date"),
    ("is_favorite", _("Favorite"), "bool"),
)

AUDIO_QUALITY_CHOICES: tuple[tuple[str, str], ...] = (
    ("any_lossless", _("Lossless (all)")),
    ("hi-res", _("Hi-Res Lossless")),
    ("lossless_standard", _("Standard Lossless (CD)")),
    ("lossy", _("Compressed (MP3 / AAC / Ogg)")),
)
VALID_AUDIO_QUALITY_IDS: frozenset[str] = frozenset(qid for qid, _lbl in AUDIO_QUALITY_CHOICES)

SMART_FIELD_TYPES: dict[str, str] = {fid: ftype for fid, _lbl, ftype in SMART_FIELDS}
SMART_FIELD_LABELS: dict[str, str] = {fid: lbl for fid, lbl, _ftype in SMART_FIELDS}

OPERATORS_BY_TYPE: dict[str, tuple[tuple[str, str], ...]] = {
    "text": (
        ("contains", _("contains")),
        ("not_contains", _("does not contain")),
        ("equals", _("equals")),
        ("not_equals", _("does not equal")),
        ("starts_with", _("starts with")),
        ("ends_with", _("ends with")),
    ),
    "number": (
        ("equals", _("equals")),
        ("not_equals", _("does not equal")),
        ("greater_than", _("greater than")),
        ("less_than", _("less than")),
        ("at_least", _("at least")),
        ("at_most", _("at most")),
        ("between", _("is between")),
    ),
    "duration": (
        ("greater_than", _("greater than")),
        ("less_than", _("less than")),
        ("at_least", _("at least")),
        ("at_most", _("at most")),
        ("between", _("is between")),
    ),
    "date": (
        ("in_last_days", _("in the last (days)")),
        ("not_in_last_days", _("older than (days)")),
        ("after_date", _("after")),
        ("before_date", _("before")),
    ),
    "bool": (
        ("is_true", _("is true")),
        ("is_false", _("is false")),
    ),
    "quality": (
        ("is", _("is")),
        ("is_not", _("is not")),
    ),
}

SMART_SORT_MODES: tuple[tuple[str, str], ...] = (
    ("recent", _("Recently Added")),
    ("highest-rated", _("Highest Rated")),
    ("quality-desc", _("Audio Quality (Highest)")),
    ("most-played", _("Most Played")),
    ("least-played", _("Least Played")),
    ("most-skipped", _("Most Skipped")),
    ("title-asc", _("Title (A–Z)")),
    ("title-desc", _("Title (Z–A)")),
    ("artist", _("Artist")),
    ("album", _("Album")),
    ("year-desc", _("Year (Newest)")),
    ("year-asc", _("Year (Oldest)")),
    ("duration-desc", _("Duration (Longest)")),
    ("duration-asc", _("Duration (Shortest)")),
    ("random", _("Random")),
)

VALID_MATCH_MODES: frozenset[str] = frozenset({"all", "any"})
VALID_SMART_SORT_IDS: frozenset[str] = frozenset(sid for sid, _lbl in SMART_SORT_MODES)


@lru_cache(maxsize=16384)
def _normalize_text(text: str) -> str:
    """Fold case and strip combining accents for forgiving Portuguese/international matching."""
    folded = text.strip().casefold()
    if not folded:
        return ""
    return "".join(
        ch for ch in unicodedata.normalize("NFD", folded) if not unicodedata.combining(ch)
    )


def parse_duration_value(raw: Any) -> int | None:
    """Parse duration expressed as integer seconds or 'M:SS' / 'H:MM:SS'."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return max(0, int(round(raw)))
    s = str(raw or "").strip()
    if not s:
        return None
    if ":" in s:
        parts = s.split(":")
        try:
            nums = [int(p.strip()) for p in parts]
        except ValueError:
            return None
        if len(nums) == 2:
            return max(0, nums[0] * 60 + nums[1])
        if len(nums) == 3:
            return max(0, nums[0] * 3600 + nums[1] * 60 + nums[2])
        return None
    try:
        return max(0, int(round(float(s.replace(",", ".")))))
    except ValueError:
        return None


def parse_int_value(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return int(raw)
    if isinstance(raw, (int, float)):
        return int(round(raw))
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        return int(round(float(s.replace(",", "."))))
    except ValueError:
        return None


def parse_date_timestamp(raw: Any) -> int | None:
    """Parse 'YYYY-MM-DD', 'DD/MM/YYYY', or unix timestamp into epoch seconds."""
    if isinstance(raw, (int, float)):
        return int(raw)
    s = str(raw or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return int(datetime.strptime(s, fmt).timestamp())
        except ValueError:
            continue
    return None


def default_operator_for_field(field_name: str) -> str:
    ftype = SMART_FIELD_TYPES.get(field_name, "text")
    ops = OPERATORS_BY_TYPE.get(ftype, OPERATORS_BY_TYPE["text"])
    return ops[0][0]


# ------------------------------------------------------------------
# Serializable Models
# ------------------------------------------------------------------


@dataclass
class SmartRule:
    """Single filter predicate evaluated against a Track."""

    field: str = "artist"
    operator: str = "contains"
    value: Any = ""
    value_end: Any = ""  # used only for 'between'

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "field": self.field,
            "operator": self.operator,
            "value": self.value,
        }
        if self.operator == "between" and self.value_end != "":
            data["value_end"] = self.value_end
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> SmartRule | None:
        if not isinstance(raw, dict):
            return None
        fname = str(raw.get("field") or "").strip()
        if fname not in SMART_FIELD_TYPES:
            return None
        ftype = SMART_FIELD_TYPES[fname]
        valid_ops = {op for op, _lbl in OPERATORS_BY_TYPE[ftype]}
        op = str(raw.get("operator") or "").strip()
        if op not in valid_ops:
            op = default_operator_for_field(fname)
        return cls(
            field=fname,
            operator=op,
            value=raw.get("value", ""),
            value_end=raw.get("value_end", ""),
        )


@dataclass
class SmartPlaylistSpec:
    """Serializable definition of a Smart Playlist's rules, sorting, and track limit."""

    match_mode: str = "all"  # "all" (AND) or "any" (OR)
    rules: list[SmartRule] = field(default_factory=list)
    sort_by: str = "recent"
    limit: int | None = None

    def to_dict(self) -> dict[str, Any]:
        valid_limit = (
            isinstance(self.limit, int)
            and not isinstance(self.limit, bool)
            and self.limit > 0
        )
        return {
            "match_mode": self.match_mode if self.match_mode in VALID_MATCH_MODES else "all",
            "rules": [r.to_dict() for r in self.rules],
            "sort_by": self.sort_by if self.sort_by in VALID_SMART_SORT_IDS else "recent",
            "limit": int(self.limit) if valid_limit else None,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> SmartPlaylistSpec:
        if not isinstance(raw, dict):
            return cls()
        match_mode = str(raw.get("match_mode") or "all").strip().lower()
        if match_mode not in VALID_MATCH_MODES:
            match_mode = "all"

        rules: list[SmartRule] = []
        raw_rules = raw.get("rules")
        if isinstance(raw_rules, list):
            for entry in raw_rules:
                parsed = SmartRule.from_dict(entry)
                if parsed is not None:
                    rules.append(parsed)

        sort_by = str(raw.get("sort_by") or "recent").strip()
        if sort_by not in VALID_SMART_SORT_IDS:
            sort_by = "recent"

        raw_limit = raw.get("limit")
        limit = (
            int(raw_limit)
            if isinstance(raw_limit, int) and not isinstance(raw_limit, bool) and raw_limit > 0
            else None
        )
        return cls(match_mode=match_mode, rules=rules, sort_by=sort_by, limit=limit)

    def clone(self) -> SmartPlaylistSpec:
        return SmartPlaylistSpec.from_dict(self.to_dict())


# ------------------------------------------------------------------
# Rule Evaluator & Sorter
# ------------------------------------------------------------------


def _eval_text_rule(track_val: str, operator: str, target_val: Any) -> bool:
    hay = _normalize_text(track_val)
    needle = _normalize_text(str(target_val or ""))
    if operator == "contains":
        return needle in hay
    if operator == "not_contains":
        return needle not in hay
    if operator == "equals":
        return hay == needle
    if operator == "not_equals":
        return hay != needle
    if operator == "starts_with":
        return hay.startswith(needle)
    if operator == "ends_with":
        return hay.endswith(needle)
    return False


def _eval_numeric_rule(track_num: int, operator: str, val: int | None, val_end: int | None) -> bool:
    if val is None:
        return False
    if operator == "equals":
        return track_num == val
    if operator == "not_equals":
        return track_num != val
    if operator == "greater_than":
        return track_num > val
    if operator == "less_than":
        return track_num < val
    if operator == "at_least":
        return track_num >= val
    if operator == "at_most":
        return track_num <= val
    if operator == "between":
        if val_end is None:
            return track_num >= val
        lo, hi = (val, val_end) if val <= val_end else (val_end, val)
        return lo <= track_num <= hi
    return False


def _eval_date_rule(added_ts: int, operator: str, target_val: Any, now_ts: float) -> bool:
    if added_ts <= 0:
        return False
    if operator in ("in_last_days", "not_in_last_days"):
        days = parse_int_value(target_val)
        if days is None or days < 0:
            return False
        cutoff = now_ts - (days * 86400.0)
        return (added_ts >= cutoff) if operator == "in_last_days" else (added_ts < cutoff)

    ts = parse_date_timestamp(target_val)
    if ts is None:
        return False
    if operator == "after_date":
        return added_ts >= ts
    if operator == "before_date":
        return added_ts < ts
    return False


def evaluate_rule(track: Track, rule: SmartRule, now_ts: float | None = None) -> bool:
    """Evaluate a single SmartRule against `track`."""
    ftype = SMART_FIELD_TYPES.get(rule.field)
    if ftype is None:
        return False

    if ftype == "text":
        return _eval_text_rule(str(getattr(track, rule.field, "") or ""), rule.operator, rule.value)

    if ftype == "number":
        track_num = int(getattr(track, rule.field, 0) or 0)
        v1 = parse_int_value(rule.value)
        v2 = parse_int_value(rule.value_end) if rule.operator == "between" else None
        return _eval_numeric_rule(track_num, rule.operator, v1, v2)

    if ftype == "duration":
        track_dur = int(getattr(track, "duration", 0) or 0)
        v1 = parse_duration_value(rule.value)
        v2 = parse_duration_value(rule.value_end) if rule.operator == "between" else None
        return _eval_numeric_rule(track_dur, rule.operator, v1, v2)

    if ftype == "date":
        now = now_ts if now_ts is not None else time.time()
        return _eval_date_rule(int(track.added_order or 0), rule.operator, rule.value, now)

    if ftype == "bool":
        flag = bool(getattr(track, rule.field, False))
        return flag if rule.operator == "is_true" else (not flag)

    if ftype == "quality":
        target = str(rule.value or "any_lossless").strip().lower()
        tier = track.quality_tier
        if target == "hi-res":
            matched = tier == "hi-res"
        elif target == "lossless_standard":
            matched = tier == "lossless"
        elif target == "lossy":
            matched = not bool(track.is_lossless)
        else:
            # "any_lossless" (includes both CD Lossless and Hi-Res Lossless)
            matched = bool(track.is_lossless)
        return matched if rule.operator == "is" else (not matched)

    return False


def _sort_tracks(tracks: list[Track], sort_by: str, seed_key: str = "") -> list[Track]:
    if sort_by == "random":
        rng = random.Random(seed_key) if seed_key else random.Random()
        out = list(tracks)
        rng.shuffle(out)
        return out
    if sort_by == "recent":
        return sorted(tracks, key=lambda t: (-t.added_order, natural_sort_key(t.title)))
    if sort_by == "highest-rated":
        return sorted(tracks, key=lambda t: (-t.rating, -t.play_count, natural_sort_key(t.title)))
    if sort_by == "quality-desc":
        tier_rank = {"hi-res": 2, "lossless": 1}
        return sorted(
            tracks,
            key=lambda t: (
                -tier_rank.get(t.quality_tier, 0),
                -t.bit_depth,
                -t.sample_rate,
                -t.bitrate,
                natural_sort_key(t.title),
            ),
        )
    if sort_by == "most-played":
        return sorted(tracks, key=lambda t: (-t.play_count, natural_sort_key(t.title)))
    if sort_by == "least-played":
        return sorted(tracks, key=lambda t: (t.play_count, natural_sort_key(t.title)))
    if sort_by == "most-skipped":
        return sorted(tracks, key=lambda t: (-t.skip_count, natural_sort_key(t.title)))
    if sort_by == "title-desc":
        return sorted(tracks, key=lambda t: natural_sort_key(t.title), reverse=True)
    if sort_by == "artist":
        return sorted(
            tracks,
            key=lambda t: (
                natural_sort_key(t.artist),
                natural_sort_key(t.album),
                t.track_number,
                natural_sort_key(t.title),
            ),
        )
    if sort_by == "album":
        return sorted(
            tracks,
            key=lambda t: (
                natural_sort_key(t.album),
                max(1, t.disc_number),
                t.track_number,
                natural_sort_key(t.title),
            ),
        )
    if sort_by == "year-desc":
        return sorted(tracks, key=lambda t: (-t.year, natural_sort_key(t.title)))
    if sort_by == "year-asc":
        return sorted(tracks, key=lambda t: (t.year if t.year > 0 else 999999, natural_sort_key(t.title)))
    if sort_by == "duration-desc":
        return sorted(tracks, key=lambda t: (-t.duration, natural_sort_key(t.title)))
    if sort_by == "duration-asc":
        return sorted(tracks, key=lambda t: (t.duration, natural_sort_key(t.title)))
    # Default: title-asc
    return sorted(tracks, key=lambda t: (natural_sort_key(t.title), natural_sort_key(t.artist)))


def evaluate_smart_playlist(
    spec: SmartPlaylistSpec,
    tracks: list[Track],
    now_ts: float | None = None,
    seed_key: str = "",
) -> list[Track]:
    """Filter, sort, and optionally cap `tracks` according to `spec`."""
    now = now_ts if now_ts is not None else time.time()
    rules = spec.rules

    if not rules:
        matched = list(tracks)
    elif spec.match_mode == "any":
        matched = [t for t in tracks if any(evaluate_rule(t, r, now) for r in rules)]
    else:
        matched = [t for t in tracks if all(evaluate_rule(t, r, now) for r in rules)]

    ordered = _sort_tracks(matched, spec.sort_by, seed_key=seed_key)
    if spec.limit is not None and spec.limit > 0:
        return ordered[: spec.limit]
    return ordered


def summarize_smart_spec(spec: SmartPlaylistSpec) -> str:
    """Short human-readable summary of a Smart Playlist's rules for subtitle fallback."""
    n = len(spec.rules)
    if n == 0:
        base = _("All library songs")
    else:
        mode = _("all") if spec.match_mode == "all" else _("any")
        base = n_(
            "Smart Playlist • {count} rule ({mode})",
            "Smart Playlist • {count} rules ({mode})",
            n,
        ).format(count=n, mode=mode)
    if spec.limit is not None and spec.limit > 0:
        limit_str = _("max {limit}").format(limit=spec.limit)
        base = f"{base} • {limit_str}"
    return base
