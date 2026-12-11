"""
FILE GUIDE — Standings & statistical leaderboards
=================================================

API area: Cross-league or single-league standings and batting/pitching ranks.

Example URLs:
  GET /api/standings?season=2026&league=3
  GET /api/leaderboards/batting?stat=ops_plus&seasons=2025,2026&include_league=true
  GET /api/leaderboards/pitching?stat=era_plus&min_ip=5&include_tournament=true&limit=100&offset=0
  GET /api/leaderboards/batting?split=home&from_date=2000-04-01&to_date=2000-04-30

Who calls it:
  - Standings.jsx, Home.jsx — division tables and win-column snippets.
  - Leaderboards.jsx — hitting/pitching leader columns with filters + pagination.
  - LeagueDetail.jsx uses `/api/leagues/{id}/standings` instead when scoped to
    one league with relegation zones; this router powers the global Standings page.
"""

from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.park_adjustment import apply_park_adjustment, scalars_for_teams
from backend.models import (
    BoxScoreLinePlayer,
    Game,
    League,
    Player,
    PlayerSeasonStats,
    PlayerSplitStats,
    PlayerTournamentStats,
    RelegationRule,
    Team,
    Tournament,
)
from backend.serializers import structure_lookups, team_payload, team_structure_fields
from backend.standings_zones import build_standings_payload
from backend.club_power_ratings import attach_power_ratings
from backend.stats_metrics import (
    AggregatedPlayerStats,
    batting_leaderboard_payload,
    batting_woba,
    pitching_leaderboard_payload,
    sort_leaderboard_rows,
)
from backend.team_records import apply_team_records, build_team_record_lookup, build_team_run_lookup, club_active_for_season, resolve_season, run_fields_for_team, sort_teams_by_record
from backend.team_scope import club_team_clause


SPLIT_TOKEN_MAP = {
    "home": ("home_away", "home"),
    "away": ("home_away", "away"),
    "vsL": ("vs_hand", "L"),
    "vsR": ("vs_hand", "R"),
}


def _leaderboard_team_fields(db: Session, team: Team | None) -> dict:
    if team is None:
        return {"team": None, "team_abbreviation": None, "team_name": None}
    payload = team_payload(team)
    return {
        "team": payload,
        "team_abbreviation": payload["abbreviation"],
        "team_name": f"{team.name} {team.nick_name}",
        "abbreviation": payload["abbreviation"],
        "city": payload["city"],
        "country": payload["country"],
        "city_geography_match": payload["city_geography_match"],
        "region_abbreviation": payload.get("region_abbreviation"),
        "country_abbreviation": payload.get("country_abbreviation"),
        "is_national": payload["is_national"],
    }


def _parse_seasons(db: Session, seasons: str | None, season: int | None) -> list[int]:
    """Parse comma-separated seasons=, falling back to single season= or current."""
    if seasons:
        parsed = sorted(
            {int(part.strip()) for part in seasons.split(",") if part.strip().lstrip("-").isdigit()},
            reverse=True,
        )
        if parsed:
            return parsed
    return [resolve_season(db, season)]


def _parse_id_list(raw: str | None) -> list[int] | None:
    """Parse comma-separated integer ids; None means no explicit filter."""
    if raw is None or raw.strip() == "":
        return None
    values = sorted({int(part.strip()) for part in raw.split(",") if part.strip().lstrip("-").isdigit()})
    return values or None


def _parse_optional_date(raw: str | None) -> date | None:
    if not raw or not str(raw).strip():
        return None
    text = str(raw).strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        try:
            return datetime.strptime(text[:10], "%Y-%m-%d").date()
        except ValueError:
            return None


def _paginate(
    rows: list[dict],
    *,
    limit: int,
    offset: int,
    filter_note: str | None = None,
    park_adjusted: bool = False,
) -> dict:
    total = len(rows)
    start = max(0, offset)
    end = start + max(0, limit)
    payload = {
        "items": rows[start:end],
        "total": total,
        "limit": limit,
        "offset": start,
    }
    if filter_note:
        payload["filter_note"] = filter_note
    if park_adjusted:
        payload["park_adjusted"] = True
    return payload


def _apply_leader_park_scalars(db: Session, leaders: list[dict], teams: dict, *, park_adjusted: bool) -> None:
    """Stamp each row with a home/road scalar. Adjust rate stats only when requested."""
    scalars = scalars_for_teams(db, teams)
    for row in leaders:
        team_id = row.get("team_id")
        row["park_scalar"] = scalars.get(team_id, 1.0) if team_id else 1.0
        if park_adjusted:
            apply_park_adjustment(row)


