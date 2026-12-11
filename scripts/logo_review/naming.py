"""
================================================================================
FILE GUIDE — logo_review/naming.py (rename suggestions and colour picking)
================================================================================

What this file does:
    Two jobs, both feeding the rename box in the review UI:

    1. Suggest a spec-compliant filename. Takes a messy stem like
       "Toledo Mud Hens_logo.svg (2) - Copy" and proposes
       "toledo_mud_hens" following the rules in docs/logos.md.

    2. Read the two dominant colours out of the artwork so the suggestion can
       end "..._hex1_hex2". This is aimed squarely at the audit's biggest
       finding: 17,476 files are named correctly but carry no colours, so the
       game falls back to SHA1-derived colours instead of real brand colours.

    Suggestions are never applied automatically. They only prefill the box.
================================================================================
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from PIL import Image

from . import config

# Applied in order. Each strips one class of noise catalogued in the audit.
_CLEANERS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\.svg$", re.IGNORECASE), ""),                    # Toledo_logo.svg.png
    (re.compile(r"\s*-\s*Copy(\s*\(\d+\))?$", re.IGNORECASE), ""),  # ..._ - Copy
    (re.compile(r"^Copy\s+of\s+", re.IGNORECASE), ""),              # Copy of ...
    (re.compile(r"\s*\(\d+\)$"), ""),                               # ... (2)
    (re.compile(r"[\u2018\u2019\u201c\u201d]"), ""),                # smart quotes
    (re.compile(r"[&]"), "and"),
    (re.compile(r"[^\w\s\-^]", re.UNICODE), ""),                    # punctuation
    (re.compile(r"[\s\-]+"), "_"),                                  # spaces/dashes -> _
    (re.compile(r"_{2,}"), "_"),
)

# Stripped only from the end, and only when they are clearly not part of a name.
_ERA_TAIL = re.compile(r"_(19|20)\d{2}(_(19|20)\d{2}|_pres)?$", re.IGNORECASE)
_SPORTSLOGOS_TAIL = re.compile(r"[\^_\-](a|w|s|aa)$", re.IGNORECASE)

_VARIANTS = (
    "small",
    "insig",
    "wordmark",
    "wm",
    "alt",
    "secondary",
    "throwback",
    "tb",
    "home",
    "away",
)


def split_variant(stem: str) -> tuple[str, str | None]:
    """Separate a trailing variant suffix from the rest of the name."""
    match = config.VARIANT_SUFFIX.search(stem)
    if not match:
        return stem, None
    return stem[: match.start()], match.group(0).lstrip("_")


def trailing_hexes(stem: str) -> list[str]:
    """The run of 6-digit hex groups at the end of a name, in order."""
    tokens = stem.split("_")
    found: list[str] = []
    for token in reversed(tokens):
        if config.HEX_TOKEN.match(token):
            found.append(token)
        else:
            break
    return list(reversed(found))


def clean_stem(stem: str) -> str:
    """Strip copy markers, punctuation, eras and source-site suffixes."""
    working = stem
    for pattern, replacement in _CLEANERS:
        working = pattern.sub(replacement, working)
    working = working.strip("_ ")

    # Era and _a/_w suffixes sit outside any variant/hex tail, so peel those
    # off first, clean, then put them back.
    base, variant = split_variant(working)
    hexes = trailing_hexes(base)
    if hexes:
        base = "_".join(base.split("_")[: -len(hexes)])

    previous = None
    while previous != base:
        previous = base
        base = _ERA_TAIL.sub("", base)
        base = _SPORTSLOGOS_TAIL.sub("", base)
    base = base.strip("_")

    parts = [part for part in (base, *hexes) if part]
    if variant:
        parts.append(variant)
    return "_".join(parts)


def analyse(stem: str) -> dict:
    """Describe how a filename measures up to the spec in docs/logos.md."""
    hexes = trailing_hexes(stem)
    base, variant = split_variant(stem)
    name_tokens = [token for token in base.split("_") if token and not config.HEX_TOKEN.match(token)]

    issues: list[str] = []
    if " " in stem:
        issues.append("spaces")
    if config.SVG_IN_STEM.search(stem):
        issues.append("svg in stem")
    if config.COPY_MARKER.search(stem):
        issues.append("copy marker")
    if config.ERA_MARKER.search(stem):
        issues.append("era")
    if config.SPORTSLOGOS_SUFFIX.search(stem):
        issues.append("source suffix")
    if len(hexes) == 1:
        issues.append("one hex group")
    if len(hexes) > 2:
        issues.append(f"{len(hexes)} hex groups")
    if len(name_tokens) < 2 and not variant:
        issues.append("needs city and nickname")

    if not issues and len(hexes) >= 2:
        category = "main"
    elif not issues and variant:
        category = "variant"
    elif not issues and not hexes:
        category = "missing colors"
    else:
        category = "improper"

    return {
        "category": category,
        "issues": issues,
        "hexes": hexes,
        "variant": variant,
        "name_tokens": name_tokens,
    }


def _sample_pixels(path: Path, max_side: int = 160) -> list[tuple[int, int, int]]:
    with Image.open(path) as img:
        img.load()
        rgba = img.convert("RGBA")
        if max(rgba.size) > max_side:
            rgba.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        reader = getattr(rgba, "get_flattened_data", None) or rgba.getdata
        return [(r, g, b) for r, g, b, a in reader() if a >= 128]


def extract_colors(path: Path, count: int = 2) -> list[str]:
    """Return the artwork's dominant colours as 6-digit hex, most common first.

    Colours are bucketed before counting so anti-aliased edges do not each
    register as a separate shade, and picks are spaced apart so you get a
    primary and a genuinely different secondary rather than two near-identical
    blues.
    """
    try:
        pixels = _sample_pixels(path)
    except Exception:  # noqa: BLE001 - unreadable art must not break the UI
        return []
    if not pixels:
        return []

    buckets = Counter((r // 16, g // 16, b // 16) for r, g, b in pixels)

    # Average the real pixels in each bucket so the result is a colour that
    # actually appears in the logo, not the bucket's midpoint.
    sums: dict[tuple[int, int, int], list[int]] = {}
    for r, g, b in pixels:
        key = (r // 16, g // 16, b // 16)
        entry = sums.setdefault(key, [0, 0, 0, 0])
        entry[0] += r
        entry[1] += g
        entry[2] += b
        entry[3] += 1

    picked: list[tuple[int, int, int]] = []
    for key, _ in buckets.most_common():
        total_r, total_g, total_b, n = sums[key]
        candidate = (total_r // n, total_g // n, total_b // n)
        if any(_distance(candidate, chosen) < 60 for chosen in picked):
            continue
        picked.append(candidate)
        if len(picked) == count:
            break

    return [f"{r:02x}{g:02x}{b:02x}" for r, g, b in picked]


def _distance(left: tuple[int, int, int], right: tuple[int, int, int]) -> float:
    return sum((a - b) ** 2 for a, b in zip(left, right)) ** 0.5


def suggest(path: Path, stem: str, with_colors: bool = True) -> dict:
    """Build the prefill for the rename box."""
    cleaned = clean_stem(stem)
    existing = trailing_hexes(cleaned)
    base, variant = split_variant(cleaned)

    sampled: list[str] = []
    if with_colors and not existing and not variant:
        sampled = extract_colors(path)
        if sampled:
            core = base if not existing else "_".join(base.split("_")[: -len(existing)])
            cleaned = "_".join([core, *sampled])

    return {
        "suggestion": cleaned,
        "sampled_colors": sampled,
        "before": analyse(stem),
        "after": analyse(cleaned),
    }
