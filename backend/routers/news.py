"""
FILE GUIDE — News feed & season history
=======================================

API area: Headlines from simulation, archived standings, and honor rolls.

Example URLs:
  GET /api/news?limit=50
  GET /api/history/seasons
  GET /api/history/teams/{team_id}/honors
  GET /api/history/standings/{season}?league=3
  GET /api/history/tournaments/{season}

Who calls it:
  - News.jsx, Home.jsx — recent headlines (scores, tournament champs, milestones).
  - History.jsx, LeagueDetail.jsx (past seasons) — year picker and final tables.
  - Team profile may use honors via `build_team_profile` rather than this router
    directly; `/history/teams/{id}/honors` is available for title counts.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import League, SeasonAward, SimulationResult, Team, TeamSeasonHistory, Tournament, TournamentEntry, TournamentStage
from backend.serializers import team_payload
from backend.sim_clock import format_sim_clock
from backend.storylines import storyline_news_items
from backend.team_records import club_active_for_season, resolve_season
from backend.awards import AWARD_TYPE_LABELS, award_row_sort_key
from backend.tournament_history import build_season_tournament_archive


router = APIRouter(prefix="/api", tags=["news"])


def _clock_from_sim_row(row: SimulationResult, payload: dict) -> dict:
    """Day X, Year Y from a stored sim result — never the wall-clock created_at.

    SIM-511: ``SimulationResult.season`` is authoritative. Rebuild the display
    clock from that season so older payloads whose stored date crossed Dec 31
    cannot leak the next calendar year into the news feed.
    """
    day = payload.get("day")
    if day is None:
        day = payload.get("phase_day")
    year = int(row.season) if row.season is not None else payload.get("year")
    return {
        "day": day,
        "year": year,
        "display_day": format_sim_clock(day, year),
        "season": row.season,
    }


def _champion_news(db: Session, *, limit: int = 50) -> list[dict]:
    rows = db.execute(
        select(TournamentEntry, Tournament, TournamentStage, Team)
        .join(TournamentStage, TournamentStage.id == TournamentEntry.stage_id)
        .join(Tournament, Tournament.id == TournamentStage.tournament_id)
        .join(Team, Team.id == TournamentEntry.team_id)
        .where(TournamentEntry.status == "champion")
        .order_by(Tournament.season.desc(), Tournament.id.desc())
        .limit(limit)
    ).all()

    items: list[dict] = []
    for entry, tournament, stage, team in rows:
        items.append(
            {
                "id": f"champion-{entry.id}",
                "type": "tournament_champion",
                "season": tournament.season,
                "headline": f"{team.name} {team.nick_name} win {tournament.name}",
                "detail": f"{stage.name or stage.stage_type} · {tournament.type}",
                "team": team_payload(team),
                "tournament_id": tournament.id,
                "created_at": None,
            }
        )
    return items


def _season_award_news(db: Session, *, limit: int = 50) -> list[dict]:
    """Fallback honor-roll cards when SimulationResult announcement is missing."""
    rows = list(
        db.scalars(
            select(SeasonAward)
            .where(SeasonAward.tournament_id.is_(None))
            .order_by(SeasonAward.season.desc(), SeasonAward.id.desc())
            .limit(limit)
        ).all()
    )
    if not rows:
        return []
    # Collapse to one card per league+season (matches "one news wire" intent).
    grouped: dict[tuple[int | None, int], list[SeasonAward]] = {}
    for row in rows:
        grouped.setdefault((row.league_id, row.season), []).append(row)

    league_ids = {league_id for league_id, _ in grouped if league_id is not None}
    leagues = {
        league.id: league
        for league in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    } if league_ids else {}
    team_ids = {row.team_id for batch in grouped.values() for row in batch if row.team_id}
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}

    items: list[dict] = []
    for (league_id, season), batch in sorted(grouped.items(), key=lambda item: (-item[0][1], item[0][0] or 0)):
        league = leagues.get(league_id) if league_id else None
        labels = []
        ordered = sorted(batch, key=award_row_sort_key)
        for award in ordered[:6]:
            label = AWARD_TYPE_LABELS.get(award.award_type, award.award_type)
            if award.position:
                label = f"{label} ({award.position})"
            labels.append(label)
        detail = ", ".join(labels)
        if len(batch) > 6:
            detail += f", +{len(batch) - 6} more"
        first_team = teams.get(ordered[0].team_id) if ordered[0].team_id else None
        items.append(
            {
                "id": f"season-awards-{league_id}-{season}",
                "type": "season_awards",
                "season": season,
                "headline": f"{league.name if league else 'League'} {season} awards announced",
                "detail": detail,
                "team": team_payload(first_team, league) if first_team else None,
                "league_id": league_id,
                "created_at": batch[0].created_at.isoformat() if batch[0].created_at else None,
            }
        )
        if len(items) >= limit:
            break
    return items


CHAMPIONSHIP_TYPES = {
    "bracket_champion",
    "tournament_champion",
    "tournament_complete",
    "stage_complete",
    "bracket_round",
    "season_awards",
    "milestone",
}


def _sim_news_items(db: Session, rows: list[SimulationResult]) -> list[dict]:
    highlight_team_ids: set[int] = set()
    for row in rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        for highlight in payload.get("highlights") or []:
            team_id = highlight.get("team_id")
            if team_id is not None:
                highlight_team_ids.add(int(team_id))
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(highlight_team_ids))).all()
    } if highlight_team_ids else {}

    items: list[dict] = []
    for row in rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        highlights = payload.get("highlights") or []
        created_at = row.created_at.isoformat()

        if highlights:
            for index, highlight in enumerate(highlights):
                team_id = highlight.get("team_id")
                team = teams.get(int(team_id)) if team_id is not None else None
                items.append(
                    {
                        "id": f"sim-{row.id}-h{index}",
                        "type": highlight.get("type") or row.result_type or "sim",
                        **_clock_from_sim_row(row, payload),
                        "headline": highlight.get("headline") or row.headline,
                        "detail": highlight.get("detail"),
                        "team": team_payload(team) if team else None,
                        "tournament_id": highlight.get("tournament_id"),
                        "league_id": highlight.get("league_id"),
                        "player_id": highlight.get("player_id"),
                        "game_id": highlight.get("game_id"),
                        "created_at": created_at,
                        "_priority": 0 if highlight.get("type") in CHAMPIONSHIP_TYPES else 1,
                    }
                )
            continue

        items.append(
            {
                "id": f"sim-{row.id}",
                "type": row.result_type or "sim",
                **_clock_from_sim_row(row, payload),
                "headline": row.headline,
                "detail": payload.get("message"),
                "created_at": created_at,
                "_priority": 2,
            }
        )
    return items


# =============================================================================
# News feed
# =============================================================================


@router.get("/news")
def get_news(limit: int = Query(default=40, le=100), db: Session = Depends(get_db)) -> list[dict]:
    """
    Return a blended news feed: sim headlines, tournament champs, and awards.

    Home and News pages show cards with headline, detail line, optional team logo,
    and Day X, Year. Championship-type sim events bubble to the top.
    Regular-season table finishes are not news.
    """
    sim_rows = db.scalars(select(SimulationResult).order_by(desc(SimulationResult.created_at)).limit(limit * 2)).all()
    sim_items = _sim_news_items(db, sim_rows)

    champions = _champion_news(db, limit=limit)
    award_items = _season_award_news(db, limit=limit)
    storyline_items = storyline_news_items(db, limit=limit)

    # Prefer SimulationResult season_awards highlights; drop duplicate static cards.
    sim_award_keys = {
        (item.get("league_id"), item.get("season"))
        for item in sim_items
        if item.get("type") == "season_awards"
    }
    award_items = [
        item
        for item in award_items
        if (item.get("league_id"), item.get("season")) not in sim_award_keys
    ]

    combined = sim_items + champions + award_items + storyline_items
    combined.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    combined.sort(key=lambda item: item.get("_priority", 5))
    for item in combined:
        item.pop("_priority", None)
    # Plain: capped list of uniform news items {id, type, headline, detail, team, ...}.
    return combined[:limit]


# =============================================================================
# Historical seasons & standings
# =============================================================================


@router.get("/history/seasons")
def get_history_seasons(db: Session = Depends(get_db)) -> list[int]:
    """
    Return every season year that has archived data, newest first.

    History page dropdown lists years the user can pick to view final standings.
    Current sim season is always included even if not yet archived.
    Pre-epoch years (before 2000) are never listed — baseball starts at epoch.
    """
    from backend.sim_clock import EPOCH_YEAR

    seasons = set()
    for row in db.scalars(select(TeamSeasonHistory.season).where(TeamSeasonHistory.season >= EPOCH_YEAR)).all():
        seasons.add(row)
    for row in db.scalars(select(Tournament.season).where(Tournament.season >= EPOCH_YEAR)).all():
        seasons.add(row)
    current = resolve_season(db)
    if current is not None and int(current) >= EPOCH_YEAR:
        seasons.add(current)
    # Plain: sorted integer years descending, e.g. [2026, 2025, 2024].
    return sorted(seasons, reverse=True)


@router.get("/history/teams/{team_id}/honors")
def get_team_honors(team_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return title counts and per-season history for a team's trophy case.

    Used when showing league championships won, tournament titles, Postseason II
    (GAC) wins, and a season-by-season W-L / finish / promotion row table.
    """
    team = db.get(Team, team_id)
    if team is None:
        # Plain: empty honors shell when team id is invalid.
        return {"team_id": team_id, "league_titles": 0, "tournament_titles": 0, "seasons": []}

    from backend.sim_clock import EPOCH_YEAR

    league_titles = db.scalar(
        select(func.count(TeamSeasonHistory.id)).where(
            TeamSeasonHistory.team_id == team_id,
            TeamSeasonHistory.final_standing == 1,
            TeamSeasonHistory.season >= EPOCH_YEAR,
        )
    ) or 0

    tournament_titles = db.scalar(
        select(func.count(TournamentEntry.id)).where(
            TournamentEntry.team_id == team_id,
            TournamentEntry.status == "champion",
        )
    ) or 0

    postseason_ii = db.scalar(
        select(func.count(TournamentEntry.id))
        .join(TournamentStage, TournamentStage.id == TournamentEntry.stage_id)
        .join(Tournament, Tournament.id == TournamentStage.tournament_id)
        .where(
            TournamentEntry.team_id == team_id,
            TournamentEntry.status == "champion",
            Tournament.type == "postseason_ii",
        )
    ) or 0

    history = db.scalars(
        select(TeamSeasonHistory)
        .where(
            TeamSeasonHistory.team_id == team_id,
            TeamSeasonHistory.season >= EPOCH_YEAR,
        )
        .order_by(TeamSeasonHistory.season.desc())
    ).all()

    # Plain: counts + team payload + seasons[] with standing and movement flags.
    return {
        "team_id": team_id,
        "team": team_payload(team),
        "league_titles": league_titles,
        "tournament_titles": tournament_titles,
        "postseason_ii_titles": postseason_ii,
        "seasons": [
            {
                "season": row.season,
                "wins": row.wins,
                "losses": row.losses,
                "final_standing": row.final_standing,
                "movement": row.movement,
                "league_id": row.league_id,
            }
            for row in history
        ],
    }


