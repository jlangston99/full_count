"""
FILE GUIDE — nation almanac / profile data
==========================================
What this file does:
    Assembles the nation-centric dashboard (SIM-260): Elo + legacy, career and
    year-by-year international W-L, tournament finishes with almanac links, and
    top national-team contributors. Optional year-end NationSeasonSummary snapshots.

Who calls it:
    nations API router (`/profile`, `/history`); season-end archive writes.

Key concepts:
    - Identity is the Nation row, not the current national roster/club list.
    - National Team shell (Team with no league) supplies game/tournament stats.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.logo_utils import resolve_logo_variants
from backend.models import (
    Nation,
    NationSeasonSummary,
    Player,
    PlayerTournamentStats,
    Team,
)
from backend.nation_ratings import rating_lookup
from backend.region_data import league_region_for_nation_name
from backend.team_profile import build_team_profile
from backend.team_records import build_intl_season_records_for_team, resolve_season
from backend.team_scope import is_national_team


def _national_team_index(db: Session) -> dict[str, int]:
    """Country/name → national-team id, built once per session (SIM-545)."""
    cached = db.info.get("national_team_index")
    if isinstance(cached, dict):
        return cached
    by_country: dict[str, int] = {}
    by_name: dict[str, int] = {}
    shells = db.scalars(select(Team).where(Team.league_id.is_(None))).all()
    for team in shells:
        if not is_national_team(team):
            continue
        country = (team.country or "").strip().lower()
        name = (team.name or "").strip().lower()
        if country and country not in by_country:
            by_country[country] = team.id
        if name and name not in by_name:
            by_name[name] = team.id
    index = {**by_name, **by_country}
    db.info["national_team_index"] = index
    return index


def national_team_id_for_nation(db: Session, nation: Nation) -> int | None:
    """Resolve the national team shell id for a nation (match by country/name)."""
    key = (nation.name or "").strip().lower()
    if not key:
        return None
    return _national_team_index(db).get(key)


def nation_id_for_national_team(db: Session, team_id: int) -> int | None:
    """Inverse map: national team shell → Nation.id."""
    team = db.get(Team, team_id)
    if team is None or not is_national_team(team):
        return None
    key = (team.country or team.name or "").strip().lower()
    if not key:
        return None
    nation = db.scalar(select(Nation).where(Nation.name == (team.country or team.name)))
    if nation is not None:
        return nation.id
    return next(
        (
            row.id
            for row in db.scalars(select(Nation)).all()
            if (row.name or "").strip().lower() == key
        ),
        None,
    )


def _win_pct(wins: int, losses: int) -> float:
    return round(wins / max(wins + losses, 1), 3)


def _notable_result_for_season(tournament_rows: list[dict]) -> dict | None:
    """Pick the most notable tournament finish in a season (best place, then WC/WBC)."""
    if not tournament_rows:
        return None
    category_priority = {"world_cup": 0, "wbc": 1, "regional": 2}
    ranked = sorted(
        tournament_rows,
        key=lambda row: (
            row.get("rank") if row.get("rank") is not None else 999,
            category_priority.get(row.get("category") or "", 9),
            -(row.get("tournament_id") or 0),
        ),
    )
    best = ranked[0]
    tournament_id = best.get("tournament_id")
    return {
        "tournament_id": tournament_id,
        "name": best.get("tournament_name"),
        "abbreviation": best.get("abbreviation"),
        "placement": best.get("placement"),
        "category": best.get("category"),
        "rank": best.get("rank"),
        "almanac_path": f"/almanac/tournament/{tournament_id}" if tournament_id else None,
    }


def _build_season_history(
    *,
    team_id: int | None,
    tournament_history: list[dict],
    db: Session,
) -> list[dict]:
    """Year-by-year national-team W-L plus the season's notable tournament result."""
    by_season: dict[int, list[dict]] = defaultdict(list)
    for row in tournament_history:
        season = row.get("season")
        if season is not None:
            by_season[int(season)].append(row)

    season_records: dict[int, tuple[int, int]] = {}
    if team_id is not None:
        season_records = build_intl_season_records_for_team(db, team_id)

    from backend.sim_clock import EPOCH_YEAR

    seasons = sorted(
        (year for year in (set(by_season) | set(season_records)) if int(year) >= EPOCH_YEAR),
        reverse=True,
    )
    history: list[dict] = []
    for season in seasons:
        wins, losses = season_records.get(season, (0, 0))
        notable = _notable_result_for_season(by_season.get(season, []))
        history.append(
            {
                "season": season,
                "wins": wins,
                "losses": losses,
                "win_pct": _win_pct(wins, losses),
                "notable_result": notable,
                "almanac_path": notable.get("almanac_path") if notable else None,
                "tournaments": by_season.get(season, []),
            }
        )
    return history