def _resolve_split(split: str | None) -> tuple[str, str] | None:
    if not split:
        return None
    return SPLIT_TOKEN_MAP.get(split)


router = APIRouter(prefix="/api", tags=["stats"])


# =============================================================================
# Standings
# =============================================================================


@router.get("/standings")
def get_standings(
    league: int | None = None,
    season: int | None = None,
    db: Session = Depends(get_db),
) -> list[dict]:
    """
    Return club team standings for a season, optionally filtered to one league.

    Standings page shows W-L, win%, games back, runs for/against. Both single-
    league and all-leagues responses include live spot_marker (X/WC) plus zone
    metadata from build_standings_payload so club-name suffixes work in By League.
    """
    resolved_season = resolve_season(db, season)
    query = select(Team).where(club_team_clause())
    if league is not None:
        query = query.where(Team.league_id == league)
    teams = [
        team
        for team in db.scalars(query).all()
        if club_active_for_season(team, resolved_season)
    ]
    record_lookup = build_team_record_lookup(
        db,
        season=resolved_season,
        league_id=league,
        team_ids={team.id for team in teams},
    )
    apply_team_records(teams, record_lookup)
    run_lookup = build_team_run_lookup(
        db,
        season=resolved_season,
        league_id=league,
        team_ids={team.id for team in teams},
    )
    teams = sort_teams_by_record(teams)
    division_lookup, subleague_lookup = structure_lookups(db, teams)

    # Group by league so both single-league and all-leagues paths share
    # build_standings_payload (spot_marker / advancement / zones). SIM-369 UAT:
    # By League (all leagues) previously omitted spot_marker entirely.
    if league is not None:
        if db.get(League, league) is None:
            return []
        grouped: dict[int | None, list[Team]] = {league: teams}
    else:
        grouped = {}
        for team in teams:
            grouped.setdefault(team.league_id, []).append(team)

    payload: list[dict] = []
    for league_id, league_teams in grouped.items():
        league_teams = sort_teams_by_record(league_teams)
        league_row = db.get(League, league_id) if league_id else None
        if league_row is None:
            # Orphan clubs with no league — no playoff/WC spot metadata.
            leader = league_teams[0] if league_teams else None
            for team in league_teams:
                games_back = (
                    0
                    if leader is None
                    else round(((leader.wins - team.wins) + (team.losses - leader.losses)) / 2, 1)
                )
                payload.append(
                    {
                        **team_payload(team, None),
                        **team_structure_fields(
                            team, division_lookup=division_lookup, subleague_lookup=subleague_lookup
                        ),
                        **run_fields_for_team(team.id, run_lookup),
                        "win_pct": round(team.wins / max(team.wins + team.losses, 1), 3),
                        "games_back": games_back,
                        "league_name": None,
                        "spot_marker": None,
                    }
                )
            continue

        rules = db.scalars(
            select(RelegationRule).where(RelegationRule.from_league_id == league_id)
        ).all()

        def base_row(team: Team, games_back: float, *, _league_row: League = league_row) -> dict:
            return {
                **team_payload(team, _league_row),
                **team_structure_fields(
                    team, division_lookup=division_lookup, subleague_lookup=subleague_lookup
                ),
                **run_fields_for_team(team.id, run_lookup),
                "win_pct": round(team.wins / max(team.wins + team.losses, 1), 3),
                "games_back": games_back,
                "league_name": _league_row.name,
            }

        payload.extend(
            build_standings_payload(
                db,
                league_row,
                league_teams,
                rules,
                division_lookup=division_lookup,
                subleague_lookup=subleague_lookup,
                base_row_builder=base_row,
                season=resolved_season,
            )
        )

    from backend.standings_tiebreak_notes import attach_h2h_to_standings_rows

    return attach_power_ratings(
        db,
        attach_h2h_to_standings_rows(db, payload, season=resolved_season),
        league_id=league,
    )


# =============================================================================
# Shared leaderboard loading
# =============================================================================


def _national_tournament_clause():
    """National-team events: explicit team source, or international type."""
    return or_(Tournament.team_source == "national", Tournament.type == "international")


def _scoped_tournament_ids(
    db: Session,
    *,
    national: bool,
    tournament_ids: list[int] | None,
) -> list[int]:
    """Tournament ids in one competition bucket, optionally intersected with a filter."""
    clause = _national_tournament_clause()
    query = select(Tournament.id).where(clause if national else ~clause)
    if tournament_ids is not None:
        query = query.where(Tournament.id.in_(tournament_ids))
    return [int(row) for row in db.scalars(query).all()]


