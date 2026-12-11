"""
================================================================================
FILE GUIDE — apply_logo_fixes.py (rename the spec violations found by the check)
================================================================================

What this script does:
    Applies a fixed list of renames to static/logos/teams, and reports what each
    one does to the brand colours the game will parse.

    Dry run by default. Nothing moves until you pass --apply.

Why it reports colours:
    backend/logo_utils.parse_logo_filename takes the FIRST TWO unique 6-digit
    hex groups in the stem (primary, then secondary). Extra unique groups are
    tertiary / quaternary in the UI.

How to run (from repo root):
    .\\.venv\\Scripts\\python scripts/apply_logo_fixes.py            # preview
    .\\.venv\\Scripts\\python scripts/apply_logo_fixes.py --apply    # do it
================================================================================
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import logo_utils

TEAMS_DIR = ROOT / "static" / "logos" / "teams"

# (current name, new name, why)
RENAMES: tuple[tuple[str, str, str], ...] = (
    (
        "monaco_racers_ffcc530_0D223F_ffffff.png",
        "monaco_racers_ffc530_0D223F_ffffff.png",
        "ffcc530 -> ffc530 (7 digits, doubled c)",
    ),
    (
        "san_juan_garitas_00000_2fb6d6_b9371a.png",
        "san_juan_garitas_000000_2fb6d6_b9371a.png",
        "00000 -> 000000 (5 digits)",
    ),
    (
        "los_angeles_angels_a2080a_d6ac16_fe9130f.png",
        "los_angeles_angels_a2080a_d6ac16_e9130f.png",
        "fe9130f -> e9130f (7 digits)",
    ),
    (
        "Quito_Cinchonas_e56d78_a4b530_cab382f.png",
        "Quito_Cinchonas_e56d78_a4b530_cab382.png",
        "cab382f -> cab382 (7 digits)",
    ),
    (
        "shanghai_ossen_red_eagles_d14432_2d1709_1.png",
        "shanghai_ossen_red_eagles_d14432_2d1709.png",
        "drop _1 copy suffix",
    ),
    (
        "chicago_blue_collars_wordmark_home.png",
        "chicago_blue_collars_wordmark.png",
        "drop _home (not a spec variant)",
    ),
    (
        "chiriqui_federales_small.png",
        "Chiriquí_federales_small.png",
        "match the accented spelling used by the main",
    ),
    (
        "chiriqui_federales_wordmark.png",
        "Chiriquí_federales_wordmark.png",
        "match the accented spelling used by the main",
    ),
)


def colours(filename: str) -> str:
    primary, secondary = logo_utils.parse_logo_filename(filename)
    if primary is None:
        return "none (SHA1 fallback)"
    return f"{primary} / {secondary}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Rename logo files flagged by logo_spec_check.")
    parser.add_argument("--apply", action="store_true", help="Actually rename (default: preview)")
    parser.add_argument(
        "--safe-only",
        action="store_true",
        help="Skip renames that would change the parsed brand colours",
    )
    args = parser.parse_args()

    plan: list[tuple[Path, Path, str]] = []
    problems: list[str] = []

    for current, new, reason in RENAMES:
        src = TEAMS_DIR / current
        dst = TEAMS_DIR / new
        if not src.is_file():
            problems.append(f"missing source: {current}")
            continue
        if dst.exists() and dst != src:
            problems.append(f"target already exists: {new}")
            continue
        if args.safe_only and colours(src.name) != colours(dst.name):
            problems.append(f"holding back (would change colours): {current}")
            continue
        plan.append((src, dst, reason))

    print(f"{'=' * 100}")
    print(f"PLAN  ({len(plan)} renames)" + ("  [DRY RUN]" if not args.apply else "  [APPLYING]"))
    print("=" * 100)

    changed_colours: list[tuple[str, str, str]] = []
    for src, dst, reason in plan:
        before = colours(src.name)
        after = colours(dst.name)
        print(f"\n  {src.name}")
        print(f"    -> {dst.name}")
        print(f"    reason : {reason}")
        if before != after:
            print(f"    COLOURS: {before}   ==>   {after}   (CHANGED)")
            changed_colours.append((dst.name, before, after))
        else:
            print(f"    colours: {before}   (unchanged)")

    if problems:
        print(f"\n{'=' * 100}")
        print("SKIPPED")
        print("=" * 100)
        for problem in problems:
            print(f"  {problem}")

    if args.apply:
        for src, dst, _ in plan:
            src.rename(dst)
        print(f"\nRenamed {len(plan)} files.")
        logo_utils.clear_logo_caches()
    else:
        print("\nDry run only. Re-run with --apply to rename.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
