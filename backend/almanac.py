"""
FILE GUIDE — season and tournament almanac snapshots
====================================================
Builds durable JSON archives at season end and tournament completion.
GET endpoints serve stored payloads; missing rows backfill from history when possible.
Tournament editions include per-stage group standings and bracket trees (SIM-341).
"""

from __future__ import annotations

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.awards import (
    AWARD_FORMULA_VERSION,
    list_league_awards,
    list_tournament_awards,
    publish_tournament_awards,
)
from backend.models import (
    League,
    LeagueDivision,
    LeagueSeasonAlmanac,
    LeagueSubLeague,
    Player,
    PlayerSeasonStats,
    PlayerTournamentStats,
    Team,
    TeamSeasonHistory,
    Tournament,
    TournamentAlmanac,
    TournamentStage,
)
from backend.serializers import structure_lookups, team_payload, tournament_stage_payload
from backend.stats_metrics import (
    AggregatedPlayerStats,
    batting_leaderboard_payload,
    batting_woba,
    pitching_leaderboard_payload,
    sort_leaderboard_rows,
)
from backend.tournament_entrant_counts import tournament_entrant_counts
from backend.tournament_history import tournament_top_four
from backend.tournament_champions import tournament_champion_entries_by_id

_POOL_STAGE_FORMATS = frozenset({"pool_play", "swiss", "swiss_pool_race", "round_robin"})

_LEADER_LIMIT = 5
_BATTING_STATS = ("ops_plus", "avg", "hr")
_PITCHING_STATS = ("era_plus", "w", "so")

# SIM-245: historical availability notes for expanded counting stats.
_STATS_AVAILABILITY_NOTES = [
    "CG/SHO/QS: backfilled from box scores where derivable; GF for multi-pitcher games is N/A before SIM-245.",
    "IRS (inherited runners scored): N/A before SIM-245.",
    "PH/PR appearances: N/A before SIM-245 (PR remains reserved; PH tracked in non-DH games).",
]


def _mark_almanac_persist(db: Session) -> None:
    """Request a commit at the end of the API request when backfill writes rows."""
    db.info["pending_almanac_backfill"] = True


def _is_league_season_payload_usable(payload: dict | None) -> bool:
    return isinstance(payload, dict) and bool(payload.get("standings"))


def _league_standings_missing_division_names(payload: dict | None) -> bool:
    """True when frozen standings lack division_name (pre-SIM-423 Option A snapshots)."""
    if not isinstance(payload, dict):
        return False
    standings = payload.get("standings")
    if not isinstance(standings, list) or not standings:
        return False
    return any(
        isinstance(row, dict) and not row.get("division_name") and row.get("division_id") is not None
        for row in standings
    )


def _is_tournament_payload_usable(payload: dict | None) -> bool:
    return isinstance(payload, dict) and bool(payload.get("champion") or payload.get("top_four"))


