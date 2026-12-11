"""
FILE GUIDE — Nations (countries) & Elo ratings
==============================================

API area: International baseball nations — quality tier, region, logos, Elo
rank, optional rating history, and nation almanac profile (SIM-260).

Example URLs:
  GET /api/nations
  GET /api/nations?include_elo_history=1
  GET /api/nations/elo-extremes
  GET /api/nations/geography-profile?name=Japan
  POST /api/nations
  GET /api/nations/{nation_id}
  GET /api/nations/{nation_id}/profile
  GET /api/nations/{nation_id}/history
  GET /api/nations/{nation_id}/elo-history
  GET /api/nations/{nation_id}/seasons/{season}

Who calls it:
  - Nations.jsx — sortable table of countries with Elo and links to nation pages.
  - NationDetail.jsx — nation almanac dashboard (Elo, YBY, tournament finishes).
  - CreateTournament.jsx, EditTournament.jsx — nation list for entry rules.
  - TeamDetail.jsx — Elo chart via `/api/teams/{id}/elo-history` (delegates to nation).
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.authoring_create import create_nation_from_payload, geography_profile_payload
from backend.database import get_db
from backend.logo_utils import resolve_logo_variants
from backend.models import Nation, Team
from backend.nation_profile import (
    build_nation_history,
    build_nation_profile,
    get_nation_season_summary,
    nation_id_for_national_team,
)
from backend.nation_quality import (
    club_team_rows_for_proximity,
    neighbor_qualities_by_region,
    nation_rows_for_proximity,
    quality_payload,
)
from backend.nation_ratings import all_nation_elo_histories, nation_elo_history, phase_elo_extremes, rating_lookup
from backend.region_data import league_region_for_nation_name
from backend.team_records import build_intl_career_record_lookup
from backend.team_scope import is_national_team
from backend.updates import update_nation_from_payload


router = APIRouter(prefix="/api/nations", tags=["nations"])


def _nation_logo_fields(nation: Nation) -> dict:
    variants = resolve_logo_variants("nations", nation.name, nation.abbreviation)
    main_path = variants.get("main")
    return {
        "logo_path": main_path,
        "logo_paths": variants,
        "logo_missing": not variants,
    }


def _national_team_id_by_name(db: Session) -> dict[str, int]:
    return {
        team.name: team.id
        for team in db.scalars(select(Team)).all()
        if is_national_team(team)
    }


def _proximity_lookup(db: Session) -> dict:
    nations = db.scalars(select(Nation)).all()
    club_teams = db.scalars(select(Team).where(Team.league_id.is_not(None))).all()
    return neighbor_qualities_by_region(
        nation_rows_for_proximity(
            nations,
            league_region_for_name=league_region_for_nation_name,
        ),
        teams=club_team_rows_for_proximity(club_teams),
    )


def _nation_quality_fields(nation: Nation, neighbors_by_id: dict) -> dict:
    region = league_region_for_nation_name(nation.name)
    return quality_payload(
        nation.baseball_quality,
        population=nation.population,
        gdp_per_capita=getattr(nation, "gdp_per_capita", 0) or 0,
        neighbor_stored_qualities=neighbors_by_id.get(nation.id, []),
        include_effective=False,
    ) | {
        "population": nation.population,
        "gdp_per_capita": getattr(nation, "gdp_per_capita", 0) or 0,
        "league_region": region,
        "ai_update_bq": bool(getattr(nation, "ai_update_bq", True)),
        "bq_score": float(getattr(nation, "bq_score", 0.0) or 0.0),
        "bq_last_adjusted_season": getattr(nation, "bq_last_adjusted_season", None),
    }


# =============================================================================
# Nation list
# =============================================================================


@router.get("")
def list_nations(include_elo_history: bool = False, db: Session = Depends(get_db)) -> list[dict]:
    """
    Return all nations sorted by baseball quality, with Elo rank and logos.

    The Nations page shows country name, abbreviation, region, Elo rating/rank,
    career international W-L, and a link to the national team when `team_id` is present.
    """
    ratings = rating_lookup(db)
    histories = all_nation_elo_histories(db) if include_elo_history else {}
    team_id_by_name = _national_team_id_by_name(db)
    intl_records = build_intl_career_record_lookup(
        db,
        team_ids=set(team_id_by_name.values()) if team_id_by_name else set(),
    )
    nations = db.scalars(select(Nation).order_by(Nation.baseball_quality.desc(), Nation.name)).all()
    neighbors_by_id = _proximity_lookup(db)
    payload = []
    for nation in nations:
        quality_fields = _nation_quality_fields(nation, neighbors_by_id)
        team_id = team_id_by_name.get(nation.name)
        wins, losses, _seasons = intl_records.get(team_id, (0, 0, 0)) if team_id else (0, 0, 0)
        row = {
            "id": nation.id,
            "name": nation.name,
            "abbreviation": nation.abbreviation,
            **quality_fields,
            "region": nation.region,
            "team_id": team_id,
            "wins": wins,
            "losses": losses,
            **_nation_logo_fields(nation),
            **ratings.get(
                nation.id,
                {
                    "elo_rating": 1500.0,
                    "elo_rank": None,
                    "elo_games": 0,
                    "legacy_points": 0,
                    "legacy_rank": None,
                },
            ),
        }
        if include_elo_history:
            row["elo_history"] = histories.get(nation.id, {"points": [], "summary": {}})
        payload.append(row)
    # Plain: list of nation rows with ratings, logos, optional full Elo time series.
    return payload


# =============================================================================
# Elo analytics
# =============================================================================


@router.get("/elo-extremes")
def get_elo_extremes(db: Session = Depends(get_db)) -> dict:
    """
    Return highest/lowest Elo nations for the current international phase window.

    Nations page header highlights "hottest" and "coldest" countries so the user
    can spot who gained or lost the most rating recently.
    """
    # Plain: { gainers: [...], losers: [...] } or phase-specific summary blocks.
    return phase_elo_extremes(db)


@router.get("/geography-profile")
def get_geography_profile(name: str = "") -> dict:
    """Return geography defaults when the typed nation name matches a profile."""
    return geography_profile_payload(name)


@router.post("")
def create_nation(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """Create a nation from the compact form and return the nation row, including team_id."""
    nation = create_nation_from_payload(db, payload)
    return get_nation(nation.id, db)


@router.get("/by-team/{team_id}")
def get_nation_by_team(team_id: int, db: Session = Depends(get_db)) -> dict:
    """Resolve a national team shell id to its Nation row (compat redirect helper)."""
    nation_id = nation_id_for_national_team(db, team_id)
    if nation_id is None:
        raise HTTPException(status_code=404, detail="National team nation not found.")
    return get_nation(nation_id, db)


@router.get("/{nation_id}")
def get_nation(nation_id: int, db: Session = Depends(get_db)) -> dict:
    """Return one nation with quality tier and ranking fields."""
    nation = db.get(Nation, nation_id)
    if nation is None:
        raise HTTPException(status_code=404, detail="Nation not found.")
    ratings = rating_lookup(db)
    team_id_by_name = _national_team_id_by_name(db)
    neighbors_by_id = _proximity_lookup(db)
    quality_fields = _nation_quality_fields(nation, neighbors_by_id)
    return {
        "id": nation.id,
        "name": nation.name,
        "abbreviation": nation.abbreviation,
        **quality_fields,
        "region": nation.region,
        "team_id": team_id_by_name.get(nation.name),
        **_nation_logo_fields(nation),
        **ratings.get(
            nation.id,
            {
                "elo_rating": 1500.0,
                "elo_rank": None,
                "elo_games": 0,
                "legacy_points": 0,
                "legacy_rank": None,
            },
        ),
    }


@router.get("/{nation_id}/profile")
def get_nation_profile(nation_id: int, db: Session = Depends(get_db)) -> dict:
    """Nation almanac dashboard: Elo, résumé boxes, YBY intl line, tournament finishes."""
    profile = build_nation_profile(db, nation_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Nation not found.")
    return profile


@router.get("/{nation_id}/history")
def get_nation_history(nation_id: int, db: Session = Depends(get_db)) -> dict:
    """Year-by-year national-team W-L and tournament placements."""
    history = build_nation_history(db, nation_id)
    if history is None:
        raise HTTPException(status_code=404, detail="Nation not found.")
    return history


@router.get("/{nation_id}/seasons/{season}")
def get_nation_season(nation_id: int, season: int, db: Session = Depends(get_db)) -> dict:
    """Frozen (or backfilled) nation season summary snapshot."""
    if db.get(Nation, nation_id) is None:
        raise HTTPException(status_code=404, detail="Nation not found.")
    payload = get_nation_season_summary(db, nation_id=nation_id, season=season, backfill=True)
    if payload is None:
        raise HTTPException(status_code=404, detail="Nation season summary not found.")
    return payload


@router.patch("/{nation_id}")
def patch_nation(nation_id: int, payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """Update nation fields (notably baseball_quality 0–6)."""
    nation = update_nation_from_payload(db, nation_id, payload)
    ratings = rating_lookup(db)
    team_id_by_name = _national_team_id_by_name(db)
    neighbors_by_id = _proximity_lookup(db)
    quality_fields = _nation_quality_fields(nation, neighbors_by_id)
    return {
        "id": nation.id,
        "name": nation.name,
        "abbreviation": nation.abbreviation,
        **quality_fields,
        "region": nation.region,
        "team_id": team_id_by_name.get(nation.name),
        **_nation_logo_fields(nation),
        **ratings.get(
            nation.id,
            {
                "elo_rating": 1500.0,
                "elo_rank": None,
                "elo_games": 0,
                "legacy_points": 0,
                "legacy_rank": None,
            },
        ),
    }


@router.get("/{nation_id}/elo-history")
def get_nation_elo_history(nation_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return Elo rating points over time for one nation (for charts).

    If the nation id is unknown, returns empty points so the chart shows a flat
    "no data" state instead of an error page.
    """
    nation = db.get(Nation, nation_id)
    if nation is None:
        # Plain: safe empty chart payload when nation not found.
        return {"points": [], "summary": {}}
    # Plain: { points: [{date, elo, rank}], summary: {peak, current, ...} }.
    return nation_elo_history(db, nation_id)