def _notable_players(db: Session, team_id: int | None, *, limit: int = 12) -> list[dict]:
    """Top national-team contributors by career international appearances (v1)."""
    if team_id is None:
        return []
    rows = db.execute(
        select(
            PlayerTournamentStats.player_id,
            Player.name,
            func.coalesce(func.sum(PlayerTournamentStats.games), 0).label("appearances"),
            func.count(PlayerTournamentStats.tournament_id).label("tournaments"),
            Player.birth_city,
            Player.birth_state,
        )
        .join(Player, Player.id == PlayerTournamentStats.player_id)
        .where(PlayerTournamentStats.team_id == team_id)
        .group_by(
            PlayerTournamentStats.player_id,
            Player.name,
            Player.birth_city,
            Player.birth_state,
        )
        .order_by(
            func.coalesce(func.sum(PlayerTournamentStats.games), 0).desc(),
            func.count(PlayerTournamentStats.tournament_id).desc(),
            Player.name,
        )
        .limit(limit)
    ).all()
    from backend.birthplaces import format_birthplace

    return [
        {
            "player_id": player_id,
            "name": name,
            "appearances": int(appearances or 0),
            "tournaments": int(tournaments or 0),
            "birthplace": format_birthplace(birth_city, birth_state),
        }
        for player_id, name, appearances, tournaments, birth_city, birth_state in rows
    ]


def _nation_header(db: Session, nation: Nation, team_id: int | None) -> dict:
    variants = resolve_logo_variants("nations", nation.name, nation.abbreviation)
    return {
        "id": nation.id,
        "name": nation.name,
        "abbreviation": nation.abbreviation,
        "region": nation.region,
        "continent": nation.continent,
        "league_region": league_region_for_nation_name(nation.name),
        "baseball_quality": nation.baseball_quality,
        "population": nation.population,
        "gdp_per_capita": getattr(nation, "gdp_per_capita", 0) or 0,
        "team_id": team_id,
        "logo_path": variants.get("main"),
        "logo_paths": variants,
        "logo_missing": not variants,
    }


def build_nation_profile(db: Session, nation_id: int) -> dict | None:
    """Build the full nation almanac/profile payload, or None if nation missing."""
    cached = db.info.get("nation_profiles")
    if isinstance(cached, dict) and nation_id in cached:
        return cached[nation_id]
    nation = db.get(Nation, nation_id)
    if nation is None:
        return None

    team_id = national_team_id_for_nation(db, nation)
    team_profile = build_team_profile(db, team_id) if team_id is not None else None
    ratings = rating_lookup(db).get(
        nation_id,
        {
            "elo_rating": 1500.0,
            "elo_rank": None,
            "elo_games": 0,
            "legacy_points": 0,
            "legacy_rank": None,
        },
    )

    tournament_history = list(team_profile.get("tournament_history") or []) if team_profile else []
    # Enrich tournament rows with almanac paths for the UI.
    for row in tournament_history:
        tid = row.get("tournament_id")
        if tid and not row.get("almanac_path"):
            row["almanac_path"] = f"/almanac/tournament/{tid}"

    season_history = _build_season_history(
        team_id=team_id,
        tournament_history=tournament_history,
        db=db,
    )
    header = _nation_header(db, nation, team_id)
    season = resolve_season(db)

    if team_profile:
        stat_boxes = dict(team_profile.get("stat_boxes") or {})
    else:
        stat_boxes = {
            "current_record": {"wins": 0, "losses": 0, "win_pct": 0.0},
            "career_record": {"wins": 0, "losses": 0, "win_pct": 0.0, "seasons": 0},
            "last_championship": {"count": 0, "display": "—", "label": "Last championship"},
            "tournaments_entered": 0,
            "regional_cups": {"count": 0, "display": "—", "label": "Regional cups"},
            "world_cup_titles": {"count": 0, "display": "—", "label": "World Cup titles"},
            "wbc_titles": {"count": 0, "display": "—", "label": "WBC titles"},
            "international_titles": {"count": 0, "display": "—", "label": "International titles"},
            "total_trophies": {"count": 0, "display": "0"},
        }

    # Elo visible next to the résumé (acceptance criterion).
    stat_boxes["elo"] = {
        "count": 1,
        "display": str(int(round(float(ratings.get("elo_rating") or 1500.0)))),
        "label": "Current Elo",
        "rank": ratings.get("elo_rank"),
        "games": ratings.get("elo_games") or 0,
    }
    stat_boxes["legacy_points"] = {
        "count": int(ratings.get("legacy_points") or 0),
        "display": str(int(ratings.get("legacy_points") or 0)),
        "label": "Legacy points",
        "rank": ratings.get("legacy_rank"),
    }

    payload = {
        "nation_id": nation_id,
        "team_id": team_id,
        "header": header,
        "ratings": ratings,
        "stat_boxes": stat_boxes,
        "season_history": season_history,
        "tournament_history": tournament_history,
        "trophy_case": list(team_profile.get("trophy_case") or []) if team_profile else [],
        "notable_players": _notable_players(db, team_id),
        "last_championship": team_profile.get("last_championship") if team_profile else None,
        "current_season": season,
    }
    db.info.setdefault("nation_profiles", {})[nation_id] = payload
    return payload