def _history_standings_rows(db: Session, *, league_id: int, season: int) -> list[dict]:
    rows = db.scalars(
        select(TeamSeasonHistory)
        .where(and_(TeamSeasonHistory.season == season, TeamSeasonHistory.league_id == league_id))
        .order_by(TeamSeasonHistory.final_standing, TeamSeasonHistory.wins.desc())
    ).all()
    if not rows:
        # Older saves may have archived rows with league_id unset — match clubs in this league.
        team_ids = {
            team_id
            for team_id in db.scalars(select(Team.id).where(Team.league_id == league_id)).all()
        }
        if team_ids:
            rows = db.scalars(
                select(TeamSeasonHistory)
                .where(and_(TeamSeasonHistory.season == season, TeamSeasonHistory.team_id.in_(team_ids)))
                .order_by(TeamSeasonHistory.final_standing, TeamSeasonHistory.wins.desc())
            ).all()
    teams = [db.get(Team, row.team_id) for row in rows]
    teams = [team for team in teams if team is not None]
    division_lookup, subleague_lookup = structure_lookups(db, teams)
    # Prefer season-of-record division_id from history (may differ after realignment).
    history_div_ids = {
        row.division_id
        for row in rows
        if row.division_id is not None and row.division_id not in division_lookup
    }
    if history_div_ids:
        for division in db.scalars(
            select(LeagueDivision).where(LeagueDivision.id.in_(history_div_ids))
        ).all():
            division_lookup[division.id] = division
            if division.subleague_id and division.subleague_id not in subleague_lookup:
                sub = db.get(LeagueSubLeague, division.subleague_id)
                if sub is not None:
                    subleague_lookup[sub.id] = sub
    payload: list[dict] = []
    for row in rows:
        team = db.get(Team, row.team_id)
        league_row = db.get(League, row.league_id) if row.league_id else None
        if team is None:
            continue
        # Season history division wins over live team placement.
        season_division_id = row.division_id if row.division_id is not None else team.division_id
        division = division_lookup.get(season_division_id) if season_division_id else None
        subleague_id = (
            division.subleague_id
            if division and division.subleague_id is not None
            else team.subleague_id
        )
        subleague = subleague_lookup.get(subleague_id) if subleague_id else None
        payload.append(
            {
                **team_payload(team, league_row),
                "wins": row.wins,
                "losses": row.losses,
                "win_pct": round(row.wins / max(row.wins + row.losses, 1), 3),
                "final_standing": row.final_standing,
                "movement": row.movement,
                "league_name": league_row.name if league_row else None,
                "division_id": season_division_id,
                "subleague_id": subleague_id,
                "division_name": division.name if division else None,
                "subleague_name": subleague.name if subleague else None,
            }
        )
    return payload


def _leaderboard_team_fields(team: Team | None) -> dict:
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


def _season_stats_for_league(
    db: Session,
    *,
    league_id: int,
    season: int,
    pitcher_positions: bool,
) -> list[tuple[AggregatedPlayerStats, Player]]:
    team_ids = {
        row
        for row in db.scalars(
            select(TeamSeasonHistory.team_id).where(
                and_(TeamSeasonHistory.league_id == league_id, TeamSeasonHistory.season == season)
            )
        ).all()
    }
    if not team_ids:
        return []
    from backend.two_way import leaderboard_position_filter

    position_filter = leaderboard_position_filter(pitcher_positions=pitcher_positions)
    stats_rows = db.execute(
        select(PlayerSeasonStats, Player)
        .join(Player, Player.id == PlayerSeasonStats.player_id)
        .where(
            position_filter,
            and_(PlayerSeasonStats.season == season, PlayerSeasonStats.team_id.in_(team_ids)),
        )
    ).all()
    bags: dict[int, AggregatedPlayerStats] = {}
    players: dict[int, Player] = {}
    for stats_row, player in stats_rows:
        bag = bags.get(player.id)
        if bag is None:
            bag = AggregatedPlayerStats()
            bags[player.id] = bag
            players[player.id] = player
        bag.absorb(stats_row, season=stats_row.season)
    rows: list[tuple[AggregatedPlayerStats, Player]] = []
    for player_id, bag in bags.items():
        bag.finalize()
        rows.append((bag, players[player_id]))
    return rows


def _tournament_stats_rows(
    db: Session,
    tournament_id: int,
    *,
    pitcher_positions: bool,
) -> list[tuple[AggregatedPlayerStats, Player]]:
    from backend.two_way import leaderboard_position_filter

    position_filter = leaderboard_position_filter(pitcher_positions=pitcher_positions)
    stats_rows = db.execute(
        select(PlayerTournamentStats, Player)
        .join(Player, Player.id == PlayerTournamentStats.player_id)
        .where(
            position_filter,
            PlayerTournamentStats.tournament_id == tournament_id,
        )
    ).all()
    bags: dict[int, AggregatedPlayerStats] = {}
    players: dict[int, Player] = {}
    for stats_row, player in stats_rows:
        bag = bags.get(player.id)
        if bag is None:
            bag = AggregatedPlayerStats()
            bags[player.id] = bag
            players[player.id] = player
        bag.absorb(stats_row, season=stats_row.season)
    rows: list[tuple[AggregatedPlayerStats, Player]] = []
    for player_id, bag in bags.items():
        bag.finalize()
        rows.append((bag, players[player_id]))
    return rows