def _load_aggregated_stats(
    db: Session,
    *,
    seasons: list[int],
    include_league: bool,
    include_tournament: bool,
    include_nt: bool,
    split_competitions: bool,
    pitcher_positions: bool,
    league_ids: list[int] | None,
    tournament_ids: list[int] | None,
    position: str | None,
) -> list[tuple[AggregatedPlayerStats, Player]]:
    """Load and merge season/tournament stats for qualified hitters or pitchers."""
    from backend.two_way import leaderboard_position_filter

    position_filter = leaderboard_position_filter(pitcher_positions=pitcher_positions)
    bags: dict[int, AggregatedPlayerStats] = {}
    players: dict[int, Player] = {}

    if include_league:
        query = (
            select(PlayerSeasonStats, Player)
            .join(Player, Player.id == PlayerSeasonStats.player_id)
            .where(
                position_filter,
                PlayerSeasonStats.season.in_(seasons),
            )
        )
        if league_ids is not None:
            query = query.join(Team, Team.id == PlayerSeasonStats.team_id).where(Team.league_id.in_(league_ids))
        if position:
            query = query.where(Player.position == position)
        for stats_row, player in db.execute(query).all():
            bag = bags.get(player.id)
            if bag is None:
                bag = AggregatedPlayerStats()
                bags[player.id] = bag
                players[player.id] = player
            bag.absorb(stats_row, season=stats_row.season)

    def _absorb_tournament(id_filter: list[int] | None) -> None:
        query = (
            select(PlayerTournamentStats, Player)
            .join(Player, Player.id == PlayerTournamentStats.player_id)
            .where(
                position_filter,
                PlayerTournamentStats.season.in_(seasons),
            )
        )
        if id_filter is not None:
            if not id_filter:
                return
            query = query.where(PlayerTournamentStats.tournament_id.in_(id_filter))
        if position:
            query = query.where(Player.position == position)
        for stats_row, player in db.execute(query).all():
            bag = bags.get(player.id)
            if bag is None:
                bag = AggregatedPlayerStats()
                bags[player.id] = bag
                players[player.id] = player
            bag.absorb(stats_row, season=stats_row.season)

    if split_competitions:
        if include_tournament:
            _absorb_tournament(_scoped_tournament_ids(db, national=False, tournament_ids=tournament_ids))
        if include_nt:
            _absorb_tournament(_scoped_tournament_ids(db, national=True, tournament_ids=tournament_ids))
    elif include_tournament:
        _absorb_tournament(tournament_ids)

    rows: list[tuple[AggregatedPlayerStats, Player]] = []
    for player_id, bag in bags.items():
        bag.finalize()
        rows.append((bag, players[player_id]))
    return rows


def _load_split_stats(
    db: Session,
    *,
    seasons: list[int],
    split_type: str,
    split_value: str,
    pitcher_positions: bool,
    position: str | None,
) -> list[tuple[AggregatedPlayerStats, Player]]:
    """Load stored season split lines (home/away or vs L/R) — never re-sim."""
    from backend.two_way import leaderboard_position_filter

    position_filter = leaderboard_position_filter(pitcher_positions=pitcher_positions)
    query = (
        select(PlayerSplitStats, Player)
        .join(Player, Player.id == PlayerSplitStats.player_id)
        .where(
            position_filter,
            PlayerSplitStats.season.in_(seasons),
            PlayerSplitStats.split_type == split_type,
            PlayerSplitStats.split_value == split_value,
        )
    )
    if position:
        query = query.where(Player.position == position)

    bags: dict[int, AggregatedPlayerStats] = {}
    players: dict[int, Player] = {}
    for stats_row, player in db.execute(query).all():
        bag = bags.get(player.id)
        if bag is None:
            bag = AggregatedPlayerStats()
            bags[player.id] = bag
            players[player.id] = player
        bag.absorb(stats_row, season=stats_row.season)
        # Optional pitching extras on split rows (rarely populated for batters).
        bag.h += int(getattr(stats_row, "h_allowed", 0) or 0)
        bag.so += int(getattr(stats_row, "so_pitched", 0) or 0)
        bag.bb += int(getattr(stats_row, "bb_allowed", 0) or 0)

    rows: list[tuple[AggregatedPlayerStats, Player]] = []
    for player_id, bag in bags.items():
        bag.finalize()
        rows.append((bag, players[player_id]))
    return rows