def build_nation_history(db: Session, nation_id: int) -> dict | None:
    """Year-by-year international line + tournament finishes for one nation."""
    profile = build_nation_profile(db, nation_id)
    if profile is None:
        return None
    return {
        "nation_id": nation_id,
        "team_id": profile.get("team_id"),
        "season_history": profile.get("season_history") or [],
        "tournament_history": profile.get("tournament_history") or [],
    }


def build_nation_season_summary_payload(db: Session, *, nation_id: int, season: int) -> dict | None:
    """Lighter year-end nation snapshot (Elo, season W-L, notable finishes)."""
    profile = build_nation_profile(db, nation_id)
    if profile is None:
        return None
    season_row = next(
        (row for row in profile.get("season_history") or [] if row.get("season") == season),
        None,
    )
    season_tournaments = [
        row for row in profile.get("tournament_history") or [] if row.get("season") == season
    ]
    return {
        "kind": "nation_season",
        "nation_id": nation_id,
        "season": season,
        "name": profile["header"]["name"],
        "abbreviation": profile["header"].get("abbreviation"),
        "ratings": profile.get("ratings"),
        "record": {
            "wins": season_row["wins"] if season_row else 0,
            "losses": season_row["losses"] if season_row else 0,
            "win_pct": season_row["win_pct"] if season_row else 0.0,
        },
        "notable_result": season_row.get("notable_result") if season_row else None,
        "tournaments": season_tournaments,
        "last_championship": profile.get("last_championship"),
    }


def write_nation_season_summary(db: Session, *, nation_id: int, season: int) -> NationSeasonSummary | None:
    """Persist or refresh a nation season snapshot."""
    payload = build_nation_season_summary_payload(db, nation_id=nation_id, season=season)
    if payload is None:
        return None
    row = db.scalar(
        select(NationSeasonSummary).where(
            and_(NationSeasonSummary.nation_id == nation_id, NationSeasonSummary.season == season)
        )
    )
    if row is None:
        row = NationSeasonSummary(nation_id=nation_id, season=season, payload=payload)
        db.add(row)
    else:
        row.payload = payload
    db.flush()
    return row


def write_nation_season_summaries_for_season(db: Session, season: int) -> list[int]:
    """Archive season snapshots for every nation that has a national team shell."""
    written: list[int] = []
    for nation in db.scalars(select(Nation).order_by(Nation.id)).all():
        if national_team_id_for_nation(db, nation) is None:
            continue
        if write_nation_season_summary(db, nation_id=nation.id, season=season):
            written.append(nation.id)
    return written


def get_nation_season_summary(
    db: Session, *, nation_id: int, season: int, backfill: bool = True
) -> dict | None:
    """Return a stored nation season snapshot, optionally writing on miss."""
    row = db.scalar(
        select(NationSeasonSummary).where(
            and_(NationSeasonSummary.nation_id == nation_id, NationSeasonSummary.season == season)
        )
    )
    if row is not None:
        return dict(row.payload or {})
    if not backfill:
        return None
    written = write_nation_season_summary(db, nation_id=nation_id, season=season)
    if written is None:
        return None
    db.commit()
    return dict(written.payload or {})