def _top_leaders(
    rows: list[tuple[AggregatedPlayerStats, Player]],
    *,
    batting: bool,
    team_lookup: dict[int, Team],
) -> dict[str, list[dict]]:
    if not rows:
        return {}
    stat_keys = _BATTING_STATS if batting else _PITCHING_STATS
    if batting:
        ops_values = [float(stats_row.ops or 0) for stats_row, _ in rows if (stats_row.pa or 0) >= 1]
        woba_values = [batting_woba(stats_row) for stats_row, _ in rows if (stats_row.pa or 0) >= 1]
        league_ops = (sum(ops_values) / len(ops_values)) if ops_values else 0.720
        league_woba = (sum(woba_values) / len(woba_values)) if woba_values else 0.320
    leaders_by_stat: dict[str, list[dict]] = {}
    for stat in stat_keys:
        leaders: list[dict] = []
        for stats_row, player in rows:
            if batting and (stats_row.pa or 0) < 1:
                continue
            if not batting and (stats_row.ip or 0) < 1:
                continue
            team = team_lookup.get(stats_row.team_id) if stats_row.team_id else None
            if batting:
                leaders.append(
                    batting_leaderboard_payload(
                        stats_row,
                        player,
                        _leaderboard_team_fields(team),
                        league_ops=league_ops,
                        league_woba=league_woba,
                    )
                )
            else:
                leaders.append(
                    pitching_leaderboard_payload(stats_row, player, _leaderboard_team_fields(team))
                )
        leaders = sort_leaderboard_rows(leaders, stat, ascending=False)[:_LEADER_LIMIT]
        leaders_by_stat[stat] = leaders
    return leaders_by_stat


def _finisher_payload(team: Team, *, place: int, tied: bool, championships: int | None = None) -> dict:
    payload = team_payload(team)
    payload["place"] = place
    payload["tied"] = tied
    if championships is not None:
        payload["championships"] = championships
    return payload


def _build_tournament_stage_archive(db: Session, tournament: Tournament) -> list[dict]:
    """Freeze per-stage standings / brackets for the tournament almanac (SIM-341).

    Pool stages keep group standings (W-L) without embedding every pool game.
    Bracket / wildcard stages include game trees so the almanac can show round results.
    """
    stages = list(
        db.scalars(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament.id)
            .order_by(TournamentStage.stage_number)
        ).all()
    )
    if not stages:
        return []
    stage_counts = tournament_entrant_counts(db, tournament, stages)
    archived: list[dict] = []
    for stage in stages:
        include_games = stage.format not in _POOL_STAGE_FORMATS
        stage_row = tournament_stage_payload(
            db,
            stage,
            tournament=tournament,
            stages=stages,
            stage_counts=stage_counts,
            include_games=include_games,
        )
        if not include_games:
            # Drop empty game lists so older clients do not treat pools as unfinished.
            for group in stage_row.get("groups") or []:
                group.pop("games", None)
        archived.append(stage_row)
    return archived


def _tournament_payload_missing_stages(payload: dict) -> bool:
    """True when an older usable snapshot was written before SIM-341 stage archives."""
    return "stages" not in payload


def build_league_season_almanac_payload(db: Session, *, league_id: int, season: int) -> dict | None:
    league = db.get(League, league_id)
    if league is None:
        return None
    standings = _history_standings_rows(db, league_id=league_id, season=season)
    if not standings:
        return None
    champion_row = next((row for row in standings if row.get("final_standing") == 1), None)
    stat_rows = _season_stats_for_league(db, league_id=league_id, season=season, pitcher_positions=False)
    pitching_rows = _season_stats_for_league(db, league_id=league_id, season=season, pitcher_positions=True)
    team_ids = {
        stats_row.team_id
        for stats_row, _ in [*stat_rows, *pitching_rows]
        if stats_row.team_id
    }
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    return {
        "kind": "league_season",
        "league_id": league_id,
        "season": season,
        "league_name": league.name,
        "league_abbreviation": league.abbreviation,
        "champion": champion_row,
        "standings": standings,
        "batting_leaders": _top_leaders(stat_rows, batting=True, team_lookup=teams),
        "pitching_leaders": _top_leaders(pitching_rows, batting=False, team_lookup=teams),
        "awards": list_league_awards(db, league_id=league_id, season=season),
        "awards_formula_version": AWARD_FORMULA_VERSION,
        "stats_availability_notes": list(_STATS_AVAILABILITY_NOTES),
    }


