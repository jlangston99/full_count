"""
FILE GUIDE — yearly report (SIM-342 / SIM-394 v2)
================================================
Builds the season-end yearbook report from almanacs, history, BQ, franchise
events, and tournament finishes. Template sections A–F (cover, leagues,
tournaments/GAC, madlib storylines, national strip, CSV appendix). Persists a
YearlyReport JSON row; GET can backfill when missing.

SIM-394 (Option B): hierarchical club-history sections, entity logos threaded
into cover/chapters/standings/podium, richer madlib insight slots.
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.awards import list_season_awards
from backend.franchise_events import EVENT_EXPANSION, EVENT_REALIGNMENT, list_franchise_events
from backend.logo_utils import resolve_logo_variants
from backend.models import (
    League,
    LeagueDivision,
    LeagueSeasonAlmanac,
    LeagueSubLeague,
    Nation,
    NationSeasonSummary,
    Team,
    TeamSeasonHistory,
    Tournament,
    TournamentAlmanac,
    TournamentEntry,
    TournamentStage,
    WorldMeta,
    YearlyReport,
)
from backend.nation_profile import national_team_id_for_nation
from backend.team_profile import _tournament_category
from backend.team_scope import club_team_clause, is_national_team
from backend.tournament_history import (
    placement_rank,
    tournament_result_stage_number,
    tournament_team_result_label,
)
from backend.yearbook import get_yearbook

_STORYLINE_LIMIT = 36
_GROWER_LIMIT = 16
_NATION_SUMMARY_LIMIT = 16
_HISTORY_YEARS = 8
# Nation panel: winners + BQ movers (no per-nation briefs); logos + standings colors on timeline.


def _history_year_window(season: int) -> list[int]:
    """Trailing year columns for club/nation grids — never before world epoch.

    Padding `season - 7 .. season` before epoch (e.g. 1993–1999 for 2000) leaves a
    wall of empty dashes; on narrow layouts the only filled year scrolls off-screen
    and the grid looks like empty standings (SIM-423 UAT).
    """
    from backend.sim_clock import EPOCH_YEAR

    start = max(int(EPOCH_YEAR), int(season) - _HISTORY_YEARS + 1)
    if start > int(season):
        return [int(season)]
    return list(range(start, int(season) + 1))


_TEMPLATE_VERSION = "SIM-532-v1"


def _league_first_years(db: Session) -> dict[int, int]:
    """Earliest season a league should show club achievement codes (SIM-532).

    Floors, in priority order per league:
      1. Min authored club ``debut_season`` for clubs currently in the league
      2. Min archived season with actual games (wins+losses > 0)
      3. Min ``LeagueSeasonAlmanac`` season
      4. Min any ``TeamSeasonHistory`` season for that league_id

    Always clamped to world epoch so pre-epoch pads cannot become a first year.
    """
    from backend.sim_clock import EPOCH_YEAR

    debut_floors: dict[int, int] = {}
    for team in db.scalars(select(Team).where(club_team_clause())).all():
        if team.league_id is None or team.debut_season is None:
            continue
        lid = int(team.league_id)
        debut = int(team.debut_season)
        prev = debut_floors.get(lid)
        debut_floors[lid] = debut if prev is None else min(prev, debut)

    played_floors: dict[int, int] = {}
    any_hist_floors: dict[int, int] = {}
    history_rows = db.scalars(
        select(TeamSeasonHistory).where(
            TeamSeasonHistory.league_id.is_not(None),
            TeamSeasonHistory.season >= EPOCH_YEAR,
        )
    ).all()
    for row in history_rows:
        lid = int(row.league_id)
        season = int(row.season)
        prev_any = any_hist_floors.get(lid)
        any_hist_floors[lid] = season if prev_any is None else min(prev_any, season)
        if int(row.wins or 0) + int(row.losses or 0) > 0:
            prev_played = played_floors.get(lid)
            played_floors[lid] = season if prev_played is None else min(prev_played, season)

    almanac_floors: dict[int, int] = {}
    for row in db.scalars(
        select(LeagueSeasonAlmanac).where(LeagueSeasonAlmanac.season >= EPOCH_YEAR)
    ).all():
        lid = int(row.league_id)
        season = int(row.season)
        prev = almanac_floors.get(lid)
        almanac_floors[lid] = season if prev is None else min(prev, season)

    league_ids = set(debut_floors) | set(played_floors) | set(almanac_floors) | set(any_hist_floors)
    result: dict[int, int] = {}
    for lid in league_ids:
        if lid in debut_floors:
            floor = debut_floors[lid]
        elif lid in played_floors:
            floor = played_floors[lid]
        elif lid in almanac_floors:
            floor = almanac_floors[lid]
        else:
            floor = any_hist_floors[lid]
        result[lid] = max(int(EPOCH_YEAR), int(floor))
    return result


def _repair_inaugural_league_stamps(db: Session, first_years: dict[int, int] | None = None) -> int:
    """Fix TeamSeasonHistory / league playoff stamps before a league's first year (SIM-532).

    Phantom pre-first-year archive rows (often 0-0 with standings) and playoff editions
    stamped at first_year−1 create achievement codes in the year before a league debuts.
    Retarget a lone inaugural off-by-one onto the first year when that slot is empty;
    otherwise drop the pre-first-year row / incomplete tournament.
    """
    floors = first_years if first_years is not None else _league_first_years(db)
    if not floors:
        return 0

    changed = 0
    history_rows = list(
        db.scalars(
            select(TeamSeasonHistory).where(TeamSeasonHistory.league_id.in_(list(floors)))
        ).all()
    )
    existing_keys = {(int(row.team_id), int(row.season)) for row in history_rows}

    def _is_phantom_record(row: TeamSeasonHistory) -> bool:
        return int(row.wins or 0) + int(row.losses or 0) <= 0

    for row in history_rows:
        lid = int(row.league_id) if row.league_id is not None else None
        if lid is None:
            continue
        first = floors.get(lid)
        if first is None or int(row.season) >= first:
            continue
        season = int(row.season)
        key_at_first = (int(row.team_id), first)
        # Classic inaugural off-by-one: stamp landed on Y−1 with no real Y row yet.
        if season == first - 1 and key_at_first not in existing_keys:
            existing_keys.discard((int(row.team_id), season))
            row.season = first
            existing_keys.add(key_at_first)
            changed += 1
            continue
        # Drop empty phantom archives only — keep any real W-L history intact.
        if not _is_phantom_record(row):
            continue
        db.delete(row)
        existing_keys.discard((int(row.team_id), season))
        changed += 1

    # Club debut floor: retarget Y−1 / drop 0-0 pre-debut phantoms.
    for team in db.scalars(
        select(Team).where(club_team_clause(), Team.debut_season.is_not(None))
    ).all():
        debut = int(team.debut_season)
        for row in db.scalars(
            select(TeamSeasonHistory).where(
                TeamSeasonHistory.team_id == team.id,
                TeamSeasonHistory.season < debut,
            )
        ).all():
            season = int(row.season)
            key_at_debut = (int(team.id), debut)
            if season == debut - 1 and key_at_debut not in existing_keys:
                existing_keys.discard((int(team.id), season))
                row.season = debut
                if team.league_id is not None:
                    row.league_id = team.league_id
                existing_keys.add(key_at_debut)
                changed += 1
            elif _is_phantom_record(row):
                db.delete(row)
                existing_keys.discard((int(team.id), season))
                changed += 1

    playoff_types = ("postseason", "postseason_i")
    tournaments = list(
        db.scalars(
            select(Tournament).where(
                Tournament.league_id.in_(list(floors)),
                Tournament.type.in_(playoff_types),
            )
        ).all()
    )
    seasons_by_league: dict[int, set[int]] = defaultdict(set)
    for tournament in tournaments:
        if tournament.league_id is not None:
            seasons_by_league[int(tournament.league_id)].add(int(tournament.season))

    for tournament in tournaments:
        lid = int(tournament.league_id) if tournament.league_id is not None else None
        if lid is None:
            continue
        first = floors.get(lid)
        if first is None or int(tournament.season) >= first:
            continue
        season = int(tournament.season)
        league_seasons = seasons_by_league[lid]
        if season == first - 1 and first not in league_seasons:
            tournament.season = first
            league_seasons.discard(season)
            league_seasons.add(first)
            changed += 1
            continue
        # Drop incomplete phantom editions; leave completed history alone but codes
        # still suppress via _club_year_codes before the league floor.
        if (tournament.status or "").lower() not in {"complete", "completed"}:
            db.delete(tournament)
            league_seasons.discard(season)
            changed += 1

    if changed:
        db.flush()
    return changed

_DIVISION_PALETTE = (
    "#1d4ed8",
    "#b45309",
    "#047857",
    "#7c3aed",
    "#be123c",
    "#0f766e",
    "#a16207",
    "#4338ca",
)


def _parse_hex_rgb(value: str | None) -> tuple[int, int, int] | None:
    """Parse #RRGGBB (or RRGGBB) into an RGB triple."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.startswith("#"):
        text = text[1:]
    if len(text) != 6:
        return None
    try:
        return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
    except ValueError:
        return None


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    r, g, b = (max(0, min(255, int(channel))) for channel in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def _lerp_rgb(
    start: tuple[int, int, int], end: tuple[int, int, int], t: float
) -> tuple[int, int, int]:
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(start, end))  # type: ignore[return-value]


