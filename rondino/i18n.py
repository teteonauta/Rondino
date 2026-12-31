"""Lightweight system-locale internationalization (English default, Portuguese for pt*).

Language selection order (standard POSIX / GNOME precedence):
1. RONDINO_LANG environment variable (optional override: 'en' or 'pt')
2. LANGUAGE (first non-empty colon-separated entry)
3. LC_ALL
4. LC_MESSAGES
5. LANG
6. locale.getlocale()

Any Portuguese locale (pt, pt_BR, pt_PT, ...) selects Portuguese; English and all
other locales default to English.
"""

from __future__ import annotations

import locale
import os

from rondino.i18n_pt import TRANSLATIONS as _PT_TRANSLATIONS


def _parse_lang_code(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    # Strip encoding (.UTF-8) and modifier (@euro)
    base = cleaned.split(".", 1)[0].split("@", 1)[0].replace("-", "_").lower()
    if base in ("c", "posix"):
        return "en"
    return base


def detect_system_language(env: dict[str, str] | None = None) -> str:
    """Return 'pt' when the active system locale is Portuguese (pt/pt_BR/pt_PT), else 'en'."""
    src = env if env is not None else os.environ

    explicit = _parse_lang_code(src.get("RONDINO_LANG"))
    if explicit:
        return "pt" if explicit == "pt" or explicit.startswith("pt_") else "en"

    language_list = src.get("LANGUAGE", "")
    if language_list:
        for entry in language_list.split(":"):
            code = _parse_lang_code(entry)
            if code:
                return "pt" if code == "pt" or code.startswith("pt_") else "en"

    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        code = _parse_lang_code(src.get(var))
        if code:
            return "pt" if code == "pt" or code.startswith("pt_") else "en"

    if env is None:
        try:
            loc = locale.getlocale()[0]
        except Exception:
            loc = None
        code = _parse_lang_code(loc)
        if code:
            return "pt" if code == "pt" or code.startswith("pt_") else "en"

    return "en"


_ACTIVE_LANG: str = detect_system_language()


def get_language() -> str:
    """Return the active UI language code ('en' or 'pt')."""
    return _ACTIVE_LANG


def is_portuguese() -> bool:
    """Return True when Portuguese is active."""
    return _ACTIVE_LANG == "pt"


def set_language(lang: str) -> None:
    """Switch active UI language ('en' or 'pt'); primarily used in tests."""
    global _ACTIVE_LANG
    code = _parse_lang_code(lang)
    _ACTIVE_LANG = "pt" if (code == "pt" or code.startswith("pt_")) else "en"


def _(text: str) -> str:
    """Translate an English source string to the active language."""
    if _ACTIVE_LANG == "pt":
        return _PT_TRANSLATIONS.get(text, text)
    return text


def n_(singular: str, plural: str, count: int) -> str:
    """Translate a singular/plural English string pair according to `count`."""
    return _(singular) if count == 1 else _(plural)
