"""
FILE GUIDE — team win-loss records
==================================
What this file does:
    Computes wins, losses, runs scored/allowed from finalized games. Club teams
    use league games; national teams use tournament games. Can sync persisted
    Team.wins/losses columns from game results.

Who calls it:
    Standings, team profile, serializers, and seed repair routines.

Key concepts:
    - Season history fallback: uses archived rows when no games played yet.
    - tournament_only: national team records count international games only.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, aliased

from backend.models import (
    CurrentSeasonState,
    Game,
    LeagueSeasonAlmanac,
    NationSeasonSummary,
    PlayerMilestone,
    SeasonAward,
    Team,
    TeamSeasonHistory,
    Tournament,
    TournamentAlmanac,
    YearInReview,
    YearbookSnapshot,
    YearlyReport,
)
from backend.sim_clock import EPOCH_YEAR
from backend.team_scope import club_team_clause, is_national_team


def resolve_season(db: Session, season: int | None = None) -> int:
    """Return explicit season or the current season from game state."""
    if season is not None:
        return season
    state = db.get(CurrentSeasonState, 1)
    return state.season if state else 2000


def club_active_for_season(team: Team, season: int) -> bool:
    """False when an expansion club debuts after this season (they must not show 0-0 a year early)."""
    debut = getattr(team, "debut_season", None)
    if debut is None:
        return True
    return int(debut) <= int(season)


def _apply_game_result(
    wins: dict[int, int],
    losses: dict[int, int],
    *,
    home_team_id: int,
    away_team_id: int,
    home_score: int,
    away_score: int,
    team_ids: set[int] | None = None,
) -> None:
    if team_ids is not None and home_team_id not in team_ids and away_team_id not in team_ids:
        return
    if home_score > away_score:
        wins[home_team_id] += 1
        losses[away_team_id] += 1
    elif away_score > home_score:
        wins[away_team_id] += 1
        losses[home_team_id] += 1


def _records_from_final_games(
    db: Session,
    *,
    season: int,
    league_id: int | None = None,
    team_ids: set[int] | None = None,
    tournament_only: bool = False,
) -> dict[int, tuple[int, int]]:
    wins: dict[int, int] = defaultdict(int)
    losses: dict[int, int] = defaultdict(int)
    query = select(Game).where(
        Game.season == season,
        Game.status == "final",
    )
    if tournament_only:
        query = query.where(Game.league_id.is_(None))
    else:
        # Plain: club standings count regular league games only — never
        # playoff/tournament results or tiebreaker exhibitions that may share league_id.
        query = query.where(Game.league_id.is_not(None), Game.game_type == "regular")
    if league_id is not None:
        query = query.where(Game.league_id == league_id)
    if team_ids is not None:
        query = query.where(or_(Game.home_team_id.in_(team_ids), Game.away_team_id.in_(team_ids)))

    for game in db.scalars(query):
        _apply_game_result(
            wins,
            losses,
            home_team_id=game.home_team_id,
            away_team_id=game.away_team_id,
            home_score=game.home_score or 0,
            away_score=game.away_score or 0,
            team_ids=team_ids,
        )

    ids = team_ids or set(wins.keys()) | set(losses.keys())
    return {team_id: (wins.get(team_id, 0), losses.get(team_id, 0)) for team_id in ids}


def _records_from_season_history(
    db: Session,
    *,
    season: int,
    league_id: int | None = None,
    team_ids: set[int] | None = None,
) -> dict[int, tuple[int, int]] | None:
    query = select(TeamSeasonHistory).where(TeamSeasonHistory.season == season)
    if league_id is not None:
        query = query.where(TeamSeasonHistory.league_id == league_id)

    rows = db.scalars(query).all()
    if not rows:
        return None

    lookup = {row.team_id: (row.wins, row.losses) for row in rows}
    if team_ids is None:
        return lookup
    return {team_id: lookup.get(team_id, (0, 0)) for team_id in team_ids}


def _lookup_has_records(lookup: dict[int, tuple[int, int]], team_ids: set[int] | None) -> bool:
    if team_ids is None:
        return any(record != (0, 0) for record in lookup.values())
    return any(lookup.get(team_id, (0, 0)) != (0, 0) for team_id in team_ids)


def build_team_record_lookup(
    db: Session,
    *,
    season: int | None = None,
    league_id: int | None = None,
    team_ids: set[int] | None = None,
) -> dict[int, tuple[int, int]]:
    """Wins and losses per club team from finalized league games, with season-history fallback."""
    season = resolve_season(db, season)

    lookup = _records_from_final_games(db, season=season, league_id=league_id, team_ids=team_ids)
    if not _lookup_has_records(lookup, team_ids):
        history_lookup = _records_from_season_history(db, season=season, league_id=league_id, team_ids=team_ids)
        if history_lookup is not None and _lookup_has_records(history_lookup, team_ids):
            return history_lookup

    return lookup


def build_division_record_lookup(
    db: Session,
    season: int | None = None,
    league_id: int | None = None,
    division_id: int | None = None,
    team_ids: set[int] | None = None,
) -> dict[int, tuple[int, int]]:
    """Wins and losses from finalized regular-season games between divisional opponents."""
    season = resolve_season(db, season)
    home_team = aliased(Team)
    away_team = aliased(Team)
    query = (
        select(Game)
        .join(home_team, home_team.id == Game.home_team_id)
        .join(away_team, away_team.id == Game.away_team_id)
        .where(
            Game.league_id == league_id,
            Game.season == season,
            Game.status == "final",
            Game.game_type == "regular",
            home_team.division_id.is_not(None),
            home_team.division_id == away_team.division_id,
        )
    )
    if division_id is not None:
        query = query.where(home_team.division_id == division_id)
    if team_ids is not None:
        query = query.where(
            or_(Game.home_team_id.in_(team_ids), Game.away_team_id.in_(team_ids))
        )

    wins: dict[int, int] = defaultdict(int)
    losses: dict[int, int] = defaultdict(int)
    for game in db.scalars(query):
        _apply_game_result(
            wins,
            losses,
            home_team_id=game.home_team_id,
            away_team_id=game.away_team_id,
            home_score=game.home_score or 0,
            away_score=game.away_score or 0,
            team_ids=team_ids,
        )

    ids = team_ids or set(wins) | set(losses)
    return {team_id: (wins.get(team_id, 0), losses.get(team_id, 0)) for team_id in ids}


def build_intl_record_lookup(
    db: Session,
    *,
    season: int | None = None,
    team_ids: set[int] | None = None,
) -> dict[int, tuple[int, int]]:
    """Wins and losses from finalized tournament games for national teams."""
    season = resolve_season(db, season)
    return _records_from_final_games(db, season=season, team_ids=team_ids, tournament_only=True)


def build_intl_career_record_lookup(
    db: Session,
    *,
    team_ids: set[int] | None = None,
) -> dict[int, tuple[int, int, int]]:
    """Career (wins, losses, seasons) from finalized tournament games for national teams.

    National teams never get TeamSeasonHistory rows (season-end archiving only
    covers club teams), so career totals must be recomputed from games.
    """
    wins: dict[int, int] = defaultdict(int)
    losses: dict[int, int] = defaultdict(int)
    seasons: dict[int, set[int]] = defaultdict(set)
    query = select(Game).where(
        Game.status == "final",
        Game.league_id.is_(None),
    )
    if team_ids is not None:
        query = query.where(or_(Game.home_team_id.in_(team_ids), Game.away_team_id.in_(team_ids)))

    for game in db.scalars(query):
        home_score = game.home_score or 0
        away_score = game.away_score or 0
        if home_score == away_score:
            continue
        home_won = home_score > away_score
        winner_id = game.home_team_id if home_won else game.away_team_id
        loser_id = game.away_team_id if home_won else game.home_team_id
        if team_ids is None or winner_id in team_ids:
            wins[winner_id] += 1
            if game.season is not None:
                seasons[winner_id].add(game.season)
        if team_ids is None or loser_id in team_ids:
            losses[loser_id] += 1
            if game.season is not None:
                seasons[loser_id].add(game.season)

    ids = team_ids or set(wins.keys()) | set(losses.keys())
    return {
        team_id: (wins.get(team_id, 0), losses.get(team_id, 0), len(seasons.get(team_id, ())))
        for team_id in ids
    }


def _intl_career_lookup(db: Session) -> dict[int, tuple[int, int, int]]:
    cached = db.info.get("sim545_intl_career")
    if isinstance(cached, dict):
        return cached
    lookup = build_intl_career_record_lookup(db)
    db.info["sim545_intl_career"] = lookup
    return lookup


def build_intl_career_record(db: Session, team_id: int) -> tuple[int, int, int]:
    """Career (wins, losses, seasons) across all finalized tournament games for one national team."""
    return _intl_career_lookup(db).get(team_id, (0, 0, 0))


def _intl_season_records_lookup(db: Session) -> dict[int, dict[int, tuple[int, int]]]:
    """All national-team season W-L, built once so Confirm does not rescan games per nation."""
    cached = db.info.get("sim545_intl_season_records")
    if isinstance(cached, dict):
        return cached
    wins: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    losses: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    query = select(Game).where(
        Game.status == "final",
        Game.league_id.is_(None),
    )
    for game in db.scalars(query):
        if game.season is None:
            continue
        home_score = game.home_score or 0
        away_score = game.away_score or 0
        if home_score == away_score:
            continue
        home_won = home_score > away_score
        winner_id = game.home_team_id if home_won else game.away_team_id
        loser_id = game.away_team_id if home_won else game.home_team_id
        wins[winner_id][int(game.season)] += 1
        losses[loser_id][int(game.season)] += 1
    lookup: dict[int, dict[int, tuple[int, int]]] = {}
    for team_id in set(wins) | set(losses):
        seasons = set(wins.get(team_id, {})) | set(losses.get(team_id, {}))
        lookup[team_id] = {
            season: (wins.get(team_id, {}).get(season, 0), losses.get(team_id, {}).get(season, 0))
            for season in seasons
        }
    db.info["sim545_intl_season_records"] = lookup
    return lookup


def build_intl_season_records_for_team(db: Session, team_id: int) -> dict[int, tuple[int, int]]:
    """Per-season (wins, losses) from finalized international games for one national team."""
    return dict(_intl_season_records_lookup(db).get(int(team_id), {}))


def apply_team_records(teams: list[Team], lookup: dict[int, tuple[int, int]]) -> None:
    """Copy wins/losses from a lookup onto many team objects in memory."""
    for team in teams:
        team.wins, team.losses = lookup.get(team.id, (0, 0))


def apply_team_record(team: Team, lookup: dict[int, tuple[int, int]]) -> None:
    """Copy wins/losses from a lookup onto one team object in memory."""
    team.wins, team.losses = lookup.get(team.id, (0, 0))


def sort_teams_by_record(teams: list[Team]) -> list[Team]:
    """Sort teams best record first (wins desc, losses asc, then name)."""
    return sorted(teams, key=lambda team: (-team.wins, team.losses, team.name, team.nick_name or ""))


def build_team_run_lookup(
    db: Session,
    *,
    season: int | None = None,
    league_id: int | None = None,
    team_ids: set[int] | None = None,
) -> dict[int, tuple[int, int]]:
    """Runs scored and runs allowed per team from finalized league games."""
    season = resolve_season(db, season)
    scored: dict[int, int] = defaultdict(int)
    allowed: dict[int, int] = defaultdict(int)
    query = select(Game).where(
        Game.season == season,
        Game.status == "final",
        Game.league_id.is_not(None),
        Game.game_type == "regular",
    )
    if league_id is not None:
        query = query.where(Game.league_id == league_id)
    if team_ids is not None:
        query = query.where(or_(Game.home_team_id.in_(team_ids), Game.away_team_id.in_(team_ids)))

    for game in db.scalars(query):
        scored[game.home_team_id] += game.home_score or 0
        allowed[game.home_team_id] += game.away_score or 0
        scored[game.away_team_id] += game.away_score or 0
        allowed[game.away_team_id] += game.home_score or 0

    ids = team_ids or set(scored.keys()) | set(allowed.keys())
    return {team_id: (scored.get(team_id, 0), allowed.get(team_id, 0)) for team_id in ids}


def run_fields_for_team(team_id: int, run_lookup: dict[int, tuple[int, int]]) -> dict[str, int]:
    """Build runs_scored, runs_allowed, and run_diff for one team."""
    runs_scored, runs_allowed = run_lookup.get(team_id, (0, 0))
    return {
        "runs_scored": runs_scored,
        "runs_allowed": runs_allowed,
        "run_diff": runs_scored - runs_allowed,
    }


def current_team_record(db: Session, team: Team, *, season: int | None = None) -> tuple[int, int]:
    """Return (wins, losses) for one team in the current or given season."""
    season = resolve_season(db, season)
    if is_national_team(team):
        lookup = build_intl_record_lookup(db, season=season, team_ids={team.id})
    else:
        lookup = build_team_record_lookup(db, season=season, team_ids={team.id})
    return lookup.get(team.id, (0, 0))


def recalculate_team_records_from_games(db: Session, *, season: int | None = None) -> bool:
    """Sync persisted team wins/losses from finalized game results."""
    season = resolve_season(db, season)
    changed = False

    club_teams = db.scalars(select(Team).where(club_team_clause())).all()
    club_lookup = build_team_record_lookup(
        db,
        season=season,
        team_ids={team.id for team in club_teams} if club_teams else set(),
    )
    for team in club_teams:
        next_wins, next_losses = club_lookup.get(team.id, (0, 0))
        if team.wins != next_wins or team.losses != next_losses:
            team.wins = next_wins
            team.losses = next_losses
            changed = True

    national_teams = db.scalars(select(Team).where(Team.league_id.is_(None))).all()
    intl_lookup = build_intl_record_lookup(
        db,
        season=season,
        team_ids={team.id for team in national_teams} if national_teams else set(),
    )
    for team in national_teams:
        next_wins, next_losses = intl_lookup.get(team.id, (0, 0))
        if team.wins != next_wins or team.losses != next_losses:
            team.wins = next_wins
            team.losses = next_losses
            changed = True

    return changed


def cleanup_pre_epoch_history(db: Session) -> bool:
    """Delete archive/history rows for seasons before world epoch (fictional 1999, etc.)."""
    changed = False
    season_tables = (
        TeamSeasonHistory,
        LeagueSeasonAlmanac,
        NationSeasonSummary,
        SeasonAward,
        PlayerMilestone,
        YearInReview,
        YearbookSnapshot,
        YearlyReport,
    )
    for model in season_tables:
        rows = db.scalars(select(model).where(model.season < EPOCH_YEAR)).all()
        if not rows:
            continue
        changed = True
        for row in rows:
            db.delete(row)

    # Drop almanacs for any pre-epoch tournament editions (leave shells; APIs filter them).
    pre_epoch_tournament_ids = list(
        db.scalars(select(Tournament.id).where(Tournament.season < EPOCH_YEAR)).all()
    )
    if pre_epoch_tournament_ids:
        almanacs = db.scalars(
            select(TournamentAlmanac).where(TournamentAlmanac.tournament_id.in_(pre_epoch_tournament_ids))
        ).all()
        if almanacs:
            changed = True
            for almanac in almanacs:
                db.delete(almanac)
    return changed


def cleanup_orphan_team_season_history(db: Session) -> bool:
    """Remove history rows for seasons with no finalized league games (legacy seed backstory).

    Also purges every pre-epoch archive so year 2000 is the first year of baseball.
    """
    changed = cleanup_pre_epoch_history(db)
    game_seasons = {
        season
        for season in db.scalars(select(Game.season).where(Game.league_id.is_not(None)).distinct())
        if season is not None and int(season) >= EPOCH_YEAR
    }
    orphans = db.scalars(
        select(TeamSeasonHistory).where(~TeamSeasonHistory.season.in_(game_seasons) if game_seasons else True)
    ).all()
    if not orphans:
        return changed
    for row in orphans:
        db.delete(row)
    return True