def _rgb_to_hsl(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    r, g, b = (channel / 255.0 for channel in rgb)
    max_c = max(r, g, b)
    min_c = min(r, g, b)
    lightness = (max_c + min_c) / 2.0
    if max_c == min_c:
        return 0.0, 0.0, lightness
    delta = max_c - min_c
    saturation = delta / (2.0 - max_c - min_c) if lightness > 0.5 else delta / (max_c + min_c)
    if max_c == r:
        hue = ((g - b) / delta) + (6.0 if g < b else 0.0)
    elif max_c == g:
        hue = ((b - r) / delta) + 2.0
    else:
        hue = ((r - g) / delta) + 4.0
    return hue / 6.0, saturation, lightness


def _hsl_to_rgb(h: float, s: float, lightness: float) -> tuple[int, int, int]:
    def hue_to_channel(p: float, q: float, t: float) -> float:
        if t < 0:
            t += 1
        if t > 1:
            t -= 1
        if t < 1 / 6:
            return p + (q - p) * 6 * t
        if t < 1 / 2:
            return q
        if t < 2 / 3:
            return p + (q - p) * (2 / 3 - t) * 6
        return p

    if s == 0:
        gray = int(round(lightness * 255))
        return gray, gray, gray
    q = lightness * (1 + s) if lightness < 0.5 else lightness + s - lightness * s
    p = 2 * lightness - q
    r = hue_to_channel(p, q, h + 1 / 3)
    g = hue_to_channel(p, q, h)
    b = hue_to_channel(p, q, h - 1 / 3)
    return int(round(r * 255)), int(round(g * 255)), int(round(b * 255))


def _nudge_lightness(rgb: tuple[int, int, int], delta: float) -> tuple[int, int, int]:
    """Shift HSL lightness, clamped so accents stay readable on paper/dark yearbook UI."""
    h, s, lightness = _rgb_to_hsl(rgb)
    nudged = max(0.18, min(0.62, lightness + delta))
    return _hsl_to_rgb(h, s, nudged)


def division_accent_colors(
    primary: str | None, secondary: str | None, n: int
) -> list[str]:
    """Derive N distinct accents from a league primary/secondary brand pair.

    Returns an empty list when primary is unusable so callers can fall back to
    the global palette. Stable order: index 0 is closest to primary.
    """
    if n <= 0:
        return []
    primary_rgb = _parse_hex_rgb(primary)
    if primary_rgb is None:
        return []
    secondary_rgb = _parse_hex_rgb(secondary) or primary_rgb
    if n == 1:
        return [_rgb_to_hex(_nudge_lightness(primary_rgb, 0.0))]

    accents: list[str] = []
    for index in range(n):
        t = index / (n - 1)
        mixed = _lerp_rgb(primary_rgb, secondary_rgb, t)
        # Spread lightness so near-identical brand pairs still distinguish divisions.
        lightness_delta = (0.5 - t) * 0.28
        accents.append(_rgb_to_hex(_nudge_lightness(mixed, lightness_delta)))
    return accents


def _plural(n: int) -> str:
    return "" if n == 1 else "s"


def _mark_persist(db: Session) -> None:
    db.info["pending_yearly_report_backfill"] = True


def _empty_logos() -> dict[str, Any]:
    return {"logo_path": None, "logo_paths": {}, "logo_missing": True}


def _logos_for(folder: str, name: str | None, nick: str | None = None, stored_path: str | None = None) -> dict[str, Any]:
    """Resolve on-disk logo variants for a named entity (teams/leagues/tournaments/nations)."""
    if not name:
        return _empty_logos()
    variants = resolve_logo_variants(folder, name, nick)
    main = variants.get("main") or stored_path
    return {
        "logo_path": main,
        "logo_paths": variants,
        "logo_missing": not bool(variants or stored_path),
    }


def _team_logos(team: Team | None) -> dict[str, Any]:
    if team is None:
        return _empty_logos()
    folder = "nations" if is_national_team(team) else "teams"
    nick = team.abbreviation if folder == "nations" else team.nick_name
    return _logos_for(folder, team.name, nick, team.logo_path)


def _league_logos(league: League | None) -> dict[str, Any]:
    if league is None:
        return _empty_logos()
    return _logos_for("leagues", league.name, league.abbreviation, league.logo_path)


def _tournament_logos(tournament: Tournament | None) -> dict[str, Any]:
    if tournament is None:
        return _empty_logos()
    return _logos_for("tournaments", tournament.name, tournament.abbreviation, tournament.logo_path)


def _nation_logos(nation: Nation | None) -> dict[str, Any]:
    if nation is None:
        return _empty_logos()
    return _logos_for("nations", nation.name, nation.abbreviation)


def _attach_logos(target: dict[str, Any], logos: dict[str, Any]) -> dict[str, Any]:
    target.update(
        {
            "logo_path": logos.get("logo_path"),
            "logo_paths": logos.get("logo_paths") or {},
            "logo_missing": bool(logos.get("logo_missing", True)),
        }
    )
    return target


def _team_label(team: dict | Team | None) -> str | None:
    if team is None:
        return None
    if isinstance(team, Team):
        return f"{team.name} {team.nick_name}".strip() or team.abbreviation
    name = f"{team.get('name') or ''} {team.get('nick_name') or ''}".strip()
    return name or team.get("abbreviation") or team.get("team_name")


def _team_id_from(row: dict | Team | None) -> int | None:
    if row is None:
        return None
    if isinstance(row, Team):
        return row.id
    value = row.get("id") if isinstance(row, dict) else None
    if value is None and isinstance(row, dict):
        value = row.get("team_id")
    return int(value) if value is not None else None


def _ordinal(n: int) -> str:
    if 10 <= (n % 100) <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _world_name(db: Session) -> str:
    meta = db.get(WorldMeta, 1)
    return (meta.name if meta and meta.name else None) or "Worldwide Federation"


def _win_pct(wins: int | None, losses: int | None) -> float:
    w = int(wins or 0)
    l = int(losses or 0)
    return round(w / max(w + l, 1), 3)


def _record_sort_key(row: dict) -> tuple:
    """Best-first ordering for archived standings rows.

    SIM-478: yearly report chapters must rank by the season record — wins,
    then losses, then win% — not by an archived ``final_standing`` that may be
    division-scoped, stale, or simply written in a different order.
    """
    wins = int(row.get("wins") or 0)
    losses = int(row.get("losses") or 0)
    pct = row.get("win_pct")
    if pct is None:
        pct = _win_pct(wins, losses)
    return (-wins, losses, -float(pct or 0.0), _team_label(row) or "", int(row.get("id") or row.get("team_id") or 0))


def _standings_snapshot(standings: list[dict], *, playoff_spots: int = 4) -> list[dict]:
    """Playoff teams plus anyone over .500 or within 5 GB of the last playoff spot.

    Rows are sorted by record and numbered consecutively 1..N.  The archived
    ``final_standing`` is only retained as a fallback detail; it must never
    control the order or produce missing/duplicated rank numbers in the report.
    """
    if not standings:
        return []
    ordered = sorted(standings, key=_record_sort_key)
    playoff_cut = ordered[:playoff_spots]
    cutoff = playoff_cut[-1] if playoff_cut else None
    cutoff_wins = int((cutoff or {}).get("wins") or 0)
    cutoff_losses = int((cutoff or {}).get("losses") or 0)

    def games_behind(row: dict) -> float:
        return ((cutoff_wins - int(row.get("wins") or 0)) + (int(row.get("losses") or 0) - cutoff_losses)) / 2.0

    kept: list[dict] = []
    seen: set[int] = set()
    for index, row in enumerate(ordered):
        team_id = row.get("id") or row.get("team_id")
        pct = row.get("win_pct")
        if pct is None:
            pct = _win_pct(row.get("wins"), row.get("losses"))
        include = False
        if index < playoff_spots:
            include = True
        elif pct >= 0.500:
            include = True
        elif cutoff is not None and games_behind(row) <= 5.0:
            include = True
        if not include:
            continue
        key = int(team_id) if team_id is not None else id(row)
        if key in seen:
            continue
        seen.add(key)
        entry = {
            "team_id": team_id,
            "team_name": _team_label(row),
            "abbreviation": row.get("abbreviation"),
            "wins": row.get("wins"),
            "losses": row.get("losses"),
            "win_pct": pct,
            # Number listed rows consecutively 1..N, independent of archive.
            "final_standing": len(kept) + 1,
            "division_name": row.get("division_name"),
            "subleague_name": row.get("subleague_name"),
            "movement": row.get("movement"),
            "logo_path": row.get("logo_path"),
            "logo_paths": row.get("logo_paths") or {},
            "logo_missing": row.get("logo_missing", True),
        }
        kept.append(entry)
    return kept


_DEFAULT_WILDCARD_SPOTS = 2
_DEFAULT_PLAYOFF_FIELD = 4


def _standing_sort_key(row: dict) -> tuple:
    """Best-first order by record (SIM-478), independent of archived standing."""
    return _record_sort_key(row)


def _is_better_division_row(candidate: dict, current: dict) -> bool:
    """True when candidate should replace current as division leader.

    Compare by record first; archived ``final_standing`` is only a last-resort
    tiebreak so a bad division-level standing cannot crown a worse team.
    """
    cand_key = _record_sort_key(candidate)
    cur_key = _record_sort_key(current)
    if cand_key < cur_key:
        return True
    if cand_key > cur_key:
        return False
    standing = candidate.get("final_standing")
    cur_standing = current.get("final_standing")
    if standing is None:
        return False
    if cur_standing is None:
        return True
    return int(standing) < int(cur_standing)


def _resolve_division_label(db: Session | None, row: dict, *, label_cache: dict[int, str]) -> str:
    """Prefer standings names; fall back to division_id → DB name (Option B)."""
    named = row.get("division_name") or row.get("subleague_name")
    if named:
        return str(named)
    div_id = row.get("division_id")
    if div_id is None:
        return "League"
    try:
        key = int(div_id)
    except (TypeError, ValueError):
        return "League"
    if key in label_cache:
        return label_cache[key]
    label = f"Division {key}"
    if db is not None:
        division = db.get(LeagueDivision, key)
        if division is not None and division.name:
            label = division.name
    label_cache[key] = label
    return label


def _division_group_key(row: dict) -> tuple:
    """Group by name when present; otherwise by division_id so buckets don't collapse to League."""
    named = row.get("division_name") or row.get("subleague_name")
    if named:
        return ("name", str(named))
    div_id = row.get("division_id")
    if div_id is not None:
        try:
            return ("id", int(div_id))
        except (TypeError, ValueError):
            pass
    return ("name", "League")


def _division_leaders(standings: list[dict], *, db: Session | None = None) -> list[dict]:
    by_div: dict[tuple, dict] = {}
    for row in standings:
        key = _division_group_key(row)
        current = by_div.get(key)
        if current is None or _is_better_division_row(row, current):
            by_div[key] = row
    label_cache: dict[int, str] = {}
    leaders = []
    for key, row in by_div.items():
        if key[0] == "name":
            label = str(key[1])
        else:
            label = _resolve_division_label(db, row, label_cache=label_cache)
        leaders.append(
            {
                "division": label,
                "team_id": row.get("id") or row.get("team_id"),
                "team_name": _team_label(row),
                "wins": row.get("wins"),
                "losses": row.get("losses"),
            }
        )
    leaders.sort(key=lambda item: (item.get("division") or "", item.get("team_name") or ""))
    return leaders


def _entry_config_selection_counts(entry_config: dict | None) -> tuple[int, int] | None:
    """Return (wildcard spots, total playoff field) from entry_config rules.

    League postseason entry config is the source of truth for how many clubs
    qualify.  Returns ``None`` when the tournament has no usable rules, letting
    the caller keep legacy defaults rather than inventing a field.
    """
    rules = (entry_config or {}).get("rules")
    if not isinstance(rules, list) or not rules:
        return None
    wildcard_spots = 0
    field = 0
    recognized = False
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        selection = rule.get("selection", "top_n")
        if selection not in {"top_n", "wildcard"}:
            continue
        try:
            spots = max(0, int(rule.get("spots", 1)))
        except (TypeError, ValueError):
            continue
        recognized = True
        field += spots
        if selection == "wildcard":
            wildcard_spots += spots
    if not recognized:
        return None
    return wildcard_spots, field


def _wildcard_teams(
    standings: list[dict],
    leaders: list[dict],
    *,
    champion_team_id: Any = None,
    wildcard_spots: int = _DEFAULT_WILDCARD_SPOTS,
    playoff_field: int = _DEFAULT_PLAYOFF_FIELD,
) -> list[dict]:
    """Playoff-qualified non-division-winners, ordered by record.

    SIM-478: the playoff field is division winners plus the next-best clubs by
    record.  Archived ``final_standing`` is division-scoped in older almanacs
    (and can be stale/wrong), so wildcard eligibility must not be gated on it.
    Division leaders and the league champion are never wildcards.
    """
    leader_ids = {
        int(tid)
        for tid in (leader.get("team_id") for leader in leaders)
        if tid is not None
    }
    champ_id = int(champion_team_id) if champion_team_id is not None else None
    ordered = sorted(standings, key=_standing_sort_key)
    # A standard field is ``playoff_field`` clubs total: winners first, then
    # wildcard spots from the remaining best records.
    wildcard_slots = min(
        max(0, int(wildcard_spots)),
        max(0, int(playoff_field) - len(leader_ids)),
    )
    if wildcard_slots <= 0:
        return []

    # Select the actual wildcard qualifiers first, then remove a playoff
    # champion from the *label* list.  Removing the champion before slicing
    # would promote a non-qualifier into the wildcards.
    qualifiers: list[dict] = []
    for row in ordered:
        team_id = row.get("id") or row.get("team_id")
        if team_id is None:
            continue
        try:
            tid = int(team_id)
        except (TypeError, ValueError):
            continue
        if tid in leader_ids:
            continue
        qualifiers.append(row)
        if len(qualifiers) >= wildcard_slots:
            break

    wildcards: list[dict] = []
    for row in qualifiers:
        tid = int(row.get("id") or row.get("team_id"))
        if champ_id is not None and tid == champ_id:
            continue
        wildcards.append(
            {
                "team_id": tid,
                "team_name": _team_label(row),
                "abbreviation": row.get("abbreviation"),
                "wins": row.get("wins"),
                "losses": row.get("losses"),
                "win_pct": row.get("win_pct"),
                "final_standing": row.get("final_standing"),
                "division_name": row.get("division_name"),
                "subleague_name": row.get("subleague_name"),
                "movement": row.get("movement"),
                "logo_path": row.get("logo_path"),
                "logo_paths": row.get("logo_paths") or {},
                "logo_missing": row.get("logo_missing", True),
            }
        )
    return wildcards


def _leaders_regular_season_text(leaders: list[dict], wildcards: list[dict]) -> str | None:
    """Join every division leader (not only [0]) plus wildcards for madlib / regular_season."""
    if not leaders:
        return None
    led = "; ".join(
        f"{item.get('team_name')} ({item.get('wins')}-{item.get('losses')}) led {item.get('division')}"
        for item in leaders
        if item.get("team_name")
    )
    if not led:
        return None
    text = f"Regular season: {led}"
    names = ", ".join(item.get("team_name") or "" for item in wildcards if item.get("team_name"))
    if names:
        text += f"; wildcards: {names}"
    return text + "."


def _league_chapter_madlib(
    *,
    champ_name: str | None,
    opponent: str | None,
    leaders: list[dict],
    wildcards: list[dict],
    playoff_champion: str | None = None,
) -> str:
    """Build league madlib. Only claim 'defeated X' when chapter champ also won the playoffs."""
    parts = [f"Champion: {champ_name or 'Unknown'}"]
    # Avoid "Seals (defeated Seals…)" when RS #1 lost the final / is listed as runner-up.
    if (
        opponent
        and champ_name
        and opponent != champ_name
        and (playoff_champion is None or playoff_champion == champ_name)
    ):
        parts[0] += f" (defeated {opponent} in the final)"
    regular = _leaders_regular_season_text(leaders, wildcards)
    if regular:
        # Madlib historically used ". Regular season: …" after the champion clause.
        parts.append(regular)
    return ". ".join(parts) if regular else (parts[0] + ".")


def _league_playoff_path(db: Session, *, league_id: int, season: int) -> dict | None:
    playoff = db.scalar(
        select(Tournament)
        .where(
            and_(
                Tournament.season == season,
                Tournament.league_id == league_id,
                Tournament.type.in_(("postseason_i", "postseason", "playoffs")),
            )
        )
        .order_by(Tournament.id.desc())
    )
    if playoff is None:
        return None
    almanac = db.scalar(select(TournamentAlmanac).where(TournamentAlmanac.tournament_id == playoff.id))
    payload = almanac.payload if almanac and isinstance(almanac.payload, dict) else {}
    champion = payload.get("champion") if isinstance(payload.get("champion"), dict) else None
    top_four = payload.get("top_four") if isinstance(payload.get("top_four"), list) else []
    runner_up = None
    for item in top_four:
        if isinstance(item, dict) and item.get("place") == 2:
            runner_up = item
            break
    return {
        "tournament_id": playoff.id,
        "tournament_name": playoff.name,
        "champion": _team_label(champion) if champion else None,
        "champion_team_id": champion.get("id") if champion else None,
        "runner_up": _team_label(runner_up) if runner_up else None,
        "runner_up_team_id": runner_up.get("id") if runner_up else None,
        "top_four": [
            {
                "place": item.get("place"),
                "team_id": item.get("id"),
                "team_name": _team_label(item),
            }
            for item in top_four
            if isinstance(item, dict)
        ],
        "almanac_path": f"/almanac/tournament/{playoff.id}",
        "path_text": _fill(
            "[Seed 1] beat [X] → … → title",
            champion=_team_label(champion),
            runner_up=_team_label(runner_up),
        )
        if champion
        else None,
    }


def _fill(template: str, **slots: Any) -> str:
    text = template
    for key, value in slots.items():
        token = f"[{key.upper()}]" if key.isupper() else f"[{key}]"
        # Support both [TEAM] style from the ticket and named kwargs.
        text = text.replace(f"[{key}]", "" if value is None else str(value))
        text = text.replace(token, "" if value is None else str(value))
    return text


def _enrich_standings_logos(db: Session, standings: list[dict]) -> list[dict]:
    """Attach team logo fields onto almanac standings rows when the club still exists."""
    team_ids = [
        int(tid)
        for tid in (_team_id_from(row) for row in standings)
        if tid is not None
    ]
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    enriched: list[dict] = []
    for row in standings:
        copy = dict(row)
        team = teams.get(_team_id_from(row) or -1)
        if team is not None:
            _attach_logos(copy, _team_logos(team))
            copy.setdefault("abbreviation", team.abbreviation)
        else:
            _attach_logos(copy, _empty_logos())
        enriched.append(copy)
    return enriched


def _league_chapters(db: Session, season: int) -> list[dict]:
    rows = list(db.scalars(select(LeagueSeasonAlmanac).where(LeagueSeasonAlmanac.season == season)).all())
    leagues = {
        league.id: league
        for league in db.scalars(
            select(League).where(League.id.in_([row.league_id for row in rows]))
        ).all()
    } if rows else {}
    chapters: list[dict] = []
    for row in rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        standings = _enrich_standings_logos(
            db, payload.get("standings") if isinstance(payload.get("standings"), list) else []
        )
        champion = payload.get("champion") if isinstance(payload.get("champion"), dict) else None
        if champion:
            champ_team = db.get(Team, champion.get("id")) if champion.get("id") else None
            champion = {**champion, **_team_logos(champ_team)}
        leaders = _division_leaders(standings, db=db)
        for leader in leaders:
            team = db.get(Team, leader.get("team_id")) if leader.get("team_id") else None
            _attach_logos(leader, _team_logos(team))
        playoff = _league_playoff_path(db, league_id=row.league_id, season=season)
        # SIM-478: exclude the actual playoff champion from wildcard labels.  The
        # almanac's ``champion`` is regular-season table #1, which is not
        # necessarily the team that won the bracket.
        playoff_champ_id = (playoff or {}).get("champion_team_id")
        playoff_tournament = db.get(Tournament, playoff.get("tournament_id")) if playoff else None
        entry_counts = _entry_config_selection_counts(
            playoff_tournament.entry_config if playoff_tournament else None
        )
        wildcards = _wildcard_teams(
            standings,
            leaders,
            champion_team_id=playoff_champ_id if playoff_champ_id is not None else (champion or {}).get("id"),
            **(
                {"wildcard_spots": entry_counts[0], "playoff_field": entry_counts[1]}
                if entry_counts is not None
                else {}
            ),
        )
        for item in wildcards:
            team = db.get(Team, item.get("team_id")) if item.get("team_id") else None
            _attach_logos(item, _team_logos(team))
        if playoff:
            for key in ("champion_team_id", "runner_up_team_id"):
                tid = playoff.get(key)
                if tid:
                    playoff[f"{key.replace('_team_id', '')}_logos"] = _team_logos(db.get(Team, tid))
            for item in playoff.get("top_four") or []:
                tid = item.get("team_id")
                if tid:
                    _attach_logos(item, _team_logos(db.get(Team, tid)))
        # League almanac "champion" is the regular-season table #1, not the playoff winner.
        # When a playoff almanac exists, the chapter champion must be the bracket winner so
        # madlib / podium / cover agree (SIM-423 UAT: "Champion: Seals" vs podium #1 Maroons).
        if playoff_champ_id is not None and (
            champion is None or int(champion.get("id") or -1) != int(playoff_champ_id)
        ):
            standing_row = next(
                (
                    item
                    for item in standings
                    if _team_id_from(item) is not None and int(_team_id_from(item)) == int(playoff_champ_id)
                ),
                None,
            )
            champ_team = db.get(Team, int(playoff_champ_id))
            if standing_row is not None or champ_team is not None:
                base = dict(standing_row or {})
                base.setdefault("id", int(playoff_champ_id))
                if champ_team is not None:
                    base.setdefault("name", champ_team.name)
                    base.setdefault("nick_name", champ_team.nick_name)
                champion = {**base, **_team_logos(champ_team)}
        champ_name = _team_label(champion)
        opponent = (playoff or {}).get("runner_up")
        playoff_champion = (playoff or {}).get("champion")
        series = None
        if playoff and playoff.get("champion"):
            series = f"{playoff['champion']} over {playoff.get('runner_up') or 'the field'}"
        league = leagues.get(row.league_id)
        league_logos = _league_logos(league)
        detail_bits = []
        if leaders:
            detail_bits.append(
                "Division leaders: "
                + "; ".join(
                    f"{item.get('team_name')} ({item.get('wins')}-{item.get('losses')}) — {item.get('division')}"
                    for item in leaders
                    if item.get("team_name")
                )
            )
        if wildcards:
            detail_bits.append(
                "Wildcards: " + ", ".join(item["team_name"] for item in wildcards if item.get("team_name"))
            )
        if playoff and playoff.get("top_four"):
            detail_bits.append(
                "Playoff podium: "
                + " → ".join(
                    f"#{item.get('place')} {item.get('team_name')}"
                    for item in playoff["top_four"]
                    if item and item.get("team_name")
                )
            )
        chapter = {
            "league_id": row.league_id,
            "league_name": payload.get("league_name") or (league.name if league else None),
            "league_abbreviation": payload.get("league_abbreviation")
            or (league.abbreviation if league else None),
            "season": season,
            **league_logos,
            "champion": {
                "team_id": (champion or {}).get("id"),
                "team_name": champ_name,
                "wins": (champion or {}).get("wins"),
                "losses": (champion or {}).get("losses"),
                "logo_path": (champion or {}).get("logo_path"),
                "logo_paths": (champion or {}).get("logo_paths") or {},
                "logo_missing": (champion or {}).get("logo_missing", True),
            }
            if champion
            else None,
            "division_leaders": leaders,
            "wildcards": wildcards,
            "standings_snapshot": _standings_snapshot(standings),
            "playoff_path": playoff,
            "details": detail_bits,
            "almanac_path": f"/almanac/league/{row.league_id}/{season}",
            "madlib": _league_chapter_madlib(
                champ_name=champ_name,
                opponent=opponent,
                leaders=leaders,
                wildcards=wildcards,
                playoff_champion=playoff_champion,
            ),
            "series_note": series,
        }
        chapters.append(chapter)
    chapters.sort(key=lambda item: (item.get("league_name") or "", item.get("league_id") or 0))
    return chapters


def _bracket_note(payload: dict) -> str | None:
    stages = payload.get("stages") if isinstance(payload.get("stages"), list) else []
    top_four = payload.get("top_four") if isinstance(payload.get("top_four"), list) else []
    if not top_four and not stages:
        return None
    champ = payload.get("champion") if isinstance(payload.get("champion"), dict) else None
    if champ:
        return f"{_team_label(champ)} reached the title; see stage archive for upsets."
    if stages:
        return f"{len(stages)} stage{_plural(len(stages))} archived for this edition."
    return None


def _tournament_chapters(db: Session, season: int) -> list[dict]:
    pairs = list(
        db.execute(
            select(TournamentAlmanac, Tournament)
            .join(Tournament, Tournament.id == TournamentAlmanac.tournament_id)
            .where(Tournament.season == season)
            .order_by(Tournament.type, Tournament.name)
        ).all()
    )
    chapters: list[dict] = []
    for almanac_row, tournament in pairs:
        payload = almanac_row.payload if isinstance(almanac_row.payload, dict) else {}
        champion = payload.get("champion") if isinstance(payload.get("champion"), dict) else None
        top_four = payload.get("top_four") if isinstance(payload.get("top_four"), list) else []
        # SIM-478: preserve every finisher row.  A single-elimination bracket has
        # two T-3 semifinalists, so keying rows only by place would collapse the
        # podium to three clubs; the same bug dropped a real 4th-place finisher.
        finishers: list[dict] = []
        seen_finishers: set[int] = set()
        by_place: dict[int, dict] = {}
        for item in top_four:
            if not isinstance(item, dict):
                continue
            try:
                place = int(item.get("place"))
            except (TypeError, ValueError):
                continue
            if place < 1:
                continue
            finishers.append(item)
            by_place.setdefault(place, item)
            team_id = item.get("id") or item.get("team_id")
            if team_id is not None:
                seen_finishers.add(int(team_id))
        if champion and 1 not in by_place:
            by_place[1] = champion
            finishers.insert(0, {**champion, "place": 1})
        if len(finishers) < 4:
            from backend.tournament_history import tournament_top_four

            for place, team, tied in tournament_top_four(db, tournament.id):
                if team is None or team.id in seen_finishers:
                    continue
                item = {
                    "id": team.id,
                    "name": team.name,
                    "nick_name": team.nick_name,
                    "place": place,
                    "tied": tied,
                }
                finishers.append(item)
                seen_finishers.add(team.id)
                by_place.setdefault(place, item)
                if len(finishers) >= 4:
                    break
        finishers = finishers[:4]
        runner_up = next((item for item in finishers if int(item.get("place") or 0) == 2), None)
        if champion is None:
            champion = next(
                (item for item in finishers if int(item.get("place") or 0) == 1),
                None,
            )
        stages = payload.get("stages") if isinstance(payload.get("stages"), list) else []
        group_winners: list[str] = []
        for stage in stages:
            if not isinstance(stage, dict):
                continue
            if stage.get("format") not in {"pool_play", "round_robin", "swiss"}:
                continue
            for group in stage.get("groups") or []:
                standings = group.get("standings") or []
                if standings and isinstance(standings[0], dict):
                    group_winners.append(_team_label(standings[0]) or "Group winner")
        def _podium_entry(item: dict | None) -> dict | None:
            if not item:
                return None
            place = int(item.get("place") or 0)
            team_id = item.get("id") or item.get("team_id")
            team = db.get(Team, team_id) if team_id else None
            entry = {
                "place": place,
                "team_id": team_id,
                "team_name": _team_label(item),
                "tied": bool(item.get("tied")),
            }
            return _attach_logos(entry, _team_logos(team))

        tourney_logos = _tournament_logos(tournament)
        champ_entry = (
            _attach_logos(
                {
                    "team_id": champion.get("id") if champion else None,
                    "team_name": _team_label(champion),
                },
                _team_logos(db.get(Team, champion.get("id")) if champion and champion.get("id") else None),
            )
            if champion
            else None
        )
        runner_entry = (
            _attach_logos(
                {
                    "team_id": runner_up.get("id") if runner_up else None,
                    "team_name": _team_label(runner_up),
                },
                _team_logos(db.get(Team, runner_up.get("id")) if runner_up and runner_up.get("id") else None),
            )
            if runner_up
            else None
        )
        chapters.append(
            {
                "tournament_id": tournament.id,
                "name": payload.get("name") or tournament.name,
                "abbreviation": payload.get("abbreviation") or tournament.abbreviation,
                "type": payload.get("type") or tournament.type,
                "category": _tournament_category(tournament),
                "season": season,
                **tourney_logos,
                "champion": champ_entry,
                "runner_up": runner_entry,
                "podium": [
                    entry
                    for entry in (_podium_entry(item) for item in finishers)
                    if entry
                ],
                "bracket_note": _bracket_note(payload),
                "stage_results": {
                    "group_winners": [name for name in group_winners if name],
                    "stage_count": len(stages),
                },
                "almanac_path": f"/almanac/tournament/{tournament.id}",
                "madlib": (
                    f"Final: {_team_label(champion)} over {_team_label(runner_up)}"
                    if champion and runner_up
                    else (f"Champion: {_team_label(champion)}" if champion else f"{tournament.name} archived.")
                ),
            }
        )
    return chapters


def _promo_releg_streaks(db: Session, season: int) -> list[dict]:
    history = list(
        db.scalars(
            select(TeamSeasonHistory)
            .where(TeamSeasonHistory.season <= season)
            .order_by(TeamSeasonHistory.team_id, TeamSeasonHistory.season.desc())
        ).all()
    )
    by_team: dict[int, list[TeamSeasonHistory]] = defaultdict(list)
    for row in history:
        by_team[row.team_id].append(row)

    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(list(by_team)))).all()
    } if by_team else {}
    storylines: list[dict] = []
    for team_id, rows in by_team.items():
        rows = sorted(rows, key=lambda item: item.season, reverse=True)
        if not rows or rows[0].season != season:
            continue
        movement = (rows[0].movement or "").lower()
        if movement not in {"promoted", "relegated"}:
            continue
        streak = 0
        for row in rows:
            if (row.movement or "").lower() != movement:
                break
            streak += 1
        if streak < 2:
            continue
        team = teams.get(team_id)
        label = _team_label(team) or f"Team {team_id}"
        kind = "promotions" if movement == "promoted" else "relegations"
        start_year = season - streak + 1
        storylines.append(
            {
                "kind": "STREAK",
                "template": "STREAK",
                "text": f"{label} earned {streak} straight {kind} ({start_year}–{season}).",
                "team_id": team_id,
                "n": streak,
                "movement": movement,
            }
        )
    storylines.sort(key=lambda item: (-item["n"], item.get("text") or ""))
    return storylines[:8]


