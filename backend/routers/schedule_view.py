"""
FILE GUIDE — Cross-competition schedule view (SIM-507)
======================================================

API area: Commissioner schedule slate across leagues and tournaments.

Example URLs:
  GET /api/schedule?season=2000
  GET /api/schedule?season=2000&date=2000-06-15&league_id=1
  GET /api/schedule?season=2000&team_id=12&tournament_id=3

Who calls it:
  - Schedule.jsx — date-oriented slate with competition/team filters.
    Auto (no date) on the live season returns an upcoming window so scheduled
    league games appear without picking each future day.

Read-only: does not generate schedules, touch the sim clock, or alter .sim schema.
Series grouping metadata is attached only from TournamentGame bracket slots.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import CurrentSeasonState, Game, League, Tournament, TournamentGame
from backend.serializers import game_payloads


router = APIRouter(prefix="/api/schedule", tags=["schedule"])


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD.") from exc


def _authoritative_series_id(link: TournamentGame | None) -> str | None:
    """Series identity only when a bracket slot and series game number exist."""
    if link is None:
        return None
    if not link.bracket_slot or link.series_game_number is None:
        return None
    return f"stage:{link.stage_id}:slot:{link.bracket_slot}"


def _competition_fields(
    game: Game,
    leagues: dict[int, League],
    tournaments: dict[int, Tournament],
) -> dict:
    if game.tournament_id and game.tournament_id in tournaments:
        tournament = tournaments[game.tournament_id]
        return {
            "competition_kind": "tournament",
            "competition_id": tournament.id,
            "competition_name": tournament.name,
        }
    if game.league_id and game.league_id in leagues:
        league = leagues[game.league_id]
        return {
            "competition_kind": "league",
            "competition_id": league.id,
            "competition_name": league.name,
        }
    return {
        "competition_kind": None,
        "competition_id": None,
        "competition_name": None,
    }


# Cap Auto/upcoming slate so cross-league days stay responsive.
_UPCOMING_GAME_LIMIT = 96


def _current_season_anchor(
    *,
    season: int,
    state: CurrentSeasonState | None,
) -> date | None:
    if (
        state is not None
        and int(state.season) == int(season)
        and state.current_date is not None
    ):
        return state.current_date
    return None


@router.get("")
def get_cross_competition_schedule(
    season: int = Query(..., description="Season year to browse (required for isolation)."),
    date: str | None = Query(default=None, description="ISO date YYYY-MM-DD."),
    league_id: int | None = Query(default=None),
    team_id: int | None = Query(default=None),
    tournament_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """
    Return schedule games across competitions for a single season.

    Explicit ``date`` → that day's slate. Auto (no date) on the live season →
    upcoming window from the sim clock forward (includes scheduled league games).
    Historical Auto falls back to the first available day.

    Filters are AND-combined. Series fields are filled only from authoritative
    TournamentGame bracket metadata — regular-season games stay ungrouped.
    """
    requested_date = _parse_iso_date(date)
    filters = [Game.season == season]
    if league_id is not None:
        filters.append(Game.league_id == league_id)
    if tournament_id is not None:
        filters.append(Game.tournament_id == tournament_id)
    if team_id is not None:
        filters.append((Game.home_team_id == team_id) | (Game.away_team_id == team_id))

    available_dates = list(
        db.scalars(select(Game.date).where(*filters).distinct().order_by(Game.date)).all()
    )
    state = db.get(CurrentSeasonState, 1)
    anchor = _current_season_anchor(season=season, state=state)

    games: list[Game] = []
    view_date: date | None = None
    view_mode = "day"

    if requested_date is not None:
        view_date = requested_date
        games = list(
            db.scalars(
                select(Game)
                .where(*filters, Game.date == view_date)
                .order_by(Game.date, Game.id)
            ).all()
        )
    elif anchor is not None:
        # Live season Auto: show today + future scheduled (league/tournament).
        view_mode = "upcoming"
        view_date = anchor
        games = list(
            db.scalars(
                select(Game)
                .where(*filters, Game.date >= anchor)
                .order_by(Game.date, Game.id)
                .limit(_UPCOMING_GAME_LIMIT)
            ).all()
        )
    elif available_dates:
        view_date = available_dates[0]
        games = list(
            db.scalars(
                select(Game)
                .where(*filters, Game.date == view_date)
                .order_by(Game.date, Game.id)
            ).all()
        )

    payloads = game_payloads(db, games, include_park_details=False)
    game_ids = [game.id for game in games]
    links = {
        link.game_id: link
        for link in db.scalars(
            select(TournamentGame).where(TournamentGame.game_id.in_(game_ids))
        ).all()
    } if game_ids else {}

    league_ids = {game.league_id for game in games if game.league_id is not None}
    tournament_ids = {game.tournament_id for game in games if game.tournament_id is not None}
    leagues = {
        league.id: league
        for league in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    } if league_ids else {}
    tournaments = {
        tournament.id: tournament
        for tournament in db.scalars(
            select(Tournament).where(Tournament.id.in_(tournament_ids))
        ).all()
    } if tournament_ids else {}

    enriched = []
    for game, payload in zip(games, payloads):
        link = links.get(game.id)
        series_id = _authoritative_series_id(link)
        enriched.append(
            {
                **payload,
                **_competition_fields(game, leagues, tournaments),
                "series_id": series_id,
                "series_game_number": link.series_game_number if link is not None else None,
                "bracket_slot": link.bracket_slot if link is not None else None,
            }
        )

    return {
        "season": season,
        "date": view_date.isoformat() if view_date else None,
        "view_mode": view_mode,
        "available_dates": [row.isoformat() for row in available_dates],
        "filters": {
            "league_id": league_id,
            "team_id": team_id,
            "tournament_id": tournament_id,
            "date": requested_date.isoformat() if requested_date else None,
        },
        "games": enriched,
    }