def _load_box_score_stats(
    db: Session,
    *,
    seasons: list[int],
    include_league: bool,
    include_tournament: bool,
    include_nt: bool,
    split_competitions: bool,
    pitcher_positions: bool,
    league_ids: list[int] | None,
    tournament_ids: list[int] | None,
    position: str | None,
    from_date: date | None,
    to_date: date | None,
    home_away: str | None,
) -> list[tuple[AggregatedPlayerStats, Player]]:
    """Aggregate stored box-score lines in a date window (no re-sim)."""
    from backend.two_way import leaderboard_position_filter

    position_filter = leaderboard_position_filter(pitcher_positions=pitcher_positions)
    query = (
        select(BoxScoreLinePlayer, Game, Player)
        .join(Game, Game.id == BoxScoreLinePlayer.game_id)
        .join(Player, Player.id == BoxScoreLinePlayer.player_id)
        .where(
            position_filter,
            Game.status == "final",
            Game.season.in_(seasons),
            BoxScoreLinePlayer.is_pitcher.is_(bool(pitcher_positions)),
        )
    )
    if from_date is not None:
        query = query.where(Game.date >= from_date)
    if to_date is not None:
        query = query.where(Game.date <= to_date)
    if position:
        query = query.where(Player.position == position)

    competition_clauses = []
    if include_league:
        league_clause = Game.tournament_id.is_(None)
        if league_ids is not None:
            league_clause = league_clause & Game.league_id.in_(league_ids)
        competition_clauses.append(league_clause)
    if split_competitions:
        if include_tournament:
            club_ids = _scoped_tournament_ids(db, national=False, tournament_ids=tournament_ids)
            if club_ids:
                competition_clauses.append(Game.tournament_id.in_(club_ids))
        if include_nt:
            nt_ids = _scoped_tournament_ids(db, national=True, tournament_ids=tournament_ids)
            if nt_ids:
                competition_clauses.append(Game.tournament_id.in_(nt_ids))
    elif include_tournament:
        tourney_clause = Game.tournament_id.is_not(None)
        if tournament_ids is not None:
            tourney_clause = tourney_clause & Game.tournament_id.in_(tournament_ids)
        competition_clauses.append(tourney_clause)
    if not competition_clauses:
        return []
    query = query.where(or_(*competition_clauses))

    bags: dict[int, AggregatedPlayerStats] = {}
    players: dict[int, Player] = {}
    for line, game, player in db.execute(query).all():
        if home_away == "home" and line.team_id != game.home_team_id:
            continue
        if home_away == "away" and line.team_id == game.home_team_id:
            continue
        bag = bags.get(player.id)
        if bag is None:
            bag = AggregatedPlayerStats()
            bags[player.id] = bag
            players[player.id] = player
        bag.absorb_box_line(line, season=game.season, team_id=line.team_id)

    rows: list[tuple[AggregatedPlayerStats, Player]] = []
    for player_id, bag in bags.items():
        bag.finalize()
        rows.append((bag, players[player_id]))
    return rows


def _resolve_competition_filters(
    *,
    league: int | None,
    leagues: str | None,
    tournaments: str | None,
) -> tuple[list[int] | None, list[int] | None]:
    """Combine legacy single league= with multi leagues=/tournaments= filters."""
    league_ids = _parse_id_list(leagues)
    if league is not None:
        league_ids = [int(league)] if league_ids is None else sorted({*league_ids, int(league)})
    tournament_ids = _parse_id_list(tournaments)
    return league_ids, tournament_ids