def _multi_year_form_storylines(db: Session, season: int) -> list[dict]:
    """TITLE / FORM / DYNASTY / COLLAPSE madlibs from multi-year TeamSeasonHistory."""
    history = list(
        db.scalars(
            select(TeamSeasonHistory)
            .where(TeamSeasonHistory.season <= season, TeamSeasonHistory.season >= season - 7)
            .order_by(TeamSeasonHistory.team_id, TeamSeasonHistory.season.desc())
        ).all()
    )
    by_team: dict[int, list[TeamSeasonHistory]] = defaultdict(list)
    for row in history:
        by_team[row.team_id].append(row)
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(list(by_team)), club_team_clause())).all()
    } if by_team else {}

    # Division winners per season for dynasty detection
    div_winners: dict[tuple[int, int], int] = {}
    by_div_season: dict[tuple[int, int], list[TeamSeasonHistory]] = defaultdict(list)
    for row in history:
        if row.division_id is None or row.final_standing is None:
            continue
        by_div_season[(row.division_id, row.season)].append(row)
    for (division_id, yr), rows in by_div_season.items():
        best = min(rows, key=lambda item: (item.final_standing if item.final_standing is not None else 999, -item.wins))
        if best.final_standing is not None:
            div_winners[(best.team_id, yr)] = division_id

    storylines: list[dict] = []
    for team_id, rows in by_team.items():
        rows = sorted(rows, key=lambda item: item.season, reverse=True)
        if not rows or rows[0].season != season:
            continue
        team = teams.get(team_id)
        label = _team_label(team) or f"Team {team_id}"

        # TITLE: consecutive league table #1 finishes
        title_streak = 0
        for row in rows:
            if row.final_standing != 1:
                break
            title_streak += 1
        if title_streak >= 2:
            storylines.append(
                {
                    "kind": "TITLE",
                    "template": "TITLE",
                    "text": (
                        f"{label} finished 1st in the table for {title_streak} straight seasons "
                        f"({season - title_streak + 1}–{season})."
                    ),
                    "team_id": team_id,
                    "n": title_streak,
                }
            )

        # FORM: consecutive winning seasons
        form_streak = 0
        for row in rows:
            if int(row.wins or 0) <= int(row.losses or 0):
                break
            form_streak += 1
        if form_streak >= 3:
            storylines.append(
                {
                    "kind": "FORM",
                    "template": "FORM",
                    "text": (
                        f"{label} posted a winning record for {form_streak} consecutive seasons "
                        f"({season - form_streak + 1}–{season})."
                    ),
                    "team_id": team_id,
                    "n": form_streak,
                }
            )

        # DYNASTY: consecutive division titles
        dynasty = 0
        for row in rows:
            if (team_id, row.season) not in div_winners:
                break
            dynasty += 1
        if dynasty >= 3:
            storylines.append(
                {
                    "kind": "DYNASTY",
                    "template": "DYNASTY",
                    "text": (
                        f"{label} claimed {dynasty} straight division titles "
                        f"({season - dynasty + 1}–{season})."
                    ),
                    "team_id": team_id,
                    "n": dynasty,
                }
            )

        # COLLAPSE: win% drop of 0.150+ year over year
        if len(rows) >= 2 and rows[1].season == season - 1:
            now, prior = rows[0], rows[1]
            now_pct = _win_pct(now.wins, now.losses)
            prior_pct = _win_pct(prior.wins, prior.losses)
            drop = prior_pct - now_pct
            if drop >= 0.150:
                storylines.append(
                    {
                        "kind": "COLLAPSE",
                        "template": "COLLAPSE",
                        "text": (
                            f"{label} collapsed from {prior.wins}-{prior.losses} ({prior_pct:.3f}) "
                            f"to {now.wins}-{now.losses} ({now_pct:.3f})."
                        ),
                        "team_id": team_id,
                        "delta": round(-drop, 3),
                        "n": 1,
                    }
                )

    storylines.sort(key=lambda item: (-item.get("n", 0), item.get("text") or ""))
    # Cap per kind so one dynasty club does not dominate
    by_kind: dict[str, list[dict]] = defaultdict(list)
    for item in storylines:
        by_kind[item["kind"]].append(item)
    capped: list[dict] = []
    for kind in ("TITLE", "FORM", "DYNASTY", "COLLAPSE"):
        capped.extend((by_kind.get(kind) or [])[:6])
    return capped


