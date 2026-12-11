"""
================================================================================
FILE GUIDE — lowercase_logo_hex.py (one-shot hex casing hygiene)
================================================================================

What this script does:
    Renames PNG files under static/logos/{teams,leagues,tournaments,nations}
    so every valid 6-digit hex colour token in the filename stem is lowercase.
    Name tokens, abbreviations, and variant suffixes are left unchanged.

Who runs it:
    A developer when standardizing logo filenames (SIM-280). Not run at runtime.

How to run (from repo root):
    .\\.venv\\Scripts\\python scripts/lowercase_logo_hex.py            # preview
    .\\.venv\\Scripts\\python scripts/lowercase_logo_hex.py --apply    # rename

Collision policy:
    If two files in the same folder would land on the same path after
    lowercasing hex groups, the script exits with an error instead of overwriting.
================================================================================
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.logo_utils import HEX_PAIR, clear_logo_caches

LOGO_FOLDERS = ("teams", "leagues", "tournaments", "nations")


def lowercase_hex_in_stem(stem: str) -> str:
    """Lowercase every 6-digit hex token; leave all other underscore parts as-is."""
    parts = stem.split("_")
    return "_".join(part.lower() if HEX_PAIR.match(part) else part for part in parts)


def build_rename_plan(
    logos_dir: Path,
    folders: tuple[str, ...] = LOGO_FOLDERS,
) -> tuple[list[tuple[Path, Path]], list[str]]:
    """Return planned renames and collision error messages."""
    renames: list[tuple[Path, Path]] = []
    collisions: list[str] = []

    for folder in folders:
        target_dir = logos_dir / folder
        if not target_dir.is_dir():
            continue

        by_target: dict[Path, list[Path]] = defaultdict(list)
        for path in sorted(target_dir.glob("*.png")):
            new_stem = lowercase_hex_in_stem(path.stem)
            if new_stem == path.stem:
                continue
            target = path.with_name(f"{new_stem}.png")
            by_target[target].append(path)

        for target, sources in by_target.items():
            if len(sources) > 1:
                names = ", ".join(source.name for source in sources)
                collisions.append(f"{folder}: {names} -> {target.name}")
                continue
            source = sources[0]
            if target.exists() and target.resolve() != source.resolve():
                collisions.append(
                    f"{folder}: {source.name} -> {target.name} (target already exists)"
                )
                continue
            renames.append((source, target))

    return renames, collisions


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Rename files (default is dry run)")
    args = parser.parse_args()

    logos_dir = ROOT / "static" / "logos"
    renames, collisions = build_rename_plan(logos_dir)

    print(f"Planned renames: {len(renames)}")
    for source, target in renames[:25]:
        print(f"  {source.parent.name}/{source.name} -> {target.name}")
    if len(renames) > 25:
        print(f"  ... and {len(renames) - 25} more")

    if collisions:
        print(f"\nCollisions ({len(collisions)}):", file=sys.stderr)
        for message in collisions:
            print(f"  {message}", file=sys.stderr)
        return 1

    if not renames:
        print("\nNothing to rename.")
        return 0

    if not args.apply:
        print("\nDry run only. Re-run with --apply to rename files.")
        return 0

    for source, target in renames:
        source.rename(target)
    clear_logo_caches()
    print(f"\nRenamed {len(renames)} files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