def _load_leaderboard_rows(
    db: Session,
    *,
    seasons: list[int],
    include_league: bool,
    include_tournament: bool,
    include_nt: bool = False,
    split_competitions: bool = False,
    pitcher_positions: bool,
    league_ids: list[int] | None,
    tournament_ids: list[int] | None,
    position: str | None,
    split: str | None,
    from_date: date | None,
    to_date: date | None,
) -> tuple[list[tuple[AggregatedPlayerStats, Player]], str | None]:
    """Choose season / split / box-score source based on filter combo."""
    if split and split not in SPLIT_TOKEN_MAP:
        return [], f"Unknown split “{split}”. Use home, away, vsL, or vsR."

    resolved = _resolve_split(split)
    if resolved and (from_date or to_date) and resolved[0] == "vs_hand":
        return [], (
            "vs L/R splits are season totals and cannot be combined with a date range. "
            "Clear from_date/to_date or use home/away."
        )

    if from_date and to_date and from_date > to_date:
        return [], "from_date is after to_date."

    if from_date or to_date:
        home_away = resolved[1] if resolved and resolved[0] == "home_away" else None
        return (
            _load_box_score_stats(
                db,
                seasons=seasons,
                include_league=include_league,
                include_tournament=include_tournament,
                include_nt=include_nt,
                split_competitions=split_competitions,
                pitcher_positions=pitcher_positions,
                league_ids=league_ids,
                tournament_ids=tournament_ids,
                position=position,
                from_date=from_date,
                to_date=to_date,
                home_away=home_away,
            ),
            None,
        )

    if resolved:
        # Stored split lines cover all games in the season (league + tournament).
        return (
            _load_split_stats(
                db,
                seasons=seasons,
                split_type=resolved[0],
                split_value=resolved[1],
                pitcher_positions=pitcher_positions,
                position=position,
            ),
            None,
        )

    return (
        _load_aggregated_stats(
            db,
            seasons=seasons,
            include_league=include_league,
            include_tournament=include_tournament,
            include_nt=include_nt,
            split_competitions=split_competitions,
            pitcher_positions=pitcher_positions,
            league_ids=league_ids,
            tournament_ids=tournament_ids,
            position=position,
        ),
        None,
    )


# =============================================================================
# Batting leaderboard
# =============================================================================