def _repeat_and_habit_storylines(db: Session, season: int) -> list[dict]:
    """REPEAT tournament wins and HABIT same-place finishes across recent years."""
    tournaments = list(
        db.scalars(select(Tournament).where(Tournament.season <= season, Tournament.season >= season - 6)).all()
    )
    by_family: dict[tuple[str, str | None], list[Tournament]] = defaultdict(list)
    for tournament in tournaments:
        key = ((tournament.name or "").strip().lower(), tournament.abbreviation)
        by_family[key].append(tournament)

    storylines: list[dict] = []
    for _key, family in by_family.items():
        family = sorted(family, key=lambda item: item.season, reverse=True)
        if not family or family[0].season != season:
            continue
        # Consecutive champions
        champ_streak = 0
        champ_team_id: int | None = None
        champ_name: str | None = None
        for tournament in family:
            entry = db.scalar(
                select(TournamentEntry).where(
                    and_(
                        TournamentEntry.tournament_id == tournament.id,
                        TournamentEntry.status == "champion",
                    )
                )
            )
            if entry is None or entry.team_id is None:
                break
            if champ_team_id is None:
                champ_team_id = entry.team_id
                team = db.get(Team, entry.team_id)
                champ_name = _team_label(team)
            elif entry.team_id != champ_team_id:
                break
            champ_streak += 1
        if champ_streak >= 2 and champ_name:
            storylines.append(
                {
                    "kind": "REPEAT",
                    "template": "REPEAT",
                    "text": (
                        f"{champ_name} won {family[0].name} for the {_ordinal(champ_streak)} consecutive time."
                    ),
                    "team_id": champ_team_id,
                    "tournament_name": family[0].name,
                    "n": champ_streak,
                }
            )

        # Habitual same place (3+ years)
        place_by_team: dict[int, list[tuple[int, str]]] = defaultdict(list)
        for tournament in family:
            entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)))
            stages = {entry.stage_id for entry in entries if entry.stage_id}
            stage = None
            if stages:
                from backend.models import TournamentStage

                stage = db.scalar(
                    select(TournamentStage)
                    .where(TournamentStage.tournament_id == tournament.id)
                    .order_by(TournamentStage.stage_number.desc())
                )
            for entry in entries:
                if entry.team_id is None:
                    continue
                label = tournament_team_result_label(
                    db, team_id=entry.team_id, tournament=tournament, entry=entry, stage=stage
                )
                place_by_team[entry.team_id].append((tournament.season, label))
        for team_id, places in place_by_team.items():
            places = sorted(places, key=lambda item: item[0], reverse=True)
            if not places or places[0][0] != season:
                continue
            label = places[0][1]
            if not label or label in {"Participant", "—"}:
                continue
            streak = 0
            for year, place in places:
                if place != label:
                    break
                streak += 1
            if streak < 3:
                continue
            team = db.get(Team, team_id)
            storylines.append(
                {
                    "kind": "HABIT",
                    "template": "HABIT",
                    "text": (
                        f"{_team_label(team) or f'Team {team_id}'} finished {label} in "
                        f"{family[0].name} for {streak} straight seasons."
                    ),
                    "team_id": team_id,
                    "n": streak,
                    "place": label,
                }
            )
    storylines.sort(key=lambda item: (-item.get("n", 0), item.get("text") or ""))
    return storylines[:10]


def _breakout_storylines(db: Session, season: int) -> list[dict]:
    awards = list_season_awards(db, season=season)
    storylines: list[dict] = []
    priority = {"mvp": 0, "cy_young": 1, "roty": 2, "rookie_of_the_year": 2}
    scored = sorted(
        (item for item in awards if item.get("player_id")),
        key=lambda item: (priority.get(str(item.get("award_type") or "").lower(), 50), item.get("id") or 0),
    )
    seen: set[int] = set()
    for award in scored:
        pid = int(award["player_id"])
        if pid in seen:
            continue
        seen.add(pid)
        team = award.get("team") if isinstance(award.get("team"), dict) else None
        storylines.append(
            {
                "kind": "BREAKOUT",
                "template": "BREAKOUT",
                "text": (
                    f"{award.get('player_name') or f'Player {pid}'}, "
                    f"{_team_label(team) or 'unattached'} — "
                    f"{award.get('award_label') or award.get('award_type')}; "
                    f"best of class in {season}."
                ),
                "player_id": pid,
                "team_id": award.get("team_id") or (team or {}).get("id"),
            }
        )
        if len(storylines) >= 6:
            break
    yearbook = get_yearbook(db, season, backfill=False) or {}
    for row in (yearbook.get("top_ops") or [])[:2]:
        storylines.append(
            {
                "kind": "BREAKOUT",
                "template": "BREAKOUT",
                "text": (
                    f"{row.get('player_name')}, {row.get('team_name') or '—'} — "
                    f"season OPS {row.get('ops')}; best OPS in {season}."
                ),
                "player_id": row.get("player_id"),
                "team_id": row.get("team_id"),
            }
        )
    return storylines


def _realign_and_new_storylines(db: Session, season: int) -> list[dict]:
    events = list_franchise_events(db, limit=200)
    storylines: list[dict] = []
    for event in events:
        if event.effective_season != season:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if event.event_type == EVENT_REALIGNMENT:
            team = db.get(Team, event.team_id) if event.team_id else None
            detail = (
                payload.get("summary")
                or payload.get("to_division_name")
                or payload.get("division_name")
                or "division change"
            )
            storylines.append(
                {
                    "kind": "REALIGN",
                    "template": "REALIGN",
                    "text": f"{_team_label(team) or 'A club'} realigned: {detail}.",
                    "team_id": event.team_id,
                }
            )
        elif event.event_type == EVENT_EXPANSION:
            name = payload.get("team_name") or payload.get("name") or _team_label(db.get(Team, event.team_id) if event.team_id else None)
            storylines.append(
                {
                    "kind": "NEW",
                    "template": "NEW",
                    "text": f"Added {name or 'a new club'}.",
                    "team_id": event.team_id,
                }
            )
    # New leagues / tournaments this season (created with this season stamp when available)
    new_leagues = list(db.scalars(select(League).order_by(League.id.desc()).limit(40)).all())
    # Heuristic: leagues with no prior TeamSeasonHistory before this season
    for league in new_leagues:
        prior = db.scalar(
            select(TeamSeasonHistory.id).where(
                and_(TeamSeasonHistory.league_id == league.id, TeamSeasonHistory.season < season)
            )
        )
        current = db.scalar(
            select(TeamSeasonHistory.id).where(
                and_(TeamSeasonHistory.league_id == league.id, TeamSeasonHistory.season == season)
            )
        )
        if prior is None and current is not None:
            storylines.append(
                {
                    "kind": "NEW",
                    "template": "NEW",
                    "text": f"Added league {league.name}.",
                    "league_id": league.id,
                }
            )
    new_tournaments = list(
        db.scalars(
            select(Tournament)
            .where(Tournament.season == season)
            .order_by(Tournament.id.desc())
            .limit(30)
        ).all()
    )
    for tournament in new_tournaments:
        earlier = db.scalar(
            select(Tournament.id).where(
                and_(
                    Tournament.name == tournament.name,
                    Tournament.season < season,
                )
            )
        )
        if earlier is None and tournament.type in {"international", "gac", "wbc"}:
            storylines.append(
                {
                    "kind": "NEW",
                    "template": "NEW",
                    "text": f"Added tournament {tournament.name}.",
                    "tournament_id": tournament.id,
                }
            )
    return storylines[:12]


def _mover_score(item: dict) -> float:
    """Rank growers/shrinkers by standing swing, then win% swing, then BQ delta."""
    standing = abs(float(item.get("standing_delta") or item.get("delta") or 0))
    win_pct = abs(float(item.get("win_pct_delta") or 0)) * 100.0
    multi = float(item.get("multi_year_bonus") or 0)
    return standing * 10.0 + win_pct + multi


