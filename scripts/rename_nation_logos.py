"""
================================================================================
FILE GUIDE — rename_nation_logos.py (one-time maintenance tool)
================================================================================

What this script does:
    Renames PNG logo files under static/logos/teams so each filename includes
    the nation's three-letter abbreviation (e.g. canada.png → canada_CAN.png).
    This helps the game match image files to database nation rows reliably.

Who runs it:
    A developer or designer when nation logos were exported without abbreviations.
    It is NOT run during normal gameplay or server startup.

How to run (from repo root):
    python scripts/rename_nation_logos.py
    python scripts/rename_nation_logos.py --dry-run   # preview only, no renames

Key idea:
    Reads nation names from the database, finds matching logo files on disk,
    and inserts the abbreviation into the filename if missing.
================================================================================

Example:
  American_Samoa_000066_bd1021.png -> American_Samoa_ASA_000066_bd1021.png
  canada_small.png -> canada_CAN_small.png
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from backend.config import get_settings
from backend.database import SessionLocal
from backend.logo_utils import HEX_PAIR, _matches_entity, _matches_entity_tokens, _normalize
from backend.models import Nation

VARIANT_SUFFIXES = frozenset(
    {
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
        "baseball",
    }
)

# Filename typos / aliases that do not match nation names directly.
MANUAL_STEM_PREFIXES: dict[str, str] = {
    "central_africa_republic": "Central African Republic",
    "chinese_taipei": "Taiwan",
    "dijbouti": "Djibouti",
    "ivory_coast": "Côte d'Ivoire",
    "naimbia": "Namibia",
    "turkey": "Türkiye",
    "uae": "United Arab Emirates",
}

DUPLICATE_SUFFIX = re.compile(r" \(\d+\)$")


def _detect_variant(parts: list[str]) -> tuple[list[str], str | None]:
    if not parts:
        return parts, None
    leftover = list(parts)
    tags: list[str] = []
    while leftover and leftover[-1].lower() in VARIANT_SUFFIXES and len(tags) < 2:
        tags.append(leftover.pop())
    if not tags:
        return parts, None
    return leftover, "_".join(reversed(tags))


def _abbreviation_already_placed(parts: list[str], abbreviation: str, variant: str | None) -> bool:
    abbr = abbreviation.strip()
    if not abbr:
        return False

    for part in parts:
        if HEX_PAIR.match(part.strip()):
            break
        if part == abbr:
            return True
    return False


def insert_abbreviation(stem: str, abbreviation: str) -> str | None:
    abbr = abbreviation.strip()
    if not abbr:
        return None

    parts, variant = _detect_variant(stem.split("_"))
    if _abbreviation_already_placed(parts, abbr, variant):
        return None

    hex_index = next((index for index, part in enumerate(parts) if HEX_PAIR.match(part.strip())), None)

    if hex_index is not None:
        new_parts = parts[:hex_index] + [abbr] + parts[hex_index:]
    else:
        new_parts = [*parts, abbr]

    if variant is not None:
        new_parts.append(variant)

    return "_".join(new_parts)


def normalize_stem(stem: str) -> str:
    return DUPLICATE_SUFFIX.sub("", stem)


def resolve_nation(stem: str, nations_by_name: dict[str, str]) -> tuple[str, str] | None:
    stem = normalize_stem(stem)
    for name, abbreviation in nations_by_name.items():
        if _matches_entity(stem, name, None) or _matches_entity_tokens(stem, name):
            return name, abbreviation

    normalized_stem = _normalize(stem)
    for prefix, nation_name in MANUAL_STEM_PREFIXES.items():
        if normalized_stem.startswith(_normalize(prefix)):
            abbreviation = nations_by_name.get(nation_name)
            if abbreviation:
                return nation_name, abbreviation
    return None


def build_rename_plan(nations_dir: Path, nations_by_name: dict[str, str]) -> tuple[list[tuple[Path, Path]], list[str], list[str]]:
    renames: list[tuple[Path, Path]] = []
    skipped: list[str] = []
    unresolved: list[str] = []

    taken_targets: set[Path] = set()

    for path in sorted(nations_dir.glob("*.png")):
        nation = resolve_nation(path.stem, nations_by_name)
        if nation is None:
            unresolved.append(path.name)
            continue

        _, abbreviation = nation
        clean = normalize_stem(path.stem)
        new_stem = insert_abbreviation(clean, abbreviation)
        if new_stem is None:
            skipped.append(path.name)
            continue
        if new_stem == path.stem:
            skipped.append(path.name)
            continue

        target = path.with_name(f"{new_stem}.png")
        suffix = 2
        while target in taken_targets or (target.exists() and target.resolve() != path.resolve()):
            target = path.with_name(f"{new_stem}_{suffix}.png")
            suffix += 1
        taken_targets.add(target)
        renames.append((path, target))

    return renames, skipped, unresolved


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Rename files (default is dry run)")
    args = parser.parse_args()

    settings = get_settings()
    nations_dir = settings.static_dir / "logos" / "nations"
    if not nations_dir.is_dir():
        print(f"Missing nations logo folder: {nations_dir}", file=sys.stderr)
        return 1

    db = SessionLocal()
    try:
        nations_by_name = {
            nation.name: nation.abbreviation
            for nation in db.scalars(select(Nation).order_by(Nation.name)).all()
            if nation.abbreviation
        }
    finally:
        db.close()

    renames, skipped, unresolved = build_rename_plan(nations_dir, nations_by_name)

    print(f"Planned renames: {len(renames)}")
    print(f"Already include abbreviation: {len(skipped)}")
    print(f"Unresolved: {len(unresolved)}")
    for source, target in renames[:20]:
        print(f"  {source.name} -> {target.name}")
    if len(renames) > 20:
        print(f"  ... and {len(renames) - 20} more")
    for item in unresolved:
        print(f"  UNRESOLVED: {item}")

    if unresolved:
        return 1

    if not args.apply:
        print("\nDry run only. Re-run with --apply to rename files.")
        return 0

    for source, target in renames:
        source.rename(target)
    print(f"\nRenamed {len(renames)} files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
