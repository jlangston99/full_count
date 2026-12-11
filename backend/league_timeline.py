"""
FILE GUIDE — season timeline series for a league (SIM-343)
==========================================================
Builds multi-team season-by-season chart series for League Detail:

  - league: games back from the archived league leader (one series per club)
  - playoffs: placement rank per club
Tournaments / GAC belong on Tournament Detail (SIM-530), not the league page.
Clubs do not play Big XII, so league timelines omit the XII mode (SIM-429).

Who calls it:
  GET /api/leagues/{id}/timeline
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import League, Team, TeamSeasonHistory
from backend.serializers import team_card_payload
from backend.team_timeline import (
    _games_back,
    _leader_row,
    _placement_series,
)


def _teams_for_league(db: Session, league_id: int) -> list[Team]:
    """Current clubs plus any club that archived a season in this league."""
    current = db.scalars(
        select(Team).where(Team.league_id == league_id).order_by(Team.name.asc(), Team.id.asc())
    ).all()
    historical_ids = {
        team_id
        for team_id in db.scalars(
            select(TeamSeasonHistory.team_id)
            .where(TeamSeasonHistory.league_id == league_id)
            .distinct()
        ).all()
    }
    seen = {team.id for team in current}
    extras: list[Team] = []
    missing = historical_ids - seen
    if missing:
        extras = list(
            db.scalars(select(Team).where(Team.id.in_(missing)).order_by(Team.name.asc(), Team.id.asc())).all()
        )
    return list(current) + extras


def _league_series_by_team(db: Session, league_id: int, team_ids: list[int]) -> dict[int, list[dict]]:
    from backend.sim_clock import EPOCH_YEAR

    rows = db.scalars(
        select(TeamSeasonHistory)
        .where(
            TeamSeasonHistory.league_id == league_id,
            TeamSeasonHistory.season >= EPOCH_YEAR,
            TeamSeasonHistory.team_id.in_(team_ids),
        )
        .order_by(TeamSeasonHistory.season.asc(), TeamSeasonHistory.team_id.asc())
    ).all()
    if not rows:
        return {team_id: [] for team_id in team_ids}

    peers_by_season: dict[int, list[TeamSeasonHistory]] = defaultdict(list)
    for row in rows:
        peers_by_season[row.season].append(row)

    leaders = {season: _leader_row(peers) for season, peers in peers_by_season.items()}

    by_team: dict[int, list[dict]] = {team_id: [] for team_id in team_ids}
    for row in rows:
        leader = leaders.get(row.season)
        if leader is None:
            continue
        value = _games_back(row.wins, row.losses, leader.wins, leader.losses)
        if row.final_standing == 1:
            finish = "Champion"
        elif row.final_standing:
            finish = f"#{row.final_standing}"
        else:
            finish = "—"
        by_team.setdefault(row.team_id, []).append(
            {
                "season": row.season,
                "value": value,
                "label": f"{finish} · {value:g} GB",
                "wins": row.wins,
                "losses": row.losses,
                "final_standing": row.final_standing,
                "league_id": row.league_id,
                "team_id": row.team_id,
            }
        )
    return by_team


def _series_mode(
    *,
    key: str,
    label: str,
    y_label: str,
    y_metric: str,
    higher_is_better: bool,
    series: list[dict],
    y_min: float | None = None,
    y_max: float | None = None,
) -> dict:
    return {
        "key": key,
        "label": label,
        "y_label": y_label,
        "y_metric": y_metric,
        "higher_is_better": higher_is_better,
        "y_min": y_min,
        "y_max": y_max,
        "series": series,
    }


def build_league_timeline(db: Session, league_id: int) -> dict | None:
    """Return multi-team chart modes for one league, or None if missing."""
    league = db.get(League, league_id)
    if league is None:
        return None

    teams = _teams_for_league(db, league_id)
    team_ids = [team.id for team in teams]
    team_cards = [team_card_payload(team, league) for team in teams]
    team_by_id = {card["id"]: card for card in team_cards}

    league_points = _league_series_by_team(db, league_id, team_ids) if team_ids else {}

    def _placement_for(categories: set[str]) -> dict[int, list[dict]]:
        return {
            team_id: _placement_series(db, team_id, categories=categories)
            for team_id in team_ids
        }

    playoffs = _placement_for({"league_playoffs"})

    def _pack(points_by_team: dict[int, list[dict]]) -> list[dict]:
        packed = []
        for team_id in team_ids:
            points = points_by_team.get(team_id) or []
            if not points:
                continue
            packed.append(
                {
                    "team_id": team_id,
                    "team": team_by_id.get(team_id),
                    "points": points,
                }
            )
        return packed

    # League + Playoffs only (SIM-530). Club leagues never include XII (SIM-429).
    modes = [
        _series_mode(
            key="league",
            label="League",
            y_label="Games back",
            y_metric="games_back",
            higher_is_better=False,
            series=_pack(league_points),
            y_min=0,
        ),
        _series_mode(
            key="playoffs",
            label="Playoffs",
            y_label="Placement",
            y_metric="placement",
            higher_is_better=False,
            series=_pack(playoffs),
            y_min=1,
        ),
    ]

    default_mode = next((mode["key"] for mode in modes if mode["series"]), "league")

    return {
        "league_id": league_id,
        "league_name": league.name,
        "default_mode": default_mode,
        "teams": team_cards,
        "modes": modes,
    }
