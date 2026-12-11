"""
================================================================================
FILE GUIDE — logo_spec_check.py (which files in static/logos break the spec)
================================================================================

What this script does:
    Checks every PNG in static/logos/{teams,leagues,tournaments,trophies}
    against the naming rules in docs/logos.md and reports each violation with
    the file that causes it.

Rules checked (and why each one matters):
    spaces           Spec says underscores instead of spaces.
    bad hex          A trailing colour group that is not exactly 6 hex digits.
                     logo_utils.HEX_PAIR only accepts 6, so a 5- or 7-digit
                     group is silently ignored and the colour is lost.
    single hex       A main logo with one colour group. color_primary is set
                     but color_secondary falls back to a SHA1 colour.
    no colours       A main logo with no colour groups at all, so BOTH brand
                     colours come from derive_fallback_colors().
    copy suffix      A trailing _1 / _2 left over from duplicate saves. It sits
                     where a colour should be and blocks hex parsing.
    unknown variant  A suffix that is not small / insig / wordmark / wm / alt /
                     throwback / tb, so the UI cannot resolve it as a variant.
    opaque           No alpha channel, or a fully opaque background on a
                     non-square file. Square full-bleed marks (flags, tiles)
                     are allowed to be fully opaque.

How to run (from repo root):
    .\\.venv\\Scripts\\python scripts/logo_spec_check.py
    .\\.venv\\Scripts\\python scripts/logo_spec_check.py --rule "no colours"
    .\\.venv\\Scripts\\python scripts/logo_spec_check.py --csv violations.csv

Read-only. Nothing is renamed, moved or deleted.
================================================================================
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
LOGOS_DIR = ROOT / "static" / "logos"
FOLDERS = ("teams", "leagues", "tournaments", "trophies")

# What the game actually accepts: logo_utils.HEX_PAIR is exactly 6 hex digits.
GOOD_HEX = re.compile(r"^[0-9A-Fa-f]{6}$")
# A mistyped colour is a near miss on six digits — one short or one or two
# long. Anything shorter is an abbreviation (B8C, GAC), not a broken colour.
HEXISH = re.compile(r"^(?:[0-9A-Fa-f]{5}|[0-9A-Fa-f]{7,8})$")

KNOWN_VARIANTS = {"small", "insig", "wordmark", "wm", "alt", "secondary", "throwback", "tb"}
VENUE_TAGS = {"home", "away"}
# Suffixes that appear in the folder but are not variants the resolver knows.
SUSPECT_VARIANTS = {"patch", "badge", "insignia"}

# Trophies are event art with no team identity, so colour rules do not apply.
COLOUR_RULE_FOLDERS = {"teams", "leagues", "tournaments"}


def tokens_of(stem: str) -> list[str]:
    return [t for t in re.split(r"[_\s]+", stem) if t]


def check_transparency(path: Path) -> str | None:
    """Return a violation string when a non-square PNG is not transparent.

    Square files that fill every pixel are full-bleed marks (flags, tiles).
    Those do not need a transparent backplate — the art *is* the square.
    """
    try:
        with Image.open(path) as img:
            img.load()
            width, height = img.size
            if width == height:
                return None
            if img.mode not in ("RGBA", "LA", "P"):
                return "opaque (no alpha channel)"
            rgba = img.convert("RGBA")
            alpha = rgba.getchannel("A")
            if alpha.getextrema()[0] == 255:
                return "opaque (alpha fully solid)"
    except Exception as exc:  # noqa: BLE001 - report unreadable art, do not crash
        return f"unreadable ({type(exc).__name__})"
    return None


def check_file(path: Path, folder: str) -> list[str]:
    stem = path.stem
    issues: list[str] = []

    if " " in stem:
        issues.append("spaces")

    parts = tokens_of(stem)

    # Walk the tail: copy suffixes, then colour groups, then a variant token.
    tail = list(parts)
    copy_suffix = False
    while len(tail) > 1 and tail[-1].isdigit() and len(tail[-1]) <= 2:
        tail.pop()
        copy_suffix = True
    if copy_suffix:
        issues.append("copy suffix")

    hexes: list[str] = []
    bad_hexes: list[str] = []
    while len(tail) > 1:
        token = tail[-1]
        if GOOD_HEX.match(token):
            # Exactly what logo_utils.HEX_PAIR accepts, so treat it as a colour
            # even when it is all letters (ffffff, eeecea, bfbfbf).
            hexes.insert(0, tail.pop())
            continue
        # Wrong length to be a colour. Requiring a digit keeps ordinary words
        # made only of hex letters (cafe, faced) from being read as colours.
        if HEXISH.match(token) and any(ch.isdigit() for ch in token):
            bad_hexes.insert(0, tail.pop())
            continue
        break
    if bad_hexes:
        issues.append(f"bad hex ({', '.join(bad_hexes)})")

    variant = None
    venue = None
    if len(tail) > 1 and tail[-1].lower() in VENUE_TAGS:
        venue = tail.pop().lower()
    if len(tail) > 1 and tail[-1].lower() in KNOWN_VARIANTS:
        variant = tail[-1].lower()
    elif len(tail) > 1 and tail[-1].lower() in SUSPECT_VARIANTS:
        variant = tail[-1].lower()
        issues.append(f"unknown variant ({tail[-1].lower()})")
    if venue and variant is None:
        variant = venue

    # Colour rules only apply to a main mark. Variants intentionally carry none.
    if folder in COLOUR_RULE_FOLDERS and variant is None:
        if len(hexes) == 0 and not bad_hexes:
            issues.append("no colours")
        elif len(hexes) == 1:
            issues.append("single hex")

    transparency = check_transparency(path)
    if transparency:
        issues.append(transparency)

    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description="Find static/logos files that break docs/logos.md.")
    parser.add_argument("--folder", choices=FOLDERS)
    parser.add_argument("--rule", help="Only show files hit by rules containing this text")
    parser.add_argument("--csv", metavar="PATH")
    args = parser.parse_args()

    folders = [args.folder] if args.folder else list(FOLDERS)

    findings: list[dict] = []
    total = 0
    for folder in folders:
        directory = LOGOS_DIR / folder
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.png"), key=lambda p: p.name.lower()):
            total += 1
            issues = check_file(path, folder)
            if not issues:
                continue
            if args.rule and not any(args.rule.lower() in issue.lower() for issue in issues):
                continue
            findings.append({"Folder": folder, "File": path.name, "Issues": "; ".join(issues)})

    by_rule: dict[str, list[dict]] = defaultdict(list)
    for finding in findings:
        for issue in finding["Issues"].split("; "):
            key = re.sub(r"\s*\(.*\)$", "", issue)
            by_rule[key].append(finding)

    print(f"Scanned {total} PNGs in {', '.join(folders)}")
    print(f"Files with at least one violation: {len(findings)}\n")

    print("=" * 92)
    print(f"{'Rule':<26}{'Files':>6}")
    print("=" * 92)
    for rule, hits in sorted(by_rule.items(), key=lambda kv: -len(kv[1])):
        print(f"{rule:<26}{len(hits):>6}")

    for rule, hits in sorted(by_rule.items(), key=lambda kv: -len(kv[1])):
        print(f"\n{'=' * 92}")
        print(f"{rule.upper()}  ({len(hits)} files)")
        print("=" * 92)
        for finding in hits:
            print(f"  {finding['Folder']:<13}{finding['File']:<62}{finding['Issues']}")

    if args.csv:
        out = Path(args.csv)
        with out.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=["Folder", "File", "Issues"])
            writer.writeheader()
            writer.writerows(findings)
        print(f"\nWrote {len(findings)} rows to {out}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