def build_tournament_almanac_payload(db: Session, tournament_id: int) -> dict | None:
    tournament = db.get(Tournament, tournament_id)
    if tournament is None or tournament.status != "complete":
        return None
    champion_entry = tournament_champion_entries_by_id(db, [tournament_id]).get(tournament_id)
    champion_team = db.get(Team, champion_entry.team_id) if champion_entry and champion_entry.team_id else None
    finishers = tournament_top_four(db, tournament_id)
    top_four = [
        _finisher_payload(team, place=place, tied=tied)
        for place, team, tied in finishers
    ]
    if not top_four and champion_team is None:
        return None
    stat_rows = _tournament_stats_rows(db, tournament_id, pitcher_positions=False)
    pitching_rows = _tournament_stats_rows(db, tournament_id, pitcher_positions=True)
    team_ids = {
        stats_row.team_id
        for stats_row, _ in [*stat_rows, *pitching_rows]
        if stats_row.team_id
    }
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    return {
        "kind": "tournament",
        "tournament_id": tournament_id,
        "season": tournament.season,
        "name": tournament.name,
        "abbreviation": tournament.abbreviation,
        "type": tournament.type,
        "team_source": tournament.team_source,
        "status": tournament.status,
        "champion": team_payload(champion_team) if champion_team else None,
        "top_four": top_four,
        "stages": _build_tournament_stage_archive(db, tournament),
        "batting_leaders": _top_leaders(stat_rows, batting=True, team_lookup=teams),
        "pitching_leaders": _top_leaders(pitching_rows, batting=False, team_lookup=teams),
        "awards": list_tournament_awards(db, tournament_id=tournament_id),
        "awards_formula_version": AWARD_FORMULA_VERSION,
        "stats_availability_notes": list(_STATS_AVAILABILITY_NOTES),
    }


def write_league_season_almanac(db: Session, *, league_id: int, season: int) -> LeagueSeasonAlmanac | None:
    from backend.awards import publish_league_awards

    if not list_league_awards(db, league_id=league_id, season=season):
        publish_league_awards(db, league_id=league_id, season=season, announce=False)
    payload = build_league_season_almanac_payload(db, league_id=league_id, season=season)
    if payload is None:
        return None
    row = db.scalar(
        select(LeagueSeasonAlmanac).where(
            and_(LeagueSeasonAlmanac.league_id == league_id, LeagueSeasonAlmanac.season == season)
        )
    )
    if row is None:
        row = LeagueSeasonAlmanac(league_id=league_id, season=season, payload=payload)
        db.add(row)
    else:
        row.payload = payload
    db.flush()
    return row


def write_league_season_almanacs_for_season(db: Session, season: int) -> list[int]:
    """Write one almanac row per league with archived standings for the season."""
    league_ids = sorted(
        {
            row
            for row in db.scalars(
                select(TeamSeasonHistory.league_id).where(
                    and_(TeamSeasonHistory.season == season, TeamSeasonHistory.league_id.is_not(None))
                )
            ).all()
            if row is not None
        }
    )
    written: list[int] = []
    for league_id in league_ids:
        if write_league_season_almanac(db, league_id=league_id, season=season):
            written.append(league_id)
    return written


