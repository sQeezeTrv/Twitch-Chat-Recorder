"""Theme presets, validation and contrast helpers.

Theme dictionaries use the same token names as gui.theme.THEMES so they can
be passed directly to the existing QSS and QPalette builders.
"""
from __future__ import annotations

import re

from .theme import THEMES

COLOR_KEYS = tuple(THEMES["dark"].keys())
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def validate_theme(value: dict) -> dict:
    """Return a clean theme dictionary or raise ValueError for invalid input."""
    if not isinstance(value, dict):
        raise ValueError("Тема должна быть JSON-объектом.")
    missing = [key for key in COLOR_KEYS if key not in value]
    if missing:
        raise ValueError("В теме отсутствуют цвета: " + ", ".join(missing))
    result = {}
    for key in COLOR_KEYS:
        color = value[key]
        if not isinstance(color, str) or not _HEX_COLOR.fullmatch(color):
            raise ValueError(f"Некорректный цвет {key}: ожидается формат #RRGGBB.")
        result[key] = color.lower()
    return result


def _with(base: dict, **changes) -> dict:
    result = dict(base)
    result.update(changes)
    return result


BUILTIN_PRESETS = {
    "Midnight Purple": dict(THEMES["dark"]),
    "Deep Ocean": _with(
        THEMES["dark"], bg="#0b1420", surface="#101f30", surface_alt="#172b40",
        border="#294158", border_strong="#3a607c", accent="#38bdf8",
        accent_hover="#7dd3fc", accent_text="#07131d", accent_soft="#12364a",
        link="#7dd3fc", selection="#24516a", log_bg="#0d1927",
    ),
    "Clean Light": dict(THEMES["light"]),
    "Emerald": _with(
        THEMES["dark"], bg="#0d1512", surface="#14201a", surface_alt="#1b2b23",
        border="#2d4538", border_strong="#42644f", accent="#34d399",
        accent_hover="#6ee7b7", accent_text="#082016", accent_soft="#173b2d",
        link="#6ee7b7", selection="#24563f", log_bg="#101a15",
    ),
    "Red": _with(THEMES["dark"], accent="#fb7185", accent_hover="#fda4af", accent_text="#26070e",
                 accent_soft="#451b27", link="#fda4af", selection="#713246"),
    "Orange": _with(THEMES["dark"], accent="#fb923c", accent_hover="#fdba74", accent_text="#281204",
                    accent_soft="#482a16", link="#fdba74", selection="#70421f"),
    "Yellow": _with(THEMES["dark"], accent="#facc15", accent_hover="#fde047", accent_text="#241c02",
                    accent_soft="#40350e", link="#fde047", selection="#67551b"),
    "Green": _with(THEMES["dark"], accent="#4ade80", accent_hover="#86efac", accent_text="#06200f",
                   accent_soft="#153b25", link="#86efac", selection="#245b38"),
    "Blue": _with(THEMES["dark"], accent="#38bdf8", accent_hover="#7dd3fc", accent_text="#061b28",
                  accent_soft="#12364a", link="#7dd3fc", selection="#24516a"),
    "Indigo": _with(THEMES["dark"], accent="#818cf8", accent_hover="#a5b4fc", accent_text="#10102b",
                    accent_soft="#27284f", link="#a5b4fc", selection="#41447c"),
    "Violet": _with(THEMES["dark"], accent="#c084fc", accent_hover="#d8b4fe", accent_text="#210b32",
                    accent_soft="#3a2050", link="#d8b4fe", selection="#644080"),
}


def contrast_ratio(first: str, second: str) -> float:
    """WCAG contrast ratio between two #RRGGBB colors."""
    def luminance(color: str) -> float:
        channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    a, b = sorted((luminance(first), luminance(second)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def theme_contrast_report(theme: dict) -> dict:
    clean = validate_theme(theme)
    return {
        "text": contrast_ratio(clean["text"], clean["bg"]),
        "muted": contrast_ratio(clean["muted"], clean["bg"]),
        "accent": contrast_ratio(clean["accent_text"], clean["accent"]),
    }