def _bq_and_rank_storylines(db: Session, season: int) -> tuple[list[dict], list[dict]]:
    yearbook = get_yearbook(db, season, backfill=True) or {}
    storylines: list[dict] = []
    growers: list[dict] = []
    for item in yearbook.get("bq_deltas") or []:
        delta = item.get("delta")
        name = item.get("name") or f"Nation {item.get('nation_id')}"
        nation = db.get(Nation, item.get("nation_id")) if item.get("nation_id") else None
        logos = _nation_logos(nation)
        storylines.append(
            {
                "kind": "BQ",
                "template": "BQ",
                "text": (
                    f"{name} BQ {item.get('from_label')}→{item.get('to_label')}"
                    + (f" (Δ{delta})" if delta is not None else "")
                    + "."
                ),
                "nation_id": item.get("nation_id"),
                "delta": delta,
                **logos,
            }
        )
        growers.append(
            {
                "entity": "nation",
                "name": name,
                "nation_id": item.get("nation_id"),
                "old": item.get("from_label"),
                "new": item.get("to_label"),
                "delta": delta,
                "standing_delta": delta,
                "kind": "grower" if (delta or 0) > 0 else "shrinker",
                **logos,
            }
        )
    # Club ranking movers — standing + win% year-over-year, with multi-year climb bonus
    history_rows = list(
        db.scalars(
            select(TeamSeasonHistory).where(
                TeamSeasonHistory.season.in_((season, season - 1, season - 2))
            )
        ).all()
    )
    by_team: dict[int, dict[int, TeamSeasonHistory]] = defaultdict(dict)
    for row in history_rows:
        by_team[row.team_id][row.season] = row
    club_movers: list[dict] = []
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(list(by_team)), club_team_clause())).all()
    } if by_team else {}
    for team_id, seasons in by_team.items():
        now = seasons.get(season)
        prior = seasons.get(season - 1)
        if now is None or prior is None:
            continue
        if now.final_standing is None or prior.final_standing is None:
            continue
        standing_delta = prior.final_standing - now.final_standing  # positive = improved
        now_pct = _win_pct(now.wins, now.losses)
        prior_pct = _win_pct(prior.wins, prior.losses)
        win_pct_delta = round(now_pct - prior_pct, 3)
        if abs(standing_delta) < 2 and abs(win_pct_delta) < 0.080:
            continue
        multi_year_bonus = 0.0
        older = seasons.get(season - 2)
        if older is not None and older.final_standing is not None and now.final_standing is not None:
            two_year = older.final_standing - now.final_standing
            if standing_delta > 0 and two_year >= 4:
                multi_year_bonus = float(two_year)
            elif standing_delta < 0 and two_year <= -4:
                multi_year_bonus = float(abs(two_year))
        team = teams.get(team_id)
        logos = _team_logos(team)
        record_bit = f", {prior.wins}-{prior.losses}→{now.wins}-{now.losses}"
        club_movers.append(
            {
                "entity": "club",
                "name": _team_label(team) or f"Team {team_id}",
                "team_id": team_id,
                "old": prior.final_standing,
                "new": now.final_standing,
                "old_rank": prior.final_standing,
                "new_rank": now.final_standing,
                "delta": standing_delta,
                "standing_delta": standing_delta,
                "win_pct_delta": win_pct_delta,
                "multi_year_bonus": multi_year_bonus,
                "kind": "grower" if standing_delta > 0 or (standing_delta == 0 and win_pct_delta > 0) else "shrinker",
                "detail": record_bit.strip(", "),
                **logos,
            }
        )
    club_movers.sort(key=_mover_score, reverse=True)
    for item in club_movers[:_GROWER_LIMIT]:
        multi = ""
        if item.get("multi_year_bonus"):
            multi = f"; {int(item['multi_year_bonus'])}-spot climb over two years" if item["kind"] == "grower" else (
                f"; {int(item['multi_year_bonus'])}-spot drop over two years"
            )
        pct_bit = ""
        if item.get("win_pct_delta"):
            pct_bit = f", win% Δ{item['win_pct_delta']:+.3f}"
        storylines.append(
            {
                "kind": "GROWER/SHRINKER",
                "template": "GROWER/SHRINKER",
                "text": (
                    f"{item['name']} ranking {item['old']}→{item['new']} "
                    f"(Δ{item['delta']:+d}{pct_bit}{multi})."
                ),
                "team_id": item.get("team_id"),
                "delta": item.get("delta"),
                "logo_path": item.get("logo_path"),
                "logo_paths": item.get("logo_paths") or {},
                "logo_missing": item.get("logo_missing", True),
            }
        )
        growers.append(item)
    growers.sort(key=_mover_score, reverse=True)
    # Prefer a balanced grower/shrinker mix in the ranking strip
    grow = [item for item in growers if item.get("kind") == "grower"]
    shrink = [item for item in growers if item.get("kind") == "shrinker"]
    balanced: list[dict] = []
    half = max(_GROWER_LIMIT // 2, 1)
    for index in range(max(len(grow), len(shrink))):
        if index < half and index < len(grow):
            balanced.append(grow[index])
        if index < half and index < len(shrink):
            balanced.append(shrink[index])
        if len(balanced) >= _GROWER_LIMIT:
            break
    if len(balanced) < min(len(growers), _GROWER_LIMIT):
        for item in growers:
            if item not in balanced:
                balanced.append(item)
            if len(balanced) >= _GROWER_LIMIT:
                break
    return storylines[:16], balanced[:_GROWER_LIMIT]


_STORYLINE_KIND_ORDER = (
    "STREAK",
    "TITLE",
    "DYNASTY",
    "FORM",
    "REPEAT",
    "HABIT",
    "COLLAPSE",
    "BREAKOUT",
    "REALIGN",
    "BQ",
    "NEW",
    "GROWER/SHRINKER",
)


def _collect_storylines(db: Session, season: int) -> list[dict]:
    items: list[dict] = []
    items.extend(_promo_releg_streaks(db, season))
    items.extend(_multi_year_form_storylines(db, season))
    items.extend(_repeat_and_habit_storylines(db, season))
    items.extend(_breakout_storylines(db, season))
    items.extend(_realign_and_new_storylines(db, season))
    bq_items, _growers = _bq_and_rank_storylines(db, season)
    items.extend(bq_items)
    # Prefer diverse templates; attach logos when team/nation ids are present
    by_kind: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        if item.get("team_id") and not item.get("logo_path"):
            _attach_logos(item, _team_logos(db.get(Team, item["team_id"])))
        elif item.get("nation_id") and not item.get("logo_path"):
            _attach_logos(item, _nation_logos(db.get(Nation, item["nation_id"])))
        by_kind[item.get("kind") or "OTHER"].append(item)
    ordered: list[dict] = []
    for kind in _STORYLINE_KIND_ORDER:
        ordered.extend(by_kind.get(kind) or [])
    known = set(_STORYLINE_KIND_ORDER)
    for kind, rows in by_kind.items():
        if kind not in known:
            ordered.extend(rows)
    return ordered[:_STORYLINE_LIMIT]


def _nation_event_token(row: dict) -> str:
    """Stable abbr/token for a tournament history row (all events, not only OLY/WC/XII)."""
    name = (row.get("tournament_name") or row.get("name") or "").lower()
    abbr = (row.get("abbreviation") or "").upper()
    if "olympic" in name or abbr in {"OLY", "OLYMPICS"}:
        return "OLY"
    if "world cup" in name or abbr == "WC":
        return "WC"
    if "wbc" in name or abbr == "WBC":
        return "WBC"
    if "xii" in name or "big xii" in name or abbr.startswith("BX"):
        return "XII"
    token = "".join(ch for ch in abbr if ch.isalnum())[:6]
    if token:
        return token
    words = [part for part in name.replace("'", "").split() if part]
    return "".join(word[0] for word in words[:4]).upper() or "EVT"


def _nation_year_code(tournaments: list[dict], *, bq: Any = None) -> str:
    """Compact national-summary cell for one year's tournament appearances.

    SIM-477: a completed appearance must show either its numeric final-stage
    place (``EURO-1``) or its generic stage (``EURO-S1``). Never invent a
    numeric place for a group-stage exit.
    """
    bits: list[str] = []
    for row in tournaments:
        place = row.get("rank")
        if place is None:
            place = placement_rank(row.get("placement") or "")
        token = _nation_event_token(row)
        if place is not None:
            bits.append(f"{token}-{place}")
            continue
        placement = row.get("placement") or ""
        if placement.strip() == "In progress":
            bits.append(f"{token} - In progress")
            continue
        stage_number = tournament_result_stage_number(
            placement,
            stage_name=row.get("stage_name"),
            stage_number=row.get("stage_number"),
        )
        if stage_number is not None:
            bits.append(f"{token}-S{stage_number}")
        else:
            # SIM-477: legacy/partial rows may have a completed result but no
            # stage metadata. Never freeze a bare completed token; use a
            # generic opening-stage fallback rather than invent a numeric place.
            bits.append(f"{token}-S1")
    if bq is not None and bq != "":
        bits.append(f"BQ-{bq}")
    return " ".join(bits)


def _season_code_has_result(code: Any) -> bool:
    """True when a year code has a tournament finish (BQ-only does not count as a win)."""
    if code is None:
        return False
    if isinstance(code, dict):
        code = code.get("code") or ""
    text = str(code).strip()
    if not text:
        return False
    parts = [part for part in text.split() if not part.upper().startswith("BQ-")]
    return bool(parts)


def _season_code_has_bq(code: Any) -> bool:
    """True when a year code carries a BQ marker (valid no-tournament-result state)."""
    if code is None:
        return False
    if isinstance(code, dict):
        code = code.get("code") or ""
    return any(part.upper().startswith("BQ-") for part in str(code).split())


def _nation_bq_changed_ids(growers: list[dict] | None) -> set[int]:
    ids: set[int] = set()
    for item in growers or []:
        if not isinstance(item, dict):
            continue
        # Club movers also appear in growers; only keep nation BQ rows.
        if item.get("entity") == "club":
            continue
        if item.get("nation_id") is None:
            continue
        try:
            ids.add(int(item["nation_id"]))
        except (TypeError, ValueError):
            continue
    return ids


def _pack_nation_year_cells(
    year_codes: dict[str, str], years: list[int], *, color: str | None
) -> dict[str | int, dict[str, Any]]:
    packed: dict[str | int, dict[str, Any]] = {}
    for year in years:
        code = year_codes.get(str(year), "") or ""
        cell = {"code": code, "color": color, "division_color": color}
        packed[year] = cell
        packed[str(year)] = cell
    return packed


def _feature_nation_rows(
    rows: list[dict], *, season: int, bq_changed_ids: set[int]
) -> list[dict]:
    """Nations that won/placed this season or moved BQ — full CSV stays unfiltered."""
    featured: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        nid = row.get("nation_id")
        try:
            nation_id = int(nid) if nid is not None else None
        except (TypeError, ValueError):
            nation_id = None
        season_code = (row.get("year_codes") or {}).get(str(season), "")
        if not season_code and isinstance(row.get("years"), dict):
            cell = row["years"].get(season) or row["years"].get(str(season)) or {}
            season_code = cell.get("code") if isinstance(cell, dict) else cell
        if _season_code_has_result(season_code) or (
            nation_id is not None and nation_id in bq_changed_ids
        ):
            featured.append(row)
    return featured


def _nation_csv_and_summaries(db: Session, season: int) -> tuple[list[dict], list[dict], list[int]]:
    years = _history_year_window(season)
    nations = list(db.scalars(select(Nation).order_by(Nation.name)).all())
    rows: list[dict] = []
    summaries: list[dict] = []
    for nation in nations:
        team_id = national_team_id_for_nation(db, nation)
        if team_id is None:
            continue
        snap = db.scalar(
            select(NationSeasonSummary).where(
                and_(NationSeasonSummary.nation_id == nation.id, NationSeasonSummary.season == season)
            )
        )
        payload = snap.payload if snap and isinstance(snap.payload, dict) else {}
        season_history = []
        from backend.nation_profile import build_nation_history

        history = build_nation_history(db, nation.id) or {}
        season_history = history.get("season_history") or []
        tournament_history = history.get("tournament_history") or []

        oly_apps = oly_wins = wc_apps = wc_wins = 0
        xii_p = xii_r = xii_titles = 0
        xii_level = None
        year_codes: dict[str, str] = {str(year): "" for year in years}
        by_season_tournaments: dict[int, list[dict]] = defaultdict(list)
        for row in tournament_history:
            yr = row.get("season")
            if yr is None:
                continue
            by_season_tournaments[int(yr)].append(row)
            name = (row.get("tournament_name") or "").lower()
            abbr = (row.get("abbreviation") or "").upper()
            place = row.get("rank")
            cat = row.get("category")
            if "olympic" in name or abbr in {"OLY", "OLYMPICS"}:
                oly_apps += 1
                if place == 1:
                    oly_wins += 1
            elif cat == "world_cup" or "world cup" in name or abbr == "WC":
                wc_apps += 1
                if place == 1:
                    wc_wins += 1
            elif "xii" in name or cat == "other" and "conference" in name:
                if place == 1:
                    xii_titles += 1
                    xii_p += 1
                elif place and place <= 4:
                    xii_p += 1
                # relegations not tracked separately here

        for year in years:
            code = _nation_year_code(by_season_tournaments.get(year, []), bq=None)
            # Attach BQ from that year's nation summary when present
            year_snap = db.scalar(
                select(NationSeasonSummary).where(
                    and_(NationSeasonSummary.nation_id == nation.id, NationSeasonSummary.season == year)
                )
            )
            bq_val = None
            if year_snap and isinstance(year_snap.payload, dict):
                bq_val = (year_snap.payload.get("ratings") or {}).get("baseball_quality")
                if bq_val is None:
                    bq_val = year_snap.payload.get("baseball_quality")
            if year == season and bq_val is None:
                bq_val = nation.baseball_quality
            if bq_val is not None:
                extra = f"BQ-{bq_val}"
                code = f"{code} {extra}".strip() if code else extra
            year_codes[str(year)] = code

        bq_now = nation.baseball_quality
        nt = db.get(Team, team_id) if team_id else None
        logos = _nation_logos(nation)
        if logos.get("logo_missing") and nt is not None:
            logos = _team_logos(nt)
        color = None
        if nt is not None:
            color = nt.color_primary or nt.color_secondary
        year_cells = _pack_nation_year_cells(year_codes, years, color=color)
        row = {
            "country": nation.name,
            "name": nation.name,
            "nation_id": nation.id,
            "abbreviation": nation.abbreviation,
            "olympics_apps": oly_apps,
            "olympics_wins": oly_wins,
            "world_cups_apps": wc_apps,
            "world_cups_wins": wc_wins,
            "xii_p": xii_p,
            "xii_r": xii_r,
            "xii_titles": xii_titles,
            "xii_level": xii_level if xii_level is not None else "",
            "bq": bq_now,
            "color_primary": color,
            "color_secondary": getattr(nt, "color_secondary", None) if nt is not None else None,
            **{f"y_{year}": year_codes.get(str(year), "") for year in years},
            "year_codes": year_codes,
            "years": year_cells,
            **logos,
        }
        rows.append(row)
        # SIM-423 UAT: no per-nation paragraph briefs — featured table carries winners + BQ movers.

    rows.sort(key=lambda item: item.get("country") or "")
    return rows, summaries, years


_CLUB_CODE_STACK = ("Θ", "δ", "Δ", "Ψ", "Φ", "γ", "Γ", "Ξ")
_CLUB_CUP_CODE = "Θ"
_OLD_CLUB_CODE_LATIN = frozenset("DTWPFGCpg")


def _is_worldwide_fight(tournament: Tournament) -> bool:
    """Worldwide Fight champ letter Ξ — abbrev WWF or the stored event name."""
    abbr = (tournament.abbreviation or "").strip().upper()
    if abbr == "WWF":
        return True
    name = re.sub(r"\s+", " ", (tournament.name or "").strip()).lower()
    return name == "worldwide fight"


def _is_national_team_event(tournament: Tournament) -> bool:
    team_source = (tournament.team_source or "").strip().lower()
    ttype = (tournament.type or "").strip().lower()
    abbr = (tournament.abbreviation or "").strip().upper()
    if team_source == "national":
        return True
    if ttype in {"international", "national", "wbl"}:
        return True
    return abbr in {"WC", "WBC", "WWF", "U18", "U21"}


def _is_club_cup(tournament: Tournament) -> bool:
    """Club-cup titles that share trophy-art categories, minus playoffs/GAC/WWF/NT events."""
    if _is_worldwide_fight(tournament) or _is_national_team_event(tournament):
        return False
    category = _tournament_category(tournament)
    if category in {"league_playoffs", "gac", "world_cup", "wbc", "regional"}:
        return False
    ttype = (tournament.type or "").strip().lower()
    if ttype in {"league_cup", "cup"}:
        return True
    name = (tournament.name or "").lower()
    abbr = (tournament.abbreviation or "").strip().upper()
    return "cup" in name or abbr.endswith("CUP")


def _placement_is_champion(label: str | None, entry_status: str | None) -> bool:
    low = (label or "").lower()
    if "champion" in low:
        return True
    return (entry_status or "").strip().lower() == "champion" and low in {"", "champion", "1st"}


def _stack_club_codes(codes: list[str]) -> str:
    """Chronological stack: each cup win, then league, playoff, GAC, Worldwide Fight."""
    cup_wins = sum(1 for letter in codes if letter == _CLUB_CUP_CODE)
    present = set(codes)
    rest = "".join(
        letter for letter in _CLUB_CODE_STACK if letter != _CLUB_CUP_CODE and letter in present
    )
    return (_CLUB_CUP_CODE * cup_wins) + rest


def _club_year_codes(db: Session, season: int) -> tuple[list[dict], list[int], dict[int, str]]:
    years = _history_year_window(season)
    first_years = _league_first_years(db)
    clubs = list(db.scalars(select(Team).where(club_team_clause()).order_by(Team.name)).all())
    history = list(
        db.scalars(
            select(TeamSeasonHistory).where(
                TeamSeasonHistory.season.in_(years),
                TeamSeasonHistory.team_id.in_([club.id for club in clubs]),
            )
        ).all()
    ) if clubs else []
    by_team_season: dict[tuple[int, int], TeamSeasonHistory] = {
        (row.team_id, row.season): row for row in history
    }

    # Tournament placements for playoff / GAC / WWF / club-cup codes
    tournaments = list(db.scalars(select(Tournament).where(Tournament.season.in_(years))).all())
    entries = list(
        db.scalars(
            select(TournamentEntry).where(
                TournamentEntry.tournament_id.in_([t.id for t in tournaments])
            )
        ).all()
    ) if tournaments else []
    tournaments_by_id = {t.id: t for t in tournaments}
    latest_stage: dict[int, TournamentStage] = {}
    if tournaments:
        for stage in db.scalars(
            select(TournamentStage).where(
                TournamentStage.tournament_id.in_([t.id for t in tournaments])
            )
        ).all():
            current = latest_stage.get(stage.tournament_id)
            if current is None or int(stage.stage_number or 0) >= int(current.stage_number or 0):
                latest_stage[stage.tournament_id] = stage
    placements: dict[tuple[int, int], list[tuple[Tournament, str, str | None]]] = defaultdict(list)
    for entry in entries:
        tournament = tournaments_by_id.get(entry.tournament_id)
        if tournament is None or entry.team_id is None:
            continue
        stage = latest_stage.get(tournament.id)
        label = ""
        if stage is not None:
            label = tournament_team_result_label(
                db,
                team_id=entry.team_id,
                tournament=tournament,
                entry=entry,
                stage=stage,
                generic_stage_labels=False,
            )
        placements[(entry.team_id, tournament.season)].append(
            (tournament, label, entry.status)
        )

    # Division color map — accents derived per league from brand primary/secondary.
    divisions = list(db.scalars(select(LeagueDivision)).all())
    subleagues = {
        row.id: row for row in db.scalars(select(LeagueSubLeague)).all()
    }
    leagues = {row.id: row for row in db.scalars(select(League)).all()}

    by_league_divisions: dict[int | None, list[LeagueDivision]] = defaultdict(list)
    for division in sorted(divisions, key=lambda item: item.id):
        by_league_divisions[division.league_id].append(division)

    division_colors: dict[int, str] = {}
    fallback_index = 0
    for league_id, league_divisions in by_league_divisions.items():
        league = leagues.get(league_id) if league_id is not None else None
        accents = division_accent_colors(
            getattr(league, "color_primary", None),
            getattr(league, "color_secondary", None),
            len(league_divisions),
        )
        if not accents:
            accents = [
                _DIVISION_PALETTE[(fallback_index + index) % len(_DIVISION_PALETTE)]
                for index in range(len(league_divisions))
            ]
            fallback_index += len(league_divisions)
        for division, color in zip(league_divisions, accents):
            division_colors[division.id] = color

    rows: list[dict] = []
    for club in clubs:
        # Section league floor: no codes in columns before this league's first season.
        section_league_id = int(club.league_id) if club.league_id is not None else None
        section_first_year = first_years.get(section_league_id) if section_league_id is not None else None
        club_debut = int(club.debut_season) if club.debut_season is not None else None
        year_cells: dict[str, dict] = {}
        for year in years:
            # SIM-532: blank phantom pre-first-year / pre-debut columns (including D).
            before_league = section_first_year is not None and int(year) < section_first_year
            before_debut = club_debut is not None and int(year) < club_debut
            if before_league or before_debut:
                year_cells[str(year)] = {
                    "code": "",
                    "division_id": None,
                    "division_color": None,
                    "league_id": section_league_id,
                }
                continue
            hist = by_team_season.get((club.id, year))
            codes: list[str] = []
            division_id = hist.division_id if hist else club.division_id
            color = division_colors.get(division_id) if division_id else None
            if hist and hist.final_standing == 1:
                codes.append("Δ")  # table / league #1
            # Division win: best standing among clubs sharing that division that year
            if hist and hist.division_id and hist.final_standing == 1:
                codes.append("δ")
            elif hist and hist.division_id:
                rivals = [
                    row
                    for (tid, yr), row in by_team_season.items()
                    if yr == year and row.division_id == hist.division_id
                ]
                if rivals:
                    best = min(
                        (row.final_standing for row in rivals if row.final_standing is not None),
                        default=None,
                    )
                    if best is not None and hist.final_standing == best:
                        codes.append("δ")
            for tournament, label, entry_status in placements.get((club.id, year), []):
                won = _placement_is_champion(label, entry_status)
                if _is_worldwide_fight(tournament):
                    if won:
                        codes.append("Ξ")
                    continue
                if _is_national_team_event(tournament):
                    continue
                cat = _tournament_category(tournament)
                if cat == "league_playoffs":
                    codes.append("Ψ")
                    if won:
                        codes.append("Φ")
                elif cat == "gac":
                    codes.append("γ")
                    if won:
                        codes.append("Γ")
                elif won and _is_club_cup(tournament):
                    codes.append(_CLUB_CUP_CODE)
            stacked = _stack_club_codes(codes)
            year_cells[str(year)] = {
                "code": stacked,
                "division_id": division_id,
                "division_color": color,
                "league_id": hist.league_id if hist else club.league_id,
            }
        division = db.get(LeagueDivision, club.division_id) if club.division_id else None
        subleague = subleagues.get(division.subleague_id) if division and division.subleague_id else None
        league = leagues.get(club.league_id) if club.league_id else None
        logos = _team_logos(club)
        rows.append(
            {
                "team_id": club.id,
                "club": _team_label(club),
                "abbreviation": club.abbreviation,
                "league": league.name if league else None,
                "league_id": club.league_id,
                "league_abbreviation": league.abbreviation if league else None,
                "subleague": subleague.name if subleague else None,
                "subleague_id": subleague.id if subleague else None,
                "division": division.name if division else None,
                "division_id": club.division_id,
                "division_color": division_colors.get(club.division_id) if club.division_id else None,
                "years": year_cells,
                **logos,
                **{f"y_{year}": year_cells.get(str(year), {}).get("code", "") for year in years},
            }
        )
    rows.sort(
        key=lambda item: (
            item.get("league") or "zzz",
            item.get("subleague") or "zzz",
            item.get("division") or "zzz",
            item.get("club") or "",
        )
    )
    return rows, years, division_colors


def _club_history_sections(club_rows: list[dict]) -> list[dict]:
    """Nest club history rows by league → subleague → division for the yearbook grid."""
    league_order: list[str] = []
    by_league: dict[str, dict[str, Any]] = {}
    for row in club_rows:
        league_name = row.get("league") or row.get("league_name") or "Unaffiliated"
        if league_name not in by_league:
            league_order.append(league_name)
            by_league[league_name] = {
                "league_name": league_name,
                "league_id": row.get("league_id"),
                "league_abbreviation": row.get("league_abbreviation"),
                "subleagues": {},
                "subleague_order": [],
            }
        league = by_league[league_name]
        sub_name = row.get("subleague") or "—"
        if sub_name not in league["subleagues"]:
            league["subleague_order"].append(sub_name)
            league["subleagues"][sub_name] = {
                "subleague_name": sub_name,
                "subleague_id": row.get("subleague_id"),
                "divisions": {},
                "division_order": [],
            }
        sub = league["subleagues"][sub_name]
        div_name = row.get("division") or row.get("division_name") or "—"
        if div_name not in sub["divisions"]:
            sub["division_order"].append(div_name)
            sub["divisions"][div_name] = {
                "division_name": div_name,
                "division_id": row.get("division_id"),
                "division_color": row.get("division_color"),
                "clubs": [],
            }
        div = sub["divisions"][div_name]
        if not div.get("division_color") and row.get("division_color"):
            div["division_color"] = row.get("division_color")
        div["clubs"].append(row)

    sections: list[dict] = []
    for league_name in league_order:
        league = by_league[league_name]
        subleagues: list[dict] = []
        for sub_name in league["subleague_order"]:
            sub = league["subleagues"][sub_name]
            divisions = [
                {
                    "division_name": div_name,
                    "division_id": sub["divisions"][div_name].get("division_id"),
                    "division_color": sub["divisions"][div_name].get("division_color"),
                    "clubs": sub["divisions"][div_name]["clubs"],
                }
                for div_name in sub["division_order"]
            ]
            subleagues.append(
                {
                    "subleague_name": sub_name,
                    "subleague_id": sub.get("subleague_id"),
                    "divisions": divisions,
                }
            )
        sections.append(
            {
                "league_name": league_name,
                "league_id": league.get("league_id"),
                "league_abbreviation": league.get("league_abbreviation"),
                "subleagues": subleagues,
            }
        )
    return sections


_CLUB_CODE_LEGEND = {
    "Θ": "Cup winner",
    "δ": "Division winner",
    "Δ": "Table winner",
    "Ψ": "League playoff appearance",
    "Φ": "League bracket winner",
    "γ": "GAC appearance",
    "Γ": "GAC winner",
    "Ξ": "Worldwide Fight champ",
}


def _clubs_payload_block(
    club_rows: list[dict],
    club_years: list[int],
    division_colors: dict[int, str],
) -> dict[str, Any]:
    """Pack club history rows into the yearly-report clubs block (grid + CSV + legend)."""
    club_grid_rows = []
    for row in club_rows:
        year_map: dict[int | str, dict] = {}
        for year in club_years:
            cell = (row.get("years") or {}).get(str(year)) or {}
            packed = {
                "code": cell.get("code") or row.get(f"y_{year}") or "",
                "color": cell.get("division_color") or row.get("division_color"),
                "division_color": cell.get("division_color") or row.get("division_color"),
            }
            year_map[year] = packed
            year_map[str(year)] = packed
        club_grid_rows.append(
            {
                "team_id": row.get("team_id"),
                "team_name": row.get("club"),
                "club": row.get("club"),
                "abbreviation": row.get("abbreviation"),
                "league_id": row.get("league_id"),
                "league_name": row.get("league"),
                "league": row.get("league"),
                "league_abbreviation": row.get("league_abbreviation"),
                "subleague": row.get("subleague"),
                "subleague_id": row.get("subleague_id"),
                "division": row.get("division"),
                "division_name": row.get("division"),
                "division_id": row.get("division_id"),
                "division_color": row.get("division_color"),
                "logo_path": row.get("logo_path"),
                "logo_paths": row.get("logo_paths") or {},
                "logo_missing": row.get("logo_missing", True),
                "years": year_map,
            }
        )
    return {
        "years": club_years,
        "clubs": club_grid_rows,
        "sections": _club_history_sections(club_grid_rows),
        "csv_rows": club_rows,
        "legend": dict(_CLUB_CODE_LEGEND),
        "division_colors": {str(k): v for k, v in division_colors.items()},
    }


def _cover(db: Session, season: int, *, leagues: list[dict], tournaments: list[dict], storylines: list[dict]) -> dict:
    world = _world_name(db)
    gac = next(
        (
            item
            for item in tournaments
            if item.get("is_gac")
            or item.get("type") == "gac"
            or item.get("category") == "gac"
            or (item.get("abbreviation") or "").upper() == "GAC"
        ),
        None,
    )
    featured_logos: list[dict] = []
    thesis = None
    if gac and gac.get("champion"):
        thesis = f"The year {gac['champion']['team_name']} claimed the GAC."
        featured_logos.append(
            {
                "role": "gac_champion",
                "team_id": gac["champion"].get("team_id"),
                "team_name": gac["champion"].get("team_name"),
                "logo_path": gac["champion"].get("logo_path"),
                "logo_paths": gac["champion"].get("logo_paths") or {},
                "logo_missing": gac["champion"].get("logo_missing", True),
            }
        )
        if gac.get("logo_path"):
            featured_logos.append(
                {
                    "role": "gac",
                    "name": gac.get("name"),
                    "logo_path": gac.get("logo_path"),
                    "logo_paths": gac.get("logo_paths") or {},
                    "logo_missing": gac.get("logo_missing", True),
                }
            )
    elif leagues and leagues[0].get("champion"):
        champ = leagues[0]["champion"]
        thesis = f"The year {champ.get('team_name')} finally broke through in {leagues[0].get('league_name')}."
        featured_logos.append(
            {
                "role": "league_champion",
                "team_id": champ.get("team_id"),
                "team_name": champ.get("team_name"),
                "logo_path": champ.get("logo_path"),
                "logo_paths": champ.get("logo_paths") or {},
                "logo_missing": champ.get("logo_missing", True),
            }
        )
        if leagues[0].get("logo_path"):
            featured_logos.append(
                {
                    "role": "league",
                    "name": leagues[0].get("league_name"),
                    "logo_path": leagues[0].get("logo_path"),
                    "logo_paths": leagues[0].get("logo_paths") or {},
                    "logo_missing": leagues[0].get("logo_missing", True),
                }
            )
    elif storylines:
        thesis = storylines[0].get("text")
    else:
        thesis = f"A complete archive of results and storylines for {season}."
    return {
        "world_name": world,
        "season": season,
        "title": f"{world} — Season {season} Yearbook",
        "thesis": thesis,
        "contents": ["Leagues", "Tournaments", "GAC", "Rankings", "Storylines", "CSV appendix"],
        "featured_logos": [item for item in featured_logos if item.get("logo_path")],
    }


def build_yearly_report_payload(db: Session, season: int) -> dict[str, Any] | None:
    """Compose the SIM-342 yearly report for one completed season."""
    leagues = _league_chapters(db, season)
    tournaments = _tournament_chapters(db, season)
    storylines = _collect_storylines(db, season)
    _bq_lines, growers = _bq_and_rank_storylines(db, season)
    nation_rows, nation_summaries, nation_years = _nation_csv_and_summaries(db, season)
    club_rows, club_years, division_colors = _club_year_codes(db, season)
    clubs_block = _clubs_payload_block(club_rows, club_years, division_colors)

    if not (leagues or tournaments or storylines or nation_rows or club_rows):
        return None

    league_chapters = []
    for chapter in leagues:
        champ = chapter.get("champion") or {}
        playoff = chapter.get("playoff_path") or {}
        leaders = chapter.get("division_leaders") or []
        wildcards = chapter.get("wildcards") or []
        regular = _leaders_regular_season_text(leaders, wildcards)
        playoff_text = None
        if playoff.get("top_four"):
            playoff_text = " → ".join(
                f"#{item.get('place')} {item.get('team_name')}"
                for item in playoff["top_four"]
                if item and item.get("team_name")
            )
        elif playoff.get("champion"):
            playoff_text = f"{playoff.get('champion')} defeated {playoff.get('runner_up') or 'the field'}"
        league_chapters.append(
            {
                "league_id": chapter.get("league_id"),
                "league_name": chapter.get("league_name"),
                "league_abbreviation": chapter.get("league_abbreviation"),
                "season": chapter.get("season"),
                "logo_path": chapter.get("logo_path"),
                "logo_paths": chapter.get("logo_paths") or {},
                "logo_missing": chapter.get("logo_missing", True),
                "champion": champ or None,
                "division_leaders": leaders,
                "wildcards": wildcards,
                "details": chapter.get("details") or [],
                "madlib": chapter.get("madlib"),
                "text": chapter.get("madlib")
                or (f"Champion: {champ.get('team_name')}" if champ.get("team_name") else "No champion archived."),
                "regular_season": regular,
                "playoff_path": playoff_text,
                "playoff": playoff,
                "standings_snapshot": [
                    {**row, "playoff": (row.get("final_standing") or 99) <= 4, "games_back": None}
                    for row in (chapter.get("standings_snapshot") or [])
                ],
                "almanac_path": chapter.get("almanac_path"),
            }
        )

    tournament_chapters = []
    for chapter in tournaments:
        podium_list = [item for item in (chapter.get("podium") or []) if item]
        podium = {
            "first": next((item.get("team_name") for item in podium_list if item.get("place") == 1), None),
            "second": next((item.get("team_name") for item in podium_list if item.get("place") == 2), None),
            "third": next((item.get("team_name") for item in podium_list if item.get("place") == 3), None),
            "fourth": next((item.get("team_name") for item in podium_list if item.get("place") == 4), None),
            "entries": podium_list,
        }
        # SIM-423 UAT: drop Stage results / group-winner blurb — podium covers finishes.
        category = chapter.get("category") or chapter.get("type")
        tournament_chapters.append(
            {
                "tournament_id": chapter.get("tournament_id"),
                "tournament_name": chapter.get("name"),
                "name": chapter.get("name"),
                "abbreviation": chapter.get("abbreviation"),
                "type": chapter.get("type"),
                "category": category,
                "season": chapter.get("season"),
                "logo_path": chapter.get("logo_path"),
                "logo_paths": chapter.get("logo_paths") or {},
                "logo_missing": chapter.get("logo_missing", True),
                "is_gac": category in {"gac", "postseason_ii"}
                or (chapter.get("abbreviation") or "").upper() == "GAC",
                "champion": chapter.get("champion"),
                "runner_up": chapter.get("runner_up"),
                "madlib": chapter.get("madlib"),
                "text": chapter.get("madlib"),
                "podium": podium,
                "bracket_note": chapter.get("bracket_note"),
                "stage_results": None,
                "almanac_path": chapter.get("almanac_path"),
            }
        )

    # Re-run cover after chapters carry logos so featured marks resolve.
    cover = _cover(db, season, leagues=league_chapters, tournaments=tournament_chapters, storylines=storylines)

    # SIM-423 UAT: drop per-nation briefs; featured = winners + BQ movers only.
    bq_changed_ids = _nation_bq_changed_ids(growers)
    featured_nations = _feature_nation_rows(
        nation_rows, season=season, bq_changed_ids=bq_changed_ids
    )
    national_summary: list[dict] = []

    nations_block = {
        "summaries": national_summary,
        "featured": featured_nations,
        "csv_rows": nation_rows,
        "rows": nation_rows,
        "years": nation_years,
    }

    return {
        "kind": "yearly_report",
        "season": season,
        "template_version": _TEMPLATE_VERSION,
        "frozen": True,
        "sim545_complete": True,
        "cover": cover,
        "league_chapters": league_chapters,
        "tournament_chapters": tournament_chapters,
        "leagues": league_chapters,
        "tournaments": tournament_chapters,
        "storylines": storylines,
        "national_summary": national_summary,
        "nations_featured": featured_nations,
        "ranking_movers": growers,
        "rankings": {
            "growers_shrinkers": growers,
            "growers": [item for item in growers if item.get("kind") == "grower"],
            "shrinkers": [item for item in growers if item.get("kind") == "shrinker"],
        },
        "nations": nations_block,
        "clubs": clubs_block,
        "csv": {
            "nations": nations_block,
            "clubs": clubs_block,
            "nation_years": nation_years,
            "club_years": club_years,
        },
        "paths": {
            "screen": f"/yearly-report/{season}",
            "nations_csv": f"/api/yearly-report/season/{season}/csv/nations",
            "clubs_csv": f"/api/yearly-report/season/{season}/csv/clubs",
        },
    }


def build_yearly_report(db: Session, season: int) -> dict[str, Any] | None:
    """Public builder alias used by tests and season-end hooks."""
    return build_yearly_report_payload(db, season)


def _almanac_has_multiple_divisions(db: Session, *, league_id: int, season: int) -> bool:
    """True when the league season almanac standings span more than one division_id."""
    almanac = db.scalar(
        select(LeagueSeasonAlmanac).where(
            and_(LeagueSeasonAlmanac.league_id == league_id, LeagueSeasonAlmanac.season == season)
        )
    )
    if almanac is None or not isinstance(almanac.payload, dict):
        return False
    standings = almanac.payload.get("standings")
    if not isinstance(standings, list):
        return False
    div_ids = {
        int(row["division_id"])
        for row in standings
        if isinstance(row, dict) and row.get("division_id") is not None
    }
    if len(div_ids) > 1:
        return True
    names = {
        str(row.get("division_name"))
        for row in standings
        if isinstance(row, dict) and row.get("division_name")
    }
    return len(names) > 1


def _yearly_report_has_pre_epoch_years(payload: dict) -> bool:
    """True when frozen club/nation grids still pad year columns before world epoch."""
    from backend.sim_clock import EPOCH_YEAR

    for key in ("clubs", "nations"):
        block = payload.get(key)
        if not isinstance(block, dict):
            continue
        years = block.get("years") or []
        for year in years:
            try:
                if int(year) < int(EPOCH_YEAR):
                    return True
            except (TypeError, ValueError):
                continue
    csv_block = payload.get("csv") if isinstance(payload.get("csv"), dict) else {}
    for key in ("club_years", "nation_years"):
        for year in csv_block.get(key) or []:
            try:
                if int(year) < int(EPOCH_YEAR):
                    return True
            except (TypeError, ValueError):
                continue
    return False


def _clamp_row_history_years(row: dict, *, years: list[int], year_strs: set[str]) -> dict:
    """Drop pre-window year cells / y_YYYY keys from one club or nation row."""
    if not isinstance(row, dict):
        return row
    out = dict(row)
    year_codes = out.get("year_codes")
    if isinstance(year_codes, dict):
        out["year_codes"] = {key: value for key, value in year_codes.items() if str(key) in year_strs}
    years_map = out.get("years")
    if isinstance(years_map, dict):
        out["years"] = {key: value for key, value in years_map.items() if str(key) in year_strs}
    for key in list(out.keys()):
        if not str(key).startswith("y_"):
            continue
        try:
            year = int(str(key)[2:])
        except (TypeError, ValueError):
            continue
        if year not in years:
            out.pop(key, None)
    return out


def _clamp_payload_history_years(payload: dict, season: int) -> dict:
    """Lightweight SIM-423 fix: strip pre-epoch empty year columns without a full rebuild.

    Full write_yearly_report rebuilds every nation's history and can hang the API on
    large worlds; clamping years is enough to make club/national grids readable again.
    """
    years = _history_year_window(season)
    year_strs = {str(year) for year in years}
    updated = dict(payload)

    def clamp_rows(rows: list | None) -> list | None:
        if not isinstance(rows, list):
            return rows
        return [_clamp_row_history_years(row, years=years, year_strs=year_strs) for row in rows]

    def clamp_sections(sections: list | None) -> list | None:
        if not isinstance(sections, list):
            return sections
        out_sections: list[dict] = []
        for section in sections:
            if not isinstance(section, dict):
                out_sections.append(section)
                continue
            section_copy = dict(section)
            subs = []
            for sub in section.get("subleagues") or []:
                if not isinstance(sub, dict):
                    subs.append(sub)
                    continue
                sub_copy = dict(sub)
                divisions = []
                for division in sub.get("divisions") or []:
                    if not isinstance(division, dict):
                        divisions.append(division)
                        continue
                    div_copy = dict(division)
                    div_copy["clubs"] = clamp_rows(division.get("clubs"))
                    divisions.append(div_copy)
                sub_copy["divisions"] = divisions
                subs.append(sub_copy)
            section_copy["subleagues"] = subs
            out_sections.append(section_copy)
        return out_sections

    for block_key in ("clubs", "nations"):
        block = updated.get(block_key)
        if not isinstance(block, dict):
            continue
        block_copy = dict(block)
        block_copy["years"] = list(years)
        if "csv_rows" in block_copy:
            block_copy["csv_rows"] = clamp_rows(block_copy.get("csv_rows"))
        if "clubs" in block_copy:
            block_copy["clubs"] = clamp_rows(block_copy.get("clubs"))
        if "sections" in block_copy:
            block_copy["sections"] = clamp_sections(block_copy.get("sections"))
        updated[block_key] = block_copy

    csv_block = updated.get("csv")
    if isinstance(csv_block, dict):
        csv_copy = dict(csv_block)
        csv_copy["club_years"] = list(years)
        csv_copy["nation_years"] = list(years)
        if isinstance(csv_copy.get("clubs"), list):
            csv_copy["clubs"] = clamp_rows(csv_copy.get("clubs"))
        if isinstance(csv_copy.get("nations"), list):
            csv_copy["nations"] = clamp_rows(csv_copy.get("nations"))
        updated["csv"] = csv_copy
    return updated


def _yearly_report_needs_nation_panel_refresh(payload: dict) -> bool:
    """True when frozen national summary still uses briefs / unfiltered Cambodia-capped table shape."""
    nations = payload.get("nations")
    if not isinstance(nations, dict):
        return True
    if "featured" not in nations:
        return True
    if nations.get("summaries"):
        return True
    featured = nations.get("featured") or []
    if featured and isinstance(featured[0], dict) and not featured[0].get("years"):
        return True
    return False


def _nation_row_year_code(row: dict, year: int) -> Any:
    """Read one nation's year-code cell from year_codes / years / y_YYYY fallbacks."""
    season_key = str(year)
    code = (row.get("year_codes") or {}).get(season_key, "")
    if not code:
        cell = (row.get("years") or {}).get(year) or (row.get("years") or {}).get(season_key) or {}
        code = cell.get("code") if isinstance(cell, dict) else cell
    if not code:
        code = row.get(f"y_{year}", "")
    return code


def _year_code_has_legacy_stage_text(code: Any) -> bool:
    """True when a frozen year code still uses authored stage text.

    SIM-477 changed stage-only codes from ``EURO - Euro™ Group Stage`` (or the
    intermediate ``EURO - Stage 1``) to compact ``EURO-S1``. ``In progress``
    remains a valid non-stage suffix and must not force a rebuild loop.
    """
    if not isinstance(code, str) or " - " not in code:
        return False
    without_in_progress = re.sub(r"\S+\s+-\s+In progress\b", "", code)
    return " - " in without_in_progress


def _year_code_has_in_progress(code: Any) -> bool:
    """True when a valid ``TOKEN - In progress`` cell is present."""
    if not isinstance(code, str):
        return False
    return re.search(r"\S+\s+-\s+In progress\b", code, flags=re.IGNORECASE) is not None


def _year_code_has_bare_completed_token(code: Any) -> bool:
    """True when a completed event token has neither a place nor ``S<number>``.

    Valid compact tokens are ``TOKEN-<place>`` (e.g. ``EURO-1``) and
    ``TOKEN-S<number>`` (e.g. ``EURO-S1``). Pre-SIM-477 freezes commonly stored
    bare ``EURO``/``ASIA``/``WC``/``CA`` tokens (often with ``BQ-n``), which
    look like results to ``_season_code_has_result`` and would otherwise never
    be rebuilt. ``TOKEN - In progress`` and BQ-only cells are valid terminal
    states, not stale completed tokens.
    """
    if not isinstance(code, str):
        return False
    without_in_progress = re.sub(
        r"\S+\s+-\s+In progress\b", "", code, flags=re.IGNORECASE
    )
    for part in without_in_progress.split():
        if part.upper().startswith("BQ-"):
            continue
        if re.fullmatch(r"[A-Z0-9]+-(?:\d+|S\d+)", part, flags=re.IGNORECASE):
            continue
        return True
    return False


def _yearly_report_needs_nation_codes_rebuild(payload: dict, season: int) -> bool:
    """True when frozen national year codes are missing or use the old format.

    Prior fix only inspected the *report* season. Viewing 2002 with a populated 2002
    column left empty 2001 codes frozen in place (SIM-423 UAT: nothing in 2001 on
    the 2002 yearly report). Rebuild whenever *any* year in the window is empty
    across all nations so prior seasons' NT event tokens backfill.

    SIM-477: also rebuild when codes still contain the old verbose
    ``TOKEN - <authored stage>`` suffix so UAT sees ``TOKEN-S1`` immediately.
    """
    nations = payload.get("nations") if isinstance(payload.get("nations"), dict) else {}
    rows = nations.get("csv_rows") or nations.get("rows") or []
    if not rows:
        return False
    expected = _history_year_window(season)
    year_ints: list[int] = []
    for year in nations.get("years") or []:
        try:
            year_ints.append(int(year))
        except (TypeError, ValueError):
            continue
    if not year_ints:
        year_ints = list(expected)
    # Missing prior columns (e.g. only [2002] on a 2002 report) → rebuild full window.
    if year_ints != expected:
        return True
    for year in year_ints:
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = _nation_row_year_code(row, year)
            if _year_code_has_legacy_stage_text(code) or _year_code_has_bare_completed_token(code):
                return True
            # BQ-only / in-progress are valid terminal cells: no completed
            # tournament result, but they must not keep forcing a rebuild of
            # an otherwise complete year.
            if (
                _season_code_has_result(code)
                or _season_code_has_bq(code)
                or _year_code_has_in_progress(code)
            ):
                break
        else:
            # Every nation empty for this year → stale freeze (or zero NT play).
            return True
    return False


def _enrich_nation_panel_existing(db: Session, payload: dict, season: int) -> dict:
    """Lightweight SIM-423 UAT: featured winners+BQ, logos, standings colors — no full rebuild."""
    updated = dict(payload)
    nations = dict(updated.get("nations") or {})
    rows = list(nations.get("csv_rows") or nations.get("rows") or [])
    growers = []
    rankings = updated.get("rankings") if isinstance(updated.get("rankings"), dict) else {}
    if isinstance(rankings.get("growers_shrinkers"), list):
        growers = rankings["growers_shrinkers"]
    elif isinstance(updated.get("ranking_movers"), list):
        growers = updated["ranking_movers"]
    bq_ids = _nation_bq_changed_ids(growers)

    enriched_rows: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        out = dict(row)
        nation = db.get(Nation, out.get("nation_id")) if out.get("nation_id") is not None else None
        team_id = national_team_id_for_nation(db, nation) if nation is not None else None
        nt = db.get(Team, team_id) if team_id else None
        if not out.get("logo_path"):
            logos = _nation_logos(nation)
            if logos.get("logo_missing") and nt is not None:
                logos = _team_logos(nt)
            out.update(logos)
        color = out.get("color_primary")
        if not color and nt is not None:
            color = nt.color_primary or nt.color_secondary
            out["color_primary"] = color
            out["color_secondary"] = nt.color_secondary
        year_codes = out.get("year_codes") if isinstance(out.get("year_codes"), dict) else {}
        if not year_codes:
            year_codes = {
                str(year): out.get(f"y_{year}", "")
                for year in (nations.get("years") or [])
            }
        years_list = [int(y) for y in (nations.get("years") or []) if str(y).isdigit()]
        if not years_list:
            years_list = _history_year_window(season)
        out["years"] = _pack_nation_year_cells(
            {str(k): str(v or "") for k, v in year_codes.items()},
            years_list,
            color=color,
        )
        if "year_codes" not in out:
            out["year_codes"] = {str(k): str(v or "") for k, v in year_codes.items()}
        enriched_rows.append(out)

    featured = _feature_nation_rows(enriched_rows, season=season, bq_changed_ids=bq_ids)
    nations["csv_rows"] = enriched_rows
    nations["rows"] = enriched_rows
    nations["featured"] = featured
    nations["summaries"] = []
    updated["nations"] = nations
    updated["national_summary"] = []
    updated["nations_featured"] = featured
    updated["template_version"] = _TEMPLATE_VERSION
    return updated


def _club_row_year_code(row: dict, year: int) -> Any:
    """Read one club's year-code cell from years / y_YYYY fallbacks."""
    season_key = str(year)
    cell = (row.get("years") or {}).get(year) or (row.get("years") or {}).get(season_key) or {}
    if isinstance(cell, dict):
        code = cell.get("code") or ""
    else:
        code = cell or ""
    if not code:
        code = row.get(f"y_{year}", "")
    return code


def _club_code_has_old_latin(code: str) -> bool:
    return any(letter in _OLD_CLUB_CODE_LATIN for letter in code)


def _club_legend_matches_current(legend: Any) -> bool:
    if not isinstance(legend, dict):
        return False
    return list(legend.items()) == list(_CLUB_CODE_LEGEND.items())


def _yearly_report_needs_club_codes_rebuild(db: Session, payload: dict, season: int) -> bool:
    """True when frozen club grids still use an old alphabet or phantom pre-first-year codes."""
    clubs = payload.get("clubs") if isinstance(payload.get("clubs"), dict) else {}
    if clubs and not _club_legend_matches_current(clubs.get("legend")):
        return True
    rows = clubs.get("csv_rows") or clubs.get("clubs") or []
    if not rows:
        return False
    for row in rows:
        if not isinstance(row, dict):
            continue
        year_map = row.get("years") or {}
        for cell in year_map.values():
            code = cell.get("code") if isinstance(cell, dict) else cell
            if isinstance(code, str) and _club_code_has_old_latin(code):
                return True
        for key, value in row.items():
            if str(key).startswith("y_") and isinstance(value, str) and _club_code_has_old_latin(value):
                return True
    first_years = _league_first_years(db)
    if not first_years:
        return False
    year_values = clubs.get("years") or _history_year_window(season)
    year_ints: list[int] = []
    for year in year_values:
        try:
            year_ints.append(int(year))
        except (TypeError, ValueError):
            continue
    if not year_ints:
        return False
    for row in rows:
        if not isinstance(row, dict):
            continue
        league_id = row.get("league_id")
        try:
            lid = int(league_id) if league_id is not None else None
        except (TypeError, ValueError):
            lid = None
        first = first_years.get(lid) if lid is not None else None
        if first is None:
            continue
        for year in year_ints:
            if year >= first:
                continue
            code = _club_row_year_code(row, year)
            if isinstance(code, str) and code.strip():
                return True
            if code and not isinstance(code, str):
                return True
    return False


def _yearly_report_needs_division_refresh(db: Session, payload: dict, season: int) -> bool:
    """Detect SIM-423 stale freeze: multi-division league collapsed to a single 'League' leader."""
    chapters = payload.get("league_chapters")
    if not isinstance(chapters, list):
        return False
    for chapter in chapters:
        if not isinstance(chapter, dict):
            continue
        # Chapter champion must match the playoff bracket winner (RS #1 is not the champion).
        champ_block = chapter.get("champion") if isinstance(chapter.get("champion"), dict) else None
        playoff_block = chapter.get("playoff") if isinstance(chapter.get("playoff"), dict) else {}
        playoff_champ_id = playoff_block.get("champion_team_id")
        if champ_block and playoff_champ_id is not None:
            try:
                if int(champ_block.get("team_id")) != int(playoff_champ_id):
                    return True
            except (TypeError, ValueError):
                pass
        leaders = chapter.get("division_leaders") or []
        collapsed = [
            item
            for item in leaders
            if isinstance(item, dict) and (item.get("division") or "") == "League"
        ]
        if not collapsed:
            # Also refresh self-defeat madlibs from mixing RS champ with playoff runner-up.
            madlib = chapter.get("madlib") or ""
            champ = ((chapter.get("champion") or {}) if isinstance(chapter.get("champion"), dict) else {}).get(
                "team_name"
            )
            if champ and f"(defeated {champ} in the final)" in madlib:
                return True
            continue
        league_id = chapter.get("league_id")
        if league_id is None:
            continue
        try:
            lid = int(league_id)
        except (TypeError, ValueError):
            continue
        if _almanac_has_multiple_divisions(db, league_id=lid, season=season):
            return True
    return False


def _refresh_league_almanacs_missing_division_names(db: Session, season: int) -> None:
    """Rewrite league almanacs whose standings still omit division_name (SIM-423)."""
    from backend.almanac import (
        _league_standings_missing_division_names,
        write_league_season_almanac,
    )

    rows = list(db.scalars(select(LeagueSeasonAlmanac).where(LeagueSeasonAlmanac.season == season)).all())
    for row in rows:
        if _league_standings_missing_division_names(row.payload):
            write_league_season_almanac(db, league_id=row.league_id, season=season)


def write_yearly_report(db: Session, season: int) -> YearlyReport | None:
    """Upsert the frozen yearly report for one completed season."""
    _refresh_league_almanacs_missing_division_names(db, season)
    _repair_inaugural_league_stamps(db)
    payload = build_yearly_report_payload(db, season)
    if payload is None:
        return None
    row = db.scalar(select(YearlyReport).where(YearlyReport.season == season))
    if row is None:
        row = YearlyReport(season=season, payload=payload)
        db.add(row)
    else:
        row.payload = payload
    db.flush()
    return row


def get_yearly_report(db: Session, season: int, *, backfill: bool = True) -> dict[str, Any] | None:
    """Return stored yearly report; optionally build and persist when missing.

    Also rewrites a frozen report when SIM-423 collapsed multi-division leaders to
    a single 'League' bucket (or self-defeat madlib) so UAT/rebuild actually refreshes.
    Pre-epoch empty year pads are clamped in place (no full rebuild) so large worlds
    stay responsive.
    """
    row = db.scalar(select(YearlyReport).where(YearlyReport.season == season))
    if row is not None and isinstance(row.payload, dict) and row.payload.get("kind") == "yearly_report":
        payload = row.payload
        if (
            payload.get("sim545_complete")
            and payload.get("template_version") == _TEMPLATE_VERSION
        ):
            needs_repair = backfill and (
                _yearly_report_needs_nation_codes_rebuild(payload, season)
                or _yearly_report_needs_nation_panel_refresh(payload)
                or _yearly_report_needs_club_codes_rebuild(db, payload, season)
                or _yearly_report_needs_division_refresh(db, payload, season)
            )
            if not needs_repair:
                if backfill and _yearly_report_has_pre_epoch_years(payload):
                    payload = _clamp_payload_history_years(payload, season)
                    row.payload = payload
                    _mark_persist(db)
                return payload
        if backfill and _yearly_report_has_pre_epoch_years(payload):
            payload = _clamp_payload_history_years(payload, season)
            row.payload = payload
            _mark_persist(db)
        if backfill and _yearly_report_needs_nation_codes_rebuild(payload, season):
            # Rebuild nations block from live history so year codes pick up all events.
            nation_rows, _nation_summaries, nation_years = _nation_csv_and_summaries(db, season)
            if nation_rows:
                growers = []
                rankings = payload.get("rankings") if isinstance(payload.get("rankings"), dict) else {}
                if isinstance(rankings.get("growers_shrinkers"), list):
                    growers = rankings["growers_shrinkers"]
                elif isinstance(payload.get("ranking_movers"), list):
                    growers = payload["ranking_movers"]
                featured = _feature_nation_rows(
                    nation_rows, season=season, bq_changed_ids=_nation_bq_changed_ids(growers)
                )
                payload = dict(payload)
                payload["nations"] = {
                    "years": nation_years,
                    "csv_rows": nation_rows,
                    "rows": nation_rows,
                    "featured": featured,
                    "summaries": [],
                }
                payload["nations_featured"] = featured
                payload["national_summary"] = []
                payload["template_version"] = _TEMPLATE_VERSION
                if isinstance(payload.get("csv"), dict):
                    csv_copy = dict(payload["csv"])
                    csv_copy["nations"] = nation_rows
                    csv_copy["nation_years"] = nation_years
                    payload["csv"] = csv_copy
                row.payload = payload
                _mark_persist(db)
        if backfill and _yearly_report_needs_nation_panel_refresh(payload):
            payload = _enrich_nation_panel_existing(db, payload, season)
            row.payload = payload
            _mark_persist(db)
        if backfill and _yearly_report_needs_club_codes_rebuild(db, payload, season):
            # SIM-532 blanks + SIM-543 alphabet: rebuild frozen club codes on GET.
            _repair_inaugural_league_stamps(db)
            club_rows, club_years, division_colors = _club_year_codes(db, season)
            if club_rows:
                clubs_block = _clubs_payload_block(club_rows, club_years, division_colors)
                payload = dict(payload)
                payload["clubs"] = clubs_block
                payload["template_version"] = _TEMPLATE_VERSION
                if isinstance(payload.get("csv"), dict):
                    csv_copy = dict(payload["csv"])
                    csv_copy["clubs"] = club_rows
                    csv_copy["club_years"] = club_years
                    payload["csv"] = csv_copy
                row.payload = payload
                _mark_persist(db)
        if backfill and _yearly_report_needs_division_refresh(db, payload, season):
            written = write_yearly_report(db, season)
            if written is not None:
                _mark_persist(db)
                return written.payload
        return payload
    if not backfill:
        return None
    written = write_yearly_report(db, season)
    if written is None:
        return None
    _mark_persist(db)
    return written.payload


def list_yearly_report_seasons(db: Session) -> list[int]:
    from backend.sim_clock import EPOCH_YEAR

    return [
        int(season)
        for season in db.scalars(
            select(YearlyReport.season)
            .where(YearlyReport.season >= EPOCH_YEAR)
            .order_by(YearlyReport.season.desc())
        ).all()
        if season is not None
    ]


def nations_csv_text(payload: dict[str, Any]) -> str:
    nested = payload.get("nations") if isinstance(payload.get("nations"), dict) else {}
    screen = (payload.get("csv") or {}).get("nations")
    rows = nested.get("csv_rows") or nested.get("rows") or (screen if isinstance(screen, list) else []) or []
    years = nested.get("years") or (payload.get("csv") or {}).get("nation_years") or []
    if not years:
        year_keys: set[str] = set()
        for row in rows:
            year_keys.update(str(k) for k in (row.get("year_codes") or {}))
        years = sorted(year_keys)
    buffer = io.StringIO()
    headers = [
        "Country",
        "Olympics Apps",
        "Olympics",
        "World Cups Apps",
        "World Cups",
        "XII P",
        "XII R",
        "XII TITLES",
        "XII LEVEL",
        "BQ",
        *[str(year) for year in years],
    ]
    writer = csv.writer(buffer)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(
            [
                row.get("country") or row.get("Country"),
                row.get("olympics_apps", row.get("Olympics Apps", 0)),
                row.get("olympics_wins", row.get("olympics", row.get("Olympics", 0))),
                row.get("world_cups_apps", row.get("World Cups Apps", 0)),
                row.get("world_cups_wins", row.get("world_cups", row.get("World Cups", 0))),
                row.get("xii_p", row.get("XII P", "")),
                row.get("xii_r", row.get("XII R", "")),
                row.get("xii_titles", row.get("XII TITLES", "")),
                row.get("xii_level", row.get("XII LEVEL", "")),
                row.get("bq", row.get("BQ")),
                *[
                    (row.get("year_codes") or {}).get(str(year), row.get(f"y_{year}", row.get(str(year), "")))
                    for year in years
                ],
            ]
        )
    return buffer.getvalue()


def clubs_csv_text(payload: dict[str, Any]) -> str:
    nested = payload.get("clubs") if isinstance(payload.get("clubs"), dict) else {}
    screen = (payload.get("csv") or {}).get("clubs")
    rows = nested.get("csv_rows") or (screen if isinstance(screen, list) else []) or []
    years = nested.get("years") or (payload.get("csv") or {}).get("club_years") or []
    if not years:
        year_keys: set[str] = set()
        for row in rows:
            year_keys.update(str(k) for k in (row.get("years") or {}))
        years = sorted(year_keys)
    buffer = io.StringIO()
    headers = ["Club", "Abbreviation", "League", "Subleague", "Division", "DivisionColor", *[str(y) for y in years]]
    writer = csv.writer(buffer)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(
            [
                row.get("club") or row.get("team_name"),
                row.get("abbreviation"),
                row.get("league") or row.get("league_name"),
                row.get("subleague") or row.get("subleague_name"),
                row.get("division") or row.get("division_name"),
                row.get("division_color"),
                *[
                    (
                        (row.get("years") or {}).get(str(year), {})
                        if isinstance((row.get("years") or {}).get(str(year), {}), dict)
                        else {}
                    ).get("code", row.get(f"y_{year}", ""))
                    or (
                        (row.get("years") or {}).get(str(year), "")
                        if isinstance((row.get("years") or {}).get(str(year)), str)
                        else ""
                    )
                    for year in years
                ],
            ]
        )
    return buffer.getvalue()


def yearly_report_csv_text(db: Session, season: int, *, kind: str) -> str | None:
    """Build nations or clubs CSV for one season (backfills the report when needed)."""
    payload = get_yearly_report(db, season, backfill=True)
    if payload is None:
        return None
    if kind == "nations":
        return nations_csv_text(payload)
    if kind == "clubs":
        return clubs_csv_text(payload)
    raise ValueError(f"Unknown yearly report CSV kind: {kind}")


def archive_standings_for_report(db: Session, season: int) -> dict[str, Any]:
    """Archive league standings + freeze the yearly report at season end (before offseason confirm).

    Promo/releg and BQ still wait for offseason confirm; this only freezes results so the
    PDF-style yearly report screen can open immediately.
    """
    from backend.almanac import write_league_season_almanacs_for_season
    from backend.sim.relegation import _season_record_lookup, _standings_maps, process_season_end
    from backend.sim_clock import EPOCH_YEAR, is_in_world_season
    from backend.team_records import club_active_for_season
    from backend.team_scope import club_team_clause

    if not is_in_world_season(season):
        return {
            "season": season,
            "yearly_report": False,
            "skipped_pre_epoch": True,
            "warnings": [f"Skipped archive for {season}: before world epoch {EPOCH_YEAR}"],
        }

    # Preview movement warnings without applying promo/releg; then freeze standings for the report.
    preview = process_season_end(season, db, dry_run=True)

    teams = [
        team
        for team in db.scalars(select(Team).where(club_team_clause())).all()
        if club_active_for_season(team, season)
    ]
    record_lookup = _season_record_lookup(db, teams, season)
    standings = _standings_maps(teams, record_lookup)
    standing_lookup = {
        team.id: index
        for group in standings["by_league"].values()
        for index, team in enumerate(group, start=1)
    }
    for group in standings["by_division"].values():
        for index, team in enumerate(group, start=1):
            standing_lookup.setdefault(team.id, index)

    for team in teams:
        wins, losses = record_lookup.get(team.id, (team.wins or 0, team.losses or 0))
        existing = db.scalar(
            select(TeamSeasonHistory).where(
                and_(TeamSeasonHistory.team_id == team.id, TeamSeasonHistory.season == season)
            )
        )
        if existing is None:
            db.add(
                TeamSeasonHistory(
                    team_id=team.id,
                    season=season,
                    league_id=team.league_id,
                    division_id=team.division_id,
                    wins=wins,
                    losses=losses,
                    final_standing=standing_lookup.get(team.id),
                    movement="stayed",
                )
            )
        else:
            if (existing.wins, existing.losses) == (0, 0) and (wins, losses) != (0, 0):
                existing.wins = wins
                existing.losses = losses
            if existing.final_standing is None:
                existing.final_standing = standing_lookup.get(team.id)
    db.flush()
    # SIM-532: drop/retarget phantom pre-first-year stamps before freezing the yearbook.
    _repair_inaugural_league_stamps(db)
    write_league_season_almanacs_for_season(db, season)
    written = write_yearly_report(db, season) is not None
    return {
        "season": season,
        "yearly_report": written,
        "warnings": preview.get("warnings") or [],
    }
