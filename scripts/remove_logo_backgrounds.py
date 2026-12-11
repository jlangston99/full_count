"""Make opaque logo backgrounds transparent.

Finds PNGs under static/logos/ whose border pixels are opaque and light
(white/near-white background baked into the art), then flood-fills that
background color from the edges to full transparency. Badge shapes are
preserved because the fill never crosses non-background pixels.

Originals are backed up to static/logos_originals/ before modification.
Dark borders (e.g. a black frame that is part of the logo) are left alone.

Usage:
    python scripts/remove_logo_backgrounds.py           # apply
    python scripts/remove_logo_backgrounds.py --dry-run # report only
"""

from __future__ import annotations

import shutil
import sys
from collections import deque
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
LOGOS_DIR = ROOT / "static" / "logos"
BACKUP_DIR = ROOT / "static" / "logos_originals"

# Background must be light — protects logos whose dark frame reaches the edge.
MIN_BG_LUMINANCE = 185
# Per-channel distance from detected background color still treated as background.
TOLERANCE = 34
# Fraction of border samples that must be opaque background for us to act.
MIN_BORDER_MATCH = 0.5


def luminance(rgb: tuple[int, int, int]) -> float:
    r, g, b = rgb
    return 0.299 * r + 0.587 * g + 0.114 * b


def detect_background(rgba: Image.Image) -> tuple[int, int, int] | None:
    """Return the light background color if the border is mostly that color."""
    w, h = rgba.size
    px = rgba.load()
    border: list[tuple[int, int, int]] = []
    step = max(1, (w + h) // 100)
    for x in range(0, w, step):
        for y in (0, h - 1):
            r, g, b, a = px[x, y]
            if a >= 250:
                border.append((r, g, b))
    for y in range(0, h, step):
        for x in (0, w - 1):
            r, g, b, a = px[x, y]
            if a >= 250:
                border.append((r, g, b))
    total_samples = 2 * (len(range(0, w, step)) + len(range(0, h, step)))
    if not border or len(border) / total_samples < MIN_BORDER_MATCH:
        return None
    # Use the most common quantized border color as the candidate background.
    counts: dict[tuple[int, int, int], int] = {}
    for rgb in border:
        key = (rgb[0] // 16, rgb[1] // 16, rgb[2] // 16)
        counts[key] = counts.get(key, 0) + 1
    key = max(counts, key=counts.get)
    if counts[key] / len(border) < MIN_BORDER_MATCH:
        return None
    bg = (key[0] * 16 + 8, key[1] * 16 + 8, key[2] * 16 + 8)
    if luminance(bg) < MIN_BG_LUMINANCE:
        return None
    # Only neutral (white/gray) backgrounds — a saturated border color is
    # almost certainly part of the logo art, not a backdrop.
    if max(bg) - min(bg) > 40:
        return None
    return bg


def remove_background(rgba: Image.Image, bg: tuple[int, int, int]) -> int:
    """Flood-fill background-colored pixels from the edges to transparent."""
    w, h = rgba.size
    px = rgba.load()

    def is_bg(x: int, y: int) -> bool:
        r, g, b, a = px[x, y]
        if a < 250:
            return False
        return (
            abs(r - bg[0]) <= TOLERANCE
            and abs(g - bg[1]) <= TOLERANCE
            and abs(b - bg[2]) <= TOLERANCE
        )

    queue: deque[tuple[int, int]] = deque()
    visited = bytearray(w * h)
    for x in range(w):
        for y in (0, h - 1):
            if is_bg(x, y):
                queue.append((x, y))
                visited[y * w + x] = 1
    for y in range(h):
        for x in (0, w - 1):
            if not visited[y * w + x] and is_bg(x, y):
                queue.append((x, y))
                visited[y * w + x] = 1

    cleared = 0
    while queue:
        x, y = queue.popleft()
        r, g, b, _ = px[x, y]
        px[x, y] = (r, g, b, 0)
        cleared += 1
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= nx < w and 0 <= ny < h and not visited[ny * w + nx] and is_bg(nx, ny):
                visited[ny * w + nx] = 1
                queue.append((nx, ny))
    return cleared


def main() -> int:
    dry_run = "--dry-run" in sys.argv
    changed = 0
    for path in sorted(LOGOS_DIR.rglob("*.png")):
        try:
            with Image.open(path) as img:
                rgba = img.convert("RGBA")
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR {path.name}: {exc}")
            continue
        bg = detect_background(rgba)
        if bg is None:
            continue
        if dry_run:
            print(f"WOULD FIX {path.relative_to(LOGOS_DIR)} (bg ~ #{bg[0]:02x}{bg[1]:02x}{bg[2]:02x})")
            changed += 1
            continue
        backup = BACKUP_DIR / path.relative_to(LOGOS_DIR)
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not backup.exists():
            shutil.copy2(path, backup)
        cleared = remove_background(rgba, bg)
        rgba.save(path)
        pct = cleared / (rgba.size[0] * rgba.size[1])
        print(f"FIXED {path.relative_to(LOGOS_DIR)}: cleared {cleared} px ({pct:.0%})")
        changed += 1
    print(f"\n{'Would change' if dry_run else 'Changed'} {changed} file(s). Backups in {BACKUP_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