@router.get("/leaderboards/batting")
def get_batting_leaderboard(
    league: int | None = None,
    season: int | None = None,
    seasons: str | None = None,
    leagues: str | None = None,
    tournaments: str | None = None,
    include_league: bool = Query(default=True),
    include_tournament: bool = Query(default=False),
    include_nt: bool = Query(default=False, description="National-team tournaments when split_competitions is set"),
    split_competitions: bool = Query(
        default=False,
        description="When true, include_tournament is club events and include_nt is national-team events",
    ),
    position: str | None = None,
    split: str | None = Query(default=None, description="home | away | vsL | vsR"),
    from_date: str | None = Query(default=None, description="ISO date YYYY-MM-DD inclusive"),
    to_date: str | None = Query(default=None, description="ISO date YYYY-MM-DD inclusive"),
    stat: str = Query(default="ops_plus"),
    park_adjusted: bool = Query(default=False, description="Adjust rate stats with a simple home/road park scalar"),
    min_pa: int = Query(default=1, ge=0),
    limit: int = Query(default=100, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict:
    """
    Return hitters ranked by a chosen stat for one or more seasons.

    Supports league and/or tournament sources, PA minimum, split and date filters,
    and limit/offset pagination. Counting stats are summed across selected sources;
    rate stats are recomputed from the combined totals. Never re-sims games.
    """
    parsed_from = _parse_optional_date(from_date)
    parsed_to = _parse_optional_date(to_date)
    using_split = bool(split)

    nt_on = split_competitions and include_nt
    if not include_league and not include_tournament and not nt_on and not using_split:
        if not (parsed_from or parsed_to):
            return _paginate([], limit=limit, offset=offset)
        return _paginate([], limit=limit, offset=offset)

    resolved_seasons = _parse_seasons(db, seasons, season)
    league_ids, tournament_ids = _resolve_competition_filters(
        league=league,
        leagues=leagues,
        tournaments=tournaments,
    )
    using_stored_split = using_split and not (parsed_from or parsed_to)
    if tournament_ids and not split_competitions:
        include_tournament = True
    rows, filter_note = _load_leaderboard_rows(
        db,
        seasons=resolved_seasons,
        include_league=True if using_stored_split else include_league,
        include_tournament=False if using_stored_split else include_tournament,
        include_nt=False if using_stored_split else include_nt,
        split_competitions=split_competitions,
        pitcher_positions=False,
        league_ids=league_ids,
        tournament_ids=tournament_ids,
        position=position,
        split=split,
        from_date=parsed_from,
        to_date=parsed_to,
    )
    if filter_note:
        return _paginate([], limit=limit, offset=offset, filter_note=filter_note)
    if min_pa > 0:
        rows = [(stats_row, player) for stats_row, player in rows if stats_row.pa >= min_pa]

    team_ids = {stats_row.team_id for stats_row, _player in rows if stats_row.team_id}
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}

    leaders = []
    # Season-relative baselines from the loaded cohort (SIM-38).
    ops_values = [float(stats_row.ops or 0) for stats_row, _ in rows if (stats_row.pa or 0) >= max(1, min_pa)]
    woba_values = [batting_woba(stats_row) for stats_row, _ in rows if (stats_row.pa or 0) >= max(1, min_pa)]
    league_ops = (sum(ops_values) / len(ops_values)) if ops_values else 0.720
    league_woba = (sum(woba_values) / len(woba_values)) if woba_values else 0.320
    for stats_row, player in rows:
        team = teams.get(stats_row.team_id) if stats_row.team_id else None
        leaders.append(
            batting_leaderboard_payload(
                stats_row,
                player,
                _leaderboard_team_fields(db, team),
                league_ops=league_ops,
                league_woba=league_woba,
            )
        )
    _apply_leader_park_scalars(db, leaders, teams, park_adjusted=park_adjusted)
    leaders = sort_leaderboard_rows(leaders, stat, ascending=False)
    return _paginate(leaders, limit=limit, offset=offset, park_adjusted=park_adjusted)


# =============================================================================
# Pitching leaderboard
# =============================================================================


@router.get("/leaderboards/pitching")
def get_pitching_leaderboard(
    league: int | None = None,
    season: int | None = None,
    seasons: str | None = None,
    leagues: str | None = None,
    tournaments: str | None = None,
    include_league: bool = Query(default=True),
    include_tournament: bool = Query(default=False),
    include_nt: bool = Query(default=False, description="National-team tournaments when split_competitions is set"),
    split_competitions: bool = Query(
        default=False,
        description="When true, include_tournament is club events and include_nt is national-team events",
    ),
    position: str | None = None,
    split: str | None = Query(default=None, description="home | away | vsL | vsR"),
    from_date: str | None = Query(default=None, description="ISO date YYYY-MM-DD inclusive"),
    to_date: str | None = Query(default=None, description="ISO date YYYY-MM-DD inclusive"),
    stat: str = Query(default="era_plus"),
    park_adjusted: bool = Query(default=False, description="Adjust rate stats with a simple home/road park scalar"),
    min_ip: float = Query(default=1.0, ge=0),
    limit: int = Query(default=100, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict:
    """
    Return pitchers ranked by a chosen stat for one or more seasons.

    Supports league and/or tournament sources, IP minimum, split and date filters,
    and limit/offset pagination. Lower-is-better rate stats (ERA, WHIP, etc.) sort ascending.
    """
    parsed_from = _parse_optional_date(from_date)
    parsed_to = _parse_optional_date(to_date)
    using_split = bool(split)

    nt_on = split_competitions and include_nt
    if not include_league and not include_tournament and not nt_on and not using_split:
        return _paginate([], limit=limit, offset=offset)

    resolved_seasons = _parse_seasons(db, seasons, season)
    league_ids, tournament_ids = _resolve_competition_filters(
        league=league,
        leagues=leagues,
        tournaments=tournaments,
    )
    using_stored_split = using_split and not (parsed_from or parsed_to)
    if tournament_ids and not split_competitions:
        include_tournament = True
    rows, filter_note = _load_leaderboard_rows(
        db,
        seasons=resolved_seasons,
        include_league=True if using_stored_split else include_league,
        include_tournament=False if using_stored_split else include_tournament,
        include_nt=False if using_stored_split else include_nt,
        split_competitions=split_competitions,
        pitcher_positions=True,
        league_ids=league_ids,
        tournament_ids=tournament_ids,
        position=position,
        split=split,
        from_date=parsed_from,
        to_date=parsed_to,
    )
    if filter_note:
        return _paginate([], limit=limit, offset=offset, filter_note=filter_note)
    if min_ip > 0:
        rows = [(stats_row, player) for stats_row, player in rows if stats_row.ip >= min_ip]

    team_ids = {stats_row.team_id for stats_row, _player in rows if stats_row.team_id}
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}

    leaders = []
    era_values = [float(stats_row.era or 0) for stats_row, _ in rows if (stats_row.ip or 0) >= max(0.1, min_ip) and (stats_row.era or 0) > 0]
    league_era = (sum(era_values) / len(era_values)) if era_values else 4.20
    for stats_row, player in rows:
        team = teams.get(stats_row.team_id) if stats_row.team_id else None
        leaders.append(
            pitching_leaderboard_payload(
                stats_row,
                player,
                _leaderboard_team_fields(db, team),
                league_era=league_era,
                league_fip=league_era,
            )
        )
    _apply_leader_park_scalars(db, leaders, teams, park_adjusted=park_adjusted)
    leaders = sort_leaderboard_rows(leaders, stat)
    return _paginate(leaders, limit=limit, offset=offset, park_adjusted=park_adjusted)
