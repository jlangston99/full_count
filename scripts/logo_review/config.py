"""
================================================================================
FILE GUIDE — logo_review/config.py (shared settings for the logo reviewer)
================================================================================

What this file does:
    Holds the one true definition of "which files in the OneDrive logo library
    count as logos". Every other part of the reviewer imports these lists, so
    the indexer, the review UI, and docs/logo-library-audit.md can never drift
    apart and start reporting different totals.

Who reads it:
    index.py, grouping.py, server.py, apply.py — and anyone re-running the
    audit numbers by hand.

Override the library location without editing this file:
    setx LOGO_LIBRARY_ROOT "D:\\some\\other\\logos"
================================================================================
"""

from __future__ import annotations

import os
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# The source archive. Everything the reviewer reads lives under here.
DEFAULT_LIBRARY_ROOT = Path(
    r"C:\Users\jackl\OneDrive\Documents\Out of the Park Developments\logos"
)
LIBRARY_ROOT = Path(os.environ.get("LOGO_LIBRARY_ROOT", DEFAULT_LIBRARY_ROOT))

# Reviewer state. Gitignored — safe to delete to force a full re-index.
DATA_DIR = REPO_ROOT / ".logo_review"
DB_PATH = DATA_DIR / "logo_review.sqlite3"
THUMB_DIR = DATA_DIR / "thumbs"

# Deleted files are MOVED here, never unlinked. OneDrive sync plus a hard
# delete is unrecoverable, so every removal stays reversible on disk.
TRASH_DIR = DATA_DIR / "_trash"
UNDO_DIR = DATA_DIR / "undo"

SERVER_HOST = "127.0.0.1"
SERVER_PORT = 8010

THUMB_SIZE = 220

# ---------------------------------------------------------------------------
# What counts as a logo
# ---------------------------------------------------------------------------

# Uniform art, not team marks. These folders hold ~81,000 files and are the
# reason the raw tree is 133k files while the logo pool is only ~52k.
EXCLUDED_TOP_FOLDERS = frozenset(
    {
        "! custom uniforms",
        "! jerseys",
        "! ballcaps",
        "! pants",
        "! socks",
        "! jersey_fonts",
    }
)

# Uniform files misfiled INTO the logo folders, identified by name prefix.
EXCLUDED_FILENAME_PREFIXES = ("jersey", "jerseys", "socks", "caps", "ballcap", "pants", "uniform")

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".jfif"})

# The 118 mascot-theme folders (bird hawk falcon eagle, mammal bears, tribal…)
# are deliberately NOT excluded. ~1,000 of their files are finished, spec-
# compliant team marks filed by mascot instead of by team name.

# ---------------------------------------------------------------------------
# Naming spec (mirrors docs/logos.md)
# ---------------------------------------------------------------------------

HEX_TOKEN = re.compile(r"^[0-9A-Fa-f]{6}$")
VARIANT_SUFFIX = re.compile(
    r"_((?:small|insig|wordmark|wm|alt|secondary|throwback|tb)(?:_(?:home|away))?|(?:home|away))(\d*)(_\d+)?$",
    re.IGNORECASE,
)
COPY_MARKER = re.compile(r"(\(\d+\)$|^Copy of |\s-\sCopy(\s\(\d+\))?$)", re.IGNORECASE)
ERA_MARKER = re.compile(r"(\d{4}-\d{4}|\d{4}-pres|_\d{4}$)", re.IGNORECASE)
SPORTSLOGOS_SUFFIX = re.compile(r"[\^\-_](a|w|s|aa|a-1|w-1)$", re.IGNORECASE)
SVG_IN_STEM = re.compile(r"\.svg$", re.IGNORECASE)


def is_candidate(path: Path) -> bool:
    """True when this file belongs in the logo pool."""
    if path.suffix.lower() not in IMAGE_EXTENSIONS:
        return False
    if path.name.lower().startswith(EXCLUDED_FILENAME_PREFIXES):
        return False
    try:
        top = path.relative_to(LIBRARY_ROOT).parts[0]
    except ValueError:
        return False
    return top not in EXCLUDED_TOP_FOLDERS


def folder_tag(path: Path) -> str:
    """The sorting folder a file is filed under — its 'tag'.

    A logo filed at '!L\\los_angeles_dodgers.png' is tagged '!L'. The same art
    under '!A' is a second, deliberate tag rather than a wasted copy.
    """
    try:
        rel = path.relative_to(LIBRARY_ROOT)
    except ValueError:
        return "(unknown)"
    return rel.parts[0] if len(rel.parts) > 1 else "(root)"


def iter_library_files():
    """Yield every logo-pool file under LIBRARY_ROOT."""
    for entry in LIBRARY_ROOT.rglob("*"):
        if entry.is_file() and is_candidate(entry):
            yield entry


def ensure_dirs() -> None:
    for directory in (DATA_DIR, THUMB_DIR, TRASH_DIR, UNDO_DIR):
        directory.mkdir(parents=True, exist_ok=True)
