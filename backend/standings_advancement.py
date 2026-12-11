"""
FILE GUIDE — traditional standings advancement markers
======================================================
Traditional standings advancement markers (z/y/x/v/wc) from postseason entry_config.

What this file does:
    Predicts which teams have clinched or are on track for playoffs using only
    current win-loss records and postseason entry rules. Assigns baseball-style
    markers: z (best record), y (division), x (playoff berth), v (wildcard), wc.

Who calls it:
    standings_zones.py when building standings tables for the frontend.

Key concepts:
    - entry_config: JSON rules describing how many teams advance from each scope.
    - Preview only: does not account for tiebreaker games or remaining schedule.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import League, Team, Tournament
from backend.team_records import resolve_season, sort_teams_by_record

MARKER_PRIORITY = ("z", "y", "x", "v", "wc")
POSTSEASON_TYPES = ("postseason_i", "postseason")


# --- Section: Standings sorting ---

def _sort_teams(teams: list[Team]) -> list[Team]:
    """Sort teams by wins, then losses, then name."""
    return sort_teams_by_record(teams)


def _teams_for_scope(teams: list[Team], scope: str, scope_id: int | None) -> list[Team]:
    """Filter teams to a division or subleague pool for rule application."""
    if scope == "division" and scope_id is not None:
        return _sort_teams([team for team in teams if team.division_id == scope_id])
    if scope == "subleague" and scope_id is not None:
        return _sort_teams([team for team in teams if team.subleague_id == scope_id])
    return _sort_teams(teams)


def _rule_league_id(rule: dict, league_ids: list[int], default_league_id: int) -> int | None:
    """Resolve which league a rule applies to when multiple leagues share a tournament."""
    rule_league_id = rule.get("league_id")
    if rule_league_id is not None:
        return int(rule_league_id)
    if len(league_ids) == 1:
        return league_ids[0]
    return default_league_id if default_league_id in league_ids else None


def _configured_league_ids(entry_config: dict, league_id: int) -> list[int]:
    """List league IDs referenced by postseason entry configuration."""
    league_ids = entry_config.get("league_ids") or []
    parsed = [int(value) for value in league_ids if value is not None]
    if parsed:
        return parsed
    return [league_id]


def _marker_for_rule(*, scope: str, selection: str, rank: int, spots: int) -> str | None:
    """Map a team's rank within a rule to a single-letter advancement marker."""
    if selection == "wildcard":
        return "wc"
    if selection != "top_n":
        return None
    if rank == 1:
        if scope == "league":
            return "z"
        if scope == "subleague":
            return "y"
        if scope == "division":
            return "x"
        return None
    # SIM-531: league/subleague top_n must mark ranks 2…N (not only #1) so the
    # full field resolves to spot_marker X; mirror division multi-spot `v`.
    if spots > 1 and 2 <= rank <= spots and scope in {"league", "subleague", "division"}:
        return "v"
    return None


def _append_marker(markers: dict[int, list[str]], team_id: int, marker: str | None) -> None:
    """Add a marker to a team's list, keeping priority order (z before y, etc.)."""
    if marker is None:
        return
    existing = markers.setdefault(team_id, [])
    if marker not in existing:
        existing.append(marker)
    existing.sort(key=lambda value: MARKER_PRIORITY.index(value) if value in MARKER_PRIORITY else 99)


def _select_standings_preview(
    pool: list[Team],
    *,
    selection: str,
    spots: int,
    after: int,
    seen: set[int],
) -> list[tuple[Team, int]]:
    """Return (team, rank_within_rule) using W-L sort only (no tiebreaker games)."""
    if selection == "wildcard":
        eligible = _sort_teams([team for team in pool if team.id not in seen])
        selected = eligible[:spots]
        return [(team, index) for index, team in enumerate(selected, start=1)]

    ranked = _sort_teams(pool)
    # Plain: top_n is always the table head; `after` only applied to leftover wildcard rules.
    start = 0 if selection == "top_n" else max(0, after)
    selected = ranked[start : start + spots]
    return [(team, start + index) for index, team in enumerate(selected, start=1)]


def _find_postseason_tournament(db: Session, league_id: int, season: int) -> Tournament | None:
    """Find the club postseason tournament row for a league and season."""
    return db.scalar(
        select(Tournament)
        .where(
            Tournament.league_id == league_id,
            Tournament.type.in_(POSTSEASON_TYPES),
            Tournament.season == season,
            Tournament.team_source == "club",
        )
        .order_by(Tournament.id)
        .limit(1)
    )


def compute_advancement_markers(
    db: Session,
    league: League,
    teams: list[Team],
    season: int | None = None,
) -> dict[int, list[str]]:
    """Preview postseason advancement markers from entry_config using standings-only selection."""
    season = resolve_season(db, season)
    tournament = _find_postseason_tournament(db, league.id, season)
    if tournament is None or not tournament.entry_config:
        return {}

    entry_config = tournament.entry_config or {}
    rules = entry_config.get("rules") or []
    if not rules:
        return {}

    league_ids = _configured_league_ids(entry_config, league.id)
    league_teams = _sort_teams(teams)
    seen: set[int] = set()
    markers: dict[int, list[str]] = defaultdict(list)

    for rule in rules:
        rule_league_id = _rule_league_id(rule, league_ids, league.id)
        if rule_league_id != league.id:
            continue

        scope = rule.get("scope", "league")
        scope_id = rule.get("scope_id")
        if scope in {"division", "subleague"} and scope_id is None:
            continue

        selection = rule.get("selection", "top_n")
        spots = max(1, int(rule.get("spots", 1)))
        after = max(0, int(rule.get("after", 0)))
        pool = _teams_for_scope(league_teams, scope, scope_id)

        for team, rank in _select_standings_preview(
            pool,
            selection=selection,
            spots=spots,
            after=after,
            seen=seen,
        ):
            if team.id in seen:
                continue
            marker = _marker_for_rule(scope=scope, selection=selection, rank=rank, spots=spots)
            _append_marker(markers, team.id, marker)
            seen.add(team.id)

    return dict(markers)
