"""
================================================================================
FILE GUIDE — logo_inventory.py (what is in static/logos, as a table)
================================================================================

What this script does:
    Reads every PNG in static/logos/{teams,leagues,tournaments,trophies} and
    reports one row per file:

        Team Name | Nickname | City | Country | Logo Type

Where each column comes from:
    Seeded teams  — backend/seed_data.py TEMPLATE_LEAGUE_SPECS is authoritative
                    for name / nickname / city / country. Files are matched to
                    those teams with backend/logo_utils._match_score, the same
                    scorer the API uses, so this agrees with what the game sees.
    Other teams   — most of the library is teams that are not seeded yet. Their
                    city and nickname are parsed out of the filename, and the
                    country comes from the OOTP gazetteer in data/csv
                    (cities -> states -> nations, most populous city wins ties).
    Leagues /     — matched by the _ABBR_ token in the filename against
    tournaments     TEMPLATE_LEAGUE_SPECS and TEMPLATE_TOURNAMENT_SPECS.

    Logo Type is main / small / insig / wordmark / alt / throwback, plus
    optional home/away tags (wordmark_away), via logo_utils._detect_variant.

Note on seed_data: LEAGUE_SPECS is deliberately emptied at the bottom of that
module (it is "what actually seeds"). The real definitions live in the
TEMPLATE_* lists, which is what this script reads.

How to run (from repo root):
    .\\.venv\\Scripts\\python scripts/logo_inventory.py            # full tables
    .\\.venv\\Scripts\\python scripts/logo_inventory.py --quiet    # summary only
    .\\.venv\\Scripts\\python scripts/logo_inventory.py --by-team  # one row/team
    .\\.venv\\Scripts\\python scripts/logo_inventory.py --csv out.csv
    .\\.venv\\Scripts\\python scripts/logo_inventory.py --json out.json

Read-only. Nothing is renamed, moved or deleted.
================================================================================
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import logo_utils
from backend.seed_data import TEMPLATE_LEAGUE_SPECS, TEMPLATE_TOURNAMENT_SPECS

LOGOS_DIR = ROOT / "static" / "logos"
GAZETTEER_DIR = ROOT / "data" / "csv"
FOLDERS = ("teams", "leagues", "tournaments", "trophies")

# 5 chars because a few files carry typo'd hex like "00000" or "fe9130f".
HEX_TOKEN = re.compile(r"^[0-9A-Fa-f]{5,7}$")

VARIANT_TOKENS = {
    "small": "small",
    "sm": "small",
    "insig": "insig",
    "insignia": "insig",
    "wordmark": "wordmark",
    "wm": "wordmark",
    "alt": "alt",
    "secondary": "alt",
    "throwback": "throwback",
    "tb": "throwback",
    "badge": "insig",
}
VENUE_TOKENS = {
    "home": "home",
    "away": "away",
}
TAG_TOKENS = {**VARIANT_TOKENS, **VENUE_TOKENS}

# Team logos whose leading tokens are a region or nation rather than a city.
COUNTRY_OVERRIDES = {
    "haudenosaunee": "First Nations",
    "guyana": "Guyana",
    "guam": "Guam",
    "nauru": "Nauru",
    "macau": "Macau",
    "hutu": "Rwanda",
    "annapurna": "Nepal",
    "virgin gorda": "British Virgin Islands",
    "hill country": "USA",
    "eko": "Nigeria",
    "chiriqui": "Panama",
    "damascus": "Syria",
    "latakia": "Syria",
    "monaco": "Monaco",
    "tortola": "British Virgin Islands",
    "saint peter port": "Guernsey",
    "kobenhavn": "Denmark",
    "kbenhavn": "Denmark",
    "copenhagen": "Denmark",
    # Ambiguous city names where the gazetteer's most-populous rule picks the
    # wrong one: Panama City FL outranks Panama City PA, and there is a Douala
    # in Benin and a Georgetown in Guyana.
    "panama city": "Panama",
    "douala": "Cameroon",
    "georgetown": "USA",
    # Venezuelan clubs named for the state they represent; they play in cities
    # (Maracay, Valencia) that are not in the filename.
    "aragua": "Venezuela",
    "carabobo": "Venezuela",
}

# Filename nick tokens that are abbreviations. Team Name keeps the short form
# (Annapurna MR); Nickname shows the expanded words, both capitalized.
NICK_ABBREVS = {
    "mr": ("MR", "Mountain Range"),
}


def strip_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFD", text) if unicodedata.category(ch) != "Mn"
    )


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", strip_accents(text).lower()).strip()


def _title_token(token: str) -> str:
    """Title-case a name token without turning MR into Mr."""
    if token.isalpha() and token.isupper() and 2 <= len(token) <= 4:
        return token
    if token.isalpha() and len(token) <= 3 and token.lower() in NICK_ABBREVS:
        return NICK_ABBREVS[token.lower()][0]
    return token.title()


# ---------------------------------------------------------------- gazetteer


def load_gazetteer() -> dict[str, str]:
    """city name (normalised) -> country name, most populous city winning ties."""
    if not GAZETTEER_DIR.is_dir():
        return {}

    def read(name: str) -> list[dict]:
        path = GAZETTEER_DIR / name
        if not path.is_file():
            return []
        with path.open(encoding="utf-8-sig", errors="replace") as handle:
            return list(csv.DictReader(handle))

    nations = {row["id"]: row["name"] for row in read("nations.csv")}
    states = {row["id"]: nations.get(row["nation_id"], "") for row in read("states.csv")}

    best: dict[str, tuple[int, str]] = {}
    for row in read("cities.csv"):
        country = states.get(row.get("state_id", ""), "")
        if not country:
            continue
        key = norm(row.get("name", ""))
        if not key:
            continue
        try:
            pop = int(row.get("pop") or 0)
        except ValueError:
            pop = 0
        if key not in best or pop > best[key][0]:
            best[key] = (pop, country)
    return {key: country for key, (_, country) in best.items()}


# ------------------------------------------------------------- seeded data


def seeded_teams() -> list[dict]:
    teams = []
    for league in TEMPLATE_LEAGUE_SPECS:
        for spec in league.get("teams", []):
            teams.append(
                {
                    "name": spec["name"],
                    "nick_name": spec.get("nick_name", ""),
                    "city": spec.get("city") or spec["name"],
                    "country": spec.get("country", ""),
                    "abbreviation": spec.get("abbreviation", ""),
                    "league": league.get("abbreviation", ""),
                }
            )
    return teams


def seeded_leagues() -> list[dict]:
    return [
        {
            "name": lg.get("name", ""),
            "abbreviation": lg.get("abbreviation", ""),
            "region": lg.get("region", ""),
        }
        for lg in TEMPLATE_LEAGUE_SPECS
    ]


def seeded_tournaments() -> list[dict]:
    return [
        {
            "name": tn.get("name", ""),
            "abbreviation": tn.get("abbreviation", ""),
            "region": tn.get("type", ""),
        }
        for tn in TEMPLATE_TOURNAMENT_SPECS
    ]


# ------------------------------------------------------------ stem parsing


def split_stem(stem: str) -> tuple[list[str], str, list[str]]:
    """stem -> (name tokens, logo type, trailing hex colours)."""
    # A handful of files use a space where the spec wants an underscore
    # ("singapore merlion_022122.png"), so treat both as separators.
    tokens = [t for t in re.split(r"[_\s]+", stem) if t]

    # Trailing "_1" / "_2" are copy suffixes from duplicate saves. Drop them
    # first, otherwise they block the hex scan and a colour ends up in the name
    # ("shanghai_ossen_red_eagles_d14432_2d1709_1").
    while len(tokens) > 1 and tokens[-1].isdigit() and len(tokens[-1]) <= 2:
        tokens.pop()

    hexes: list[str] = []
    while len(tokens) > 1 and HEX_TOKEN.match(tokens[-1]):
        hexes.insert(0, tokens.pop())

    variant = None
    venue = None
    while len(tokens) > 1 and tokens[-1].lower() in TAG_TOKENS:
        raw = tokens.pop().lower()
        if raw in VENUE_TOKENS:
            venue = VENUE_TOKENS[raw]
        else:
            variant = VARIANT_TOKENS[raw]

    # A few files put the variant before the colours (…_small_ffffff.png).
    if variant is None and venue is None and len(tokens) > 1 and tokens[-1].lower() in TAG_TOKENS:
        raw = tokens.pop().lower()
        if raw in VENUE_TOKENS:
            venue = VENUE_TOKENS[raw]
        else:
            variant = VARIANT_TOKENS[raw]

    base = variant or "main"
    if venue:
        logo_type = venue if base == "main" else f"{base}_{venue}"
    else:
        logo_type = base

    return tokens, logo_type, hexes


def parse_city_nick(tokens: list[str], gazetteer: dict[str, str]) -> tuple[str, str, str]:
    """Split name tokens into (city, nickname, country) using the gazetteer.

    Tries the longest leading run of tokens that is a real city, so
    'dar_es_salaam_giraffes' becomes Dar Es Salaam / Giraffes rather than
    Dar / Es Salaam Giraffes.
    """
    if not tokens:
        return "", "", ""

    for length in range(min(4, len(tokens)), 0, -1):
        candidate = " ".join(tokens[:length])
        key = norm(candidate)
        if key in COUNTRY_OVERRIDES:
            return candidate.title(), " ".join(tokens[length:]).title(), COUNTRY_OVERRIDES[key]
        if key in gazetteer and (length > 1 or len(tokens) > 1):
            return candidate.title(), " ".join(tokens[length:]).title(), gazetteer[key]

    # No gazetteer hit: assume one-token city, remainder nickname.
    city = tokens[0].title()
    nick = " ".join(tokens[1:]).title()
    return city, nick, COUNTRY_OVERRIDES.get(norm(tokens[0]), "")


def is_confident_team_match(stem: str, team: dict) -> bool:
    """Require BOTH the city and the nickname to match, not either one.

    logo_utils._match_score is built for the forward question ("team X asks for
    its logo"), where a city-only hit is a fine tiebreak. Running it backwards
    over a folder that holds many clubs per city makes that generosity wrong:
    on its own it hands lyon_lions to Addis Ababa Lions (nickname only) and
    mexico_city_aztecs to the Chupacabras (city only). Demanding both collapses
    those, because a real hit like sydney_blue_sox satisfies each side.
    """
    nick = team["nick_name"]
    if not nick:
        return False
    if not logo_utils._nick_matches(logo_utils._normalize(stem), nick):
        return False
    stem_tokens = logo_utils._stem_tokens(stem)
    name_tokens = logo_utils._name_tokens(team["name"])
    return bool(name_tokens) and all(
        logo_utils._token_in_stem(token, stem_tokens) for token in name_tokens
    )


def abbreviation_from_tokens(tokens: list[str], known: set[str]) -> str:
    """The _ABBR_ token leagues and tournaments carry before their hexes.

    Accepting any short trailing word turns 'big_ten' into Big/TEN and
    'baseball_world_cup' into Baseball World/CUP, so a trailing token only
    counts as an abbreviation when it is written in caps, is an abbreviation we
    already know, or spells the initials of the words before it (world_cup_wc).
    """
    if len(tokens) < 2:
        return ""
    last = tokens[-1]
    if not last.isalnum() or not 2 <= len(last) <= 6:
        return ""
    if last.isupper():
        return last.upper()
    if last.upper().rstrip("2") in known:
        return last.upper()
    initials = "".join(token[0] for token in tokens[:-1] if token)
    if last.lower() == initials.lower():
        return last.upper()
    return ""


# ------------------------------------------------------------------- rows


def build_rows(folder: str, gazetteer: dict[str, str]) -> list[dict]:
    directory = LOGOS_DIR / folder
    if not directory.is_dir():
        return []

    files = sorted(directory.glob("*.png"), key=lambda p: p.name.lower())
    teams = seeded_teams()
    leagues = seeded_leagues()
    tournaments = seeded_tournaments()
    rows: list[dict] = []

    for path in files:
        stem = path.stem
        tokens, variant, hexes = split_stem(stem)
        row = {
            "Folder": folder,
            "File": path.name,
            "Team Name": "",
            "Nickname": "",
            "City": "",
            "Country": "",
            "Logo Type": variant,
            "Colors": " ".join(f"#{h.upper()}" for h in hexes),
            "Source": "",
            "League": "",
        }

        if folder == "teams":
            best, best_score = None, 0
            for team in teams:
                if not is_confident_team_match(stem, team):
                    continue
                score = logo_utils._match_score(
                    stem, team["name"], team["nick_name"], is_league=False
                )
                if score > best_score:
                    best, best_score = team, score

            if best is not None:
                row.update(
                    {
                        "Team Name": f"{best['name']} {best['nick_name']}".strip(),
                        "Nickname": best["nick_name"],
                        "City": best["city"],
                        "Country": best["country"],
                        "Source": "seeded",
                        "League": best["league"],
                    }
                )
            else:
                city, nick, country = parse_city_nick(tokens, gazetteer)
                abbrev, expanded = NICK_ABBREVS.get(norm(nick), (None, None))
                if abbrev:
                    team_name = f"{city} {abbrev}".strip()
                    nick = expanded
                else:
                    team_name = " ".join(_title_token(t) for t in tokens)
                row.update(
                    {
                        "Team Name": team_name,
                        "Nickname": nick,
                        "City": city,
                        "Country": country,
                        "Source": "filename",
                    }
                )

        elif folder in ("leagues", "tournaments"):
            pool = leagues if folder == "leagues" else tournaments
            known_abbrs = {e["abbreviation"].upper() for e in pool if e["abbreviation"]}
            abbr = abbreviation_from_tokens(tokens, known_abbrs)
            name_tokens = tokens[:-1] if abbr and len(tokens) > 1 else tokens

            match = None
            for entry in pool:
                if entry["abbreviation"] and abbr:
                    # ESL2 / ABC2 etc. are the alternate mark for the same league.
                    if abbr.rstrip("2") == entry["abbreviation"].upper():
                        match = entry
                        break
            if match is None:
                for entry in pool:
                    if norm(entry["name"]) == norm(" ".join(name_tokens)):
                        match = entry
                        break

            if match is not None:
                row.update(
                    {
                        "Team Name": match["name"],
                        "Nickname": match["abbreviation"],
                        "Country": match["region"],
                        "Source": "seeded",
                    }
                )
            else:
                row.update(
                    {
                        "Team Name": " ".join(t.title() for t in name_tokens),
                        "Nickname": abbr,
                        "Source": "filename",
                    }
                )

        else:  # trophies
            row.update(
                {
                    "Team Name": stem.replace("_", " ").title(),
                    "Logo Type": "trophy",
                    "Source": "filename",
                }
            )

        rows.append(row)
    return rows


def group_by_entity(rows: list[dict]) -> list[dict]:
    """Collapse file rows into one row per team, listing the variants held."""
    buckets: dict[str, dict] = {}
    for row in rows:
        key = norm(row["Team Name"]) or row["File"]
        entry = buckets.setdefault(
            key,
            {
                "Team Name": row["Team Name"],
                "Nickname": row["Nickname"],
                "City": row["City"],
                "Country": row["Country"],
                "Source": row["Source"],
                "League": row["League"],
                "types": defaultdict(int),
                "files": 0,
            },
        )
        entry["types"][row["Logo Type"]] += 1
        entry["files"] += 1

    out = []
    for entry in buckets.values():
        types = entry.pop("types")
        entry["Logo Types"] = " ".join(
            f"{name}x{count}" if count > 1 else name
            for name, count in sorted(types.items(), key=lambda kv: (-kv[1], kv[0]))
        )
        out.append(entry)
    return sorted(out, key=lambda e: norm(e["Team Name"]))


# ---------------------------------------------------------------- printing


def print_table(rows: list[dict], title: str) -> None:
    print(f"\n{'=' * 108}")
    print(f"{title}  ({len(rows)} files)")
    print("=" * 108)
    print(f"{'Team Name':<34}{'Nickname':<18}{'City':<20}{'Country':<22}{'Type':<10}")
    print("-" * 108)
    for row in rows:
        print(
            f"{row['Team Name'][:33]:<34}{row['Nickname'][:17]:<18}"
            f"{row['City'][:19]:<20}{row['Country'][:21]:<22}{row['Logo Type']:<10}"
        )


def print_by_team(entries: list[dict], title: str) -> None:
    print(f"\n{'=' * 108}")
    print(f"{title}  ({len(entries)} teams)")
    print("=" * 108)
    print(f"{'Team Name':<32}{'Nickname':<17}{'City':<19}{'Country':<20}{'Logo Types':<20}")
    print("-" * 108)
    for entry in entries:
        print(
            f"{entry['Team Name'][:31]:<32}{entry['Nickname'][:16]:<17}"
            f"{entry['City'][:18]:<19}{entry['Country'][:19]:<20}{entry['Logo Types'][:19]:<20}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Inventory static/logos as a table.")
    parser.add_argument("--folder", choices=FOLDERS, help="Only this folder")
    parser.add_argument("--by-team", action="store_true", help="One row per team, not per file")
    parser.add_argument("--csv", metavar="PATH", help="Write per-file rows to CSV")
    parser.add_argument("--json", metavar="PATH", help="Write the full report to JSON")
    parser.add_argument("--quiet", action="store_true", help="Summary only")
    args = parser.parse_args()

    gazetteer = load_gazetteer()
    folders = [args.folder] if args.folder else list(FOLDERS)

    all_rows: list[dict] = []
    for folder in folders:
        all_rows.extend(build_rows(folder, gazetteer))

    if not args.quiet:
        for folder in folders:
            rows = [r for r in all_rows if r["Folder"] == folder]
            if args.by_team:
                print_by_team(group_by_entity(rows), folder.upper())
            else:
                print_table(rows, folder.upper())

    # ------------------------------------------------------------- summary
    print(f"\n{'=' * 108}")
    print("SUMMARY")
    print("=" * 108)
    for folder in folders:
        rows = [r for r in all_rows if r["Folder"] == folder]
        entities = group_by_entity(rows)
        seeded = sum(1 for r in rows if r["Source"] == "seeded")
        by_type: dict[str, int] = defaultdict(int)
        for row in rows:
            by_type[row["Logo Type"]] += 1
        types = "  ".join(f"{k}={v}" for k, v in sorted(by_type.items(), key=lambda kv: -kv[1]))
        print(
            f"{folder:<13}{len(rows):>4} files  {len(entities):>4} entities  "
            f"seeded {seeded:>3}  |  {types}"
        )

    if "teams" in folders:
        team_rows = [r for r in all_rows if r["Folder"] == "teams"]
        entities = group_by_entity(team_rows)

        no_country = [e for e in entities if not e["Country"]]
        print(f"\nteams whose country could not be resolved: {len(no_country)}")
        for entry in no_country:
            print(f"  {entry['Team Name']}")

        print("\ncountries represented:")
        by_country: dict[str, int] = defaultdict(int)
        for entry in entities:
            by_country[entry["Country"] or "(unknown)"] += 1
        ranked = sorted(by_country.items(), key=lambda kv: (-kv[1], kv[0]))
        for country, count in ranked[:15]:
            print(f"  {country:<28}{count:>3} teams")
        print(f"  ... {len(ranked)} countries total")

        seeded_names = {
            norm(f"{t['name']} {t['nick_name']}") for t in seeded_teams()
        }
        covered = {norm(r["Team Name"]) for r in team_rows if r["Source"] == "seeded"}
        missing = seeded_names - covered
        print(f"\nseeded teams (80 total) with NO logo file: {len(missing)}")

        extra = len([e for e in entities if e["Source"] == "filename"])
        print(f"teams in the folder that are NOT seeded: {extra}")

        counts: dict[int, int] = defaultdict(int)
        for entry in entities:
            counts[entry["files"]] += 1
        print("\nlogo files per team:")
        for n in sorted(counts):
            print(f"  {n} file(s): {counts[n]:>3} teams")

    if args.csv:
        out = Path(args.csv)
        with out.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=[
                    "Team Name", "Nickname", "City", "Country", "Logo Type",
                    "Colors", "Folder", "File", "Source", "League",
                ],
            )
            writer.writeheader()
            writer.writerows(all_rows)
        print(f"\nWrote {len(all_rows)} rows to {out}")

    if args.json:
        payload = {
            "files": all_rows,
            "byTeam": {f: group_by_entity([r for r in all_rows if r["Folder"] == f]) for f in folders},
        }
        Path(args.json).write_text(json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote JSON report to {args.json}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