def write_tournament_almanac(db: Session, tournament_id: int) -> TournamentAlmanac | None:
    # Publish tournament awards before snapshot so the archive includes them.
    publish_tournament_awards(db, tournament_id)
    payload = build_tournament_almanac_payload(db, tournament_id)
    if payload is None:
        return None
    row = db.scalar(select(TournamentAlmanac).where(TournamentAlmanac.tournament_id == tournament_id))
    if row is None:
        row = TournamentAlmanac(tournament_id=tournament_id, payload=payload)
        db.add(row)
    else:
        row.payload = payload
    db.flush()
    return row


def get_league_season_almanac(db: Session, *, league_id: int, season: int, backfill: bool = True) -> dict | None:
    row = db.scalar(
        select(LeagueSeasonAlmanac).where(
            and_(LeagueSeasonAlmanac.league_id == league_id, LeagueSeasonAlmanac.season == season)
        )
    )
    if row is not None and _is_league_season_payload_usable(row.payload):
        payload = row.payload if isinstance(row.payload, dict) else {}
        # SIM-423: older snapshots carry division_id but omit division_name — rewrite standings.
        if backfill and _league_standings_missing_division_names(payload):
            written = write_league_season_almanac(db, league_id=league_id, season=season)
            if written is not None:
                _mark_almanac_persist(db)
                return written.payload
        if payload.get("awards_formula_version") != AWARD_FORMULA_VERSION:
            updated = dict(payload)
            updated["awards"] = list_league_awards(db, league_id=league_id, season=season)
            updated["awards_formula_version"] = AWARD_FORMULA_VERSION
            row.payload = updated
            _mark_almanac_persist(db)
            return updated
        return payload
    if not backfill:
        return None
    written = write_league_season_almanac(db, league_id=league_id, season=season)
    if written is not None:
        _mark_almanac_persist(db)
    return written.payload if written else None


def _tournament_almanac_champion_stale(db: Session, tournament_id: int, payload: dict) -> bool:
    """True when archived champion/top_four disagree with live final-stage resolution (SIM-446)."""
    from backend.tournament_champions import tournament_champion_team
    from backend.tournament_history import tournament_top_four

    live = tournament_champion_team(db, tournament_id)
    archived = payload.get("champion") if isinstance(payload.get("champion"), dict) else None
    archived_id = archived.get("id") if archived else None
    live_id = live.id if live is not None else None
    if archived_id != live_id:
        return True
    live_top = [
        (place, team.id)
        for place, team, _tied in tournament_top_four(db, tournament_id)
    ]
    archived_top = payload.get("top_four") if isinstance(payload.get("top_four"), list) else []
    archived_pairs = [
        (int(row.get("place") or 0), row.get("team_id") or (row.get("team") or {}).get("id"))
        for row in archived_top
        if isinstance(row, dict)
    ]
    return live_top != archived_pairs


def get_tournament_almanac(db: Session, tournament_id: int, *, backfill: bool = True) -> dict | None:
    row = db.scalar(select(TournamentAlmanac).where(TournamentAlmanac.tournament_id == tournament_id))
    if row is not None and _is_tournament_payload_usable(row.payload):
        payload = row.payload if isinstance(row.payload, dict) else {}
        if _tournament_almanac_champion_stale(db, tournament_id, payload):
            written = write_tournament_almanac(db, tournament_id)
            if written is not None:
                _mark_almanac_persist(db)
                return written.payload if isinstance(written.payload, dict) else payload
        updated = dict(payload)
        dirty = False
        if payload.get("awards_formula_version") != AWARD_FORMULA_VERSION:
            updated["awards"] = list_tournament_awards(db, tournament_id=tournament_id)
            updated["awards_formula_version"] = AWARD_FORMULA_VERSION
            dirty = True
        if _tournament_payload_missing_stages(payload):
            tournament = db.get(Tournament, tournament_id)
            if tournament is not None:
                updated["stages"] = _build_tournament_stage_archive(db, tournament)
                updated["team_source"] = tournament.team_source
                dirty = True
        if dirty:
            row.payload = updated
            _mark_almanac_persist(db)
            return updated
        return payload
    if not backfill:
        return None
    written = write_tournament_almanac(db, tournament_id)
    if written is not None:
        _mark_almanac_persist(db)
    return written.payload if written else None