@router.get("/history/standings/{season}")
def get_history_standings(season: int, league: int | None = None, db: Session = Depends(get_db)) -> list[dict]:
    """
    Return frozen end-of-season standings for a past year.

    History and League Detail (viewing a prior season) show final rank, record,
    and promotion/relegation movement for each team. Optional `league` filters
    to one competition.
    """
    query = select(TeamSeasonHistory).where(TeamSeasonHistory.season == season)
    if league is not None:
        query = query.where(TeamSeasonHistory.league_id == league)
    rows = db.scalars(query.order_by(TeamSeasonHistory.final_standing, TeamSeasonHistory.wins.desc())).all()
    payload = []
    for row in rows:
        team = db.get(Team, row.team_id)
        league_row = db.get(League, row.league_id) if row.league_id else None
        if team is None or not club_active_for_season(team, season):
            continue
        payload.append(
            {
                **team_payload(team, league_row),
                # Archived league for this season — not the club's current league after movement.
                "league_id": row.league_id if row.league_id is not None else team.league_id,
                "wins": row.wins,
                "losses": row.losses,
                "win_pct": round(row.wins / max(row.wins + row.losses, 1), 3),
                "final_standing": row.final_standing,
                "movement": row.movement,
                "league_name": league_row.name if league_row else None,
            }
        )
    # Plain: list of teams with archived W-L, finish position, movement label.
    from backend.standings_tiebreak_notes import attach_h2h_to_standings_rows

    return attach_h2h_to_standings_rows(db, payload, season=season)


@router.get("/history/tournaments/{season}")
def get_history_tournaments(season: int, db: Session = Depends(get_db)) -> list[dict]:
    """
    Return completed and in-progress tournaments for one archived season.

    History page shows cup winners beside league standings. Completed rows include
    champion and runner-up; live-year events may appear as in-progress without
    fabricated champions. Almanac links are included only when a snapshot exists.
    """
    return build_season_tournament_archive(db, season)
