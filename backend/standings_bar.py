"""
FILE GUIDE — authored standings bar
====================================
What this file does:
    Validates the per-team standings bar (ordered stripes, background, text)
    stored on Team. Empty means the logo filename palette still paints the row.

Who calls it:
    Team PATCH in updates.py, and team_payload when sending the bar to the UI.
"""

from __future__ import annotations

import json
import re

from fastapi import HTTPException

_HEX = re.compile(r"^#?[0-9A-Fa-f]{6}$")


def _hex(value: object) -> str:
    if not isinstance(value, str) or not _HEX.match(value.strip()):
        raise HTTPException(status_code=400, detail="Standings bar colors must be #RRGGBB hex values.")
    digits = value.strip()
    if digits.startswith("#"):
        digits = digits[1:]
    return f"#{digits.upper()}"


def normalize_standings_bar(value: object) -> dict | None:
    """Return a stored bar, or None to clear. Rejects a bad shape."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="standings_bar must be an object or null.") from exc
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="standings_bar must be an object or null.")
    bars_raw = value.get("bars")
    if not isinstance(bars_raw, list) or not 1 <= len(bars_raw) <= 4:
        raise HTTPException(status_code=400, detail="Standings bar needs 1 to 4 colors.")
    return {
        "bars": [_hex(item) for item in bars_raw],
        "background": _hex(value.get("background")),
        "text": _hex(value.get("text")),
    }


def coerce_standings_bar(value: object) -> dict | None:
    """Read a stored bar. Invalid or empty values fall back to the logo palette."""
    if value is None or value == "":
        return None
    try:
        return normalize_standings_bar(value)
    except HTTPException:
        return None
