"""
FILE GUIDE — Leagues (structure, standings, schedule, creation)
===============================================================

API area: Domestic leagues — list/create/edit leagues, divisions, standings,
schedules, top stats, and promotion/relegation rules.

Example URLs:
  GET  /api/leagues
  GET  /api/leagues/{id}
  GET  /api/leagues/{id}/standings
  GET  /api/leagues/{id}/schedule?preview=1
  GET  /api/leagues/{id}/schedule?season=2000
  GET  /api/leagues/{id}/stats
  GET  /api/leagues/{id}/relegation-rules
  GET  /api/leagues/{id}/divisions
  GET  /api/leagues/{id}/timeline
  GET  /api/leagues/{id}/delete-preview
  GET  /api/leagues/{id}/clone-template
  POST /api/leagues
  PATCH /api/leagues/{id}
  DELETE /api/leagues/{id}
  POST /api/leagues/import-csv

Who calls it:
  - Leagues.jsx, Home.jsx, ContextSwitcher — league picker lists.
  - LeagueDetail.jsx — league hub (standings, stats, schedule preview, divisions).
  - Standings.jsx — relegation rule labels alongside global standings.
  - CreateLeague.jsx, EntityEdit.jsx — create/edit league forms.
  - CreateTournament.jsx, EditTournament.jsx, EntryRuleFields.jsx — division
    structure when authoring tournament entry rules.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from backend.clone_template import build_league_clone_template
from backend.creation import (
    create_league_from_payload,
    find_league_playoff_tournament,
    import_league_from_csv_text,
    league_playoff_summary,
)
from backend.league_delete import LeagueDeleteRejected, delete_league, league_delete_preview
from backend.league_timeline import build_league_timeline
from backend.updates import update_league_from_payload
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import Game, League, LeagueDivision, LeagueScheduleConfig, LeagueSubLeague, Player, PlayerSeasonStats, RelegationRule, Team
from backend.serializers import division_payload, game_payloads, league_payload, structure_lookups, team_payload, team_structure_fields
from backend.standings_zones import build_standings_payload, serialize_relegation_rule
from backend.club_power_ratings import POWER_RATING_FORMULA_NOTE, attach_power_ratings, league_power_rankings
from backend.team_records import (
    apply_team_records,
    build_division_record_lookup,
    build_team_record_lookup,
    build_team_run_lookup,
    club_active_for_season,
    resolve_season,
    run_fields_for_team,
    sort_teams_by_record,
)


router = APIRouter(prefix="/api/leagues", tags=["leagues"])


# =============================================================================
# League list & detail
# =============================================================================


@router.get("")
def list_leagues(db: Session = Depends(get_db)) -> list[dict]:
    """
    Return every league sorted by level (highest first), with team counts.

    The Leagues page and league dropdowns show name, abbreviation, level, and
    whether rosters are populated (`roster_ready` when every team has players).
    """
    leagues = db.scalars(select(League).order_by(League.level.desc(), League.name)).all()
    team_counts = {
        league_id: count
        for league_id, count in db.execute(
            select(Team.league_id, func.count(Team.id)).where(Team.league_id.is_not(None)).group_by(Team.league_id)
        ).all()
    }
    player_counts = {
        league_id: count
        for league_id, count in db.execute(
            select(Team.league_id, func.count(Player.id))
            .join(Player, Player.team_id == Team.id)
            .where(Team.league_id.is_not(None))
            .group_by(Team.league_id)
        ).all()
    }
    rows: list[dict] = []
    for league in leagues:
        team_count = int(team_counts.get(league.id, 0))
        player_count = int(player_counts.get(league.id, 0))
        payload = league_payload(league)
        payload["team_count"] = team_count
        payload["roster_ready"] = team_count > 0 and player_count >= team_count
        rows.append(payload)
    return rows


@router.get("/{league_id}")
def get_league(league_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return one league with its teams (sorted by record) and schedule config.

    League Detail header shows identity, DH flag, colors, and the team list with
    W-L records. Schedule config exposes how many games vs division / subleague.
    """
    league = db.get(League, league_id)
    if league is None:
        raise HTTPException(status_code=404, detail="League not found.")
    schedule_config = db.scalar(select(LeagueScheduleConfig).where(LeagueScheduleConfig.league_id == league_id))
    teams = db.scalars(select(Team).where(Team.league_id == league_id)).all()
    record_lookup = build_team_record_lookup(db, league_id=league_id, team_ids={team.id for team in teams})
    apply_team_records(teams, record_lookup)
    teams = sort_teams_by_record(teams)
    # Plain: league metadata + team_count + serialized teams + schedule numbers + playoff summary.
    return {
        **league_payload(league),
        "team_count": len(teams),
        "teams": [team_payload(team, league) for team in teams],
        "schedule_config": {
            "config_type": schedule_config.config_type if schedule_config else None,
            "total_games": schedule_config.total_games if schedule_config else None,
            "games_vs_division": schedule_config.games_vs_division if schedule_config else None,
            "games_vs_same_subleague": schedule_config.games_vs_same_subleague if schedule_config else None,
            "games_vs_other_subleague": schedule_config.games_vs_other_subleague if schedule_config else None,
        },
        "playoff": league_playoff_summary(db, league_id),
    }


# =============================================================================
# Standings & schedule
# =============================================================================


@router.get("/{league_id}/standings")
def get_league_standings(league_id: int, db: Session = Depends(get_db)) -> list[dict]:
    """
    Return division-aware standings for the league's current season.

    The user sees tables grouped by division/subleague with W-L, win%, GB, runs
    for/against, and relegation/promotion zone highlighting when rules exist.
    """
    league = db.get(League, league_id)
    if league is None:
        raise HTTPException(status_code=404, detail="League not found.")

    season = resolve_season(db)
    teams = [
        team
        for team in db.scalars(select(Team).where(Team.league_id == league_id)).all()
        if club_active_for_season(team, season)
    ]
    record_lookup = build_team_record_lookup(db, league_id=league_id, team_ids={team.id for team in teams})
    apply_team_records(teams, record_lookup)
    run_lookup = build_team_run_lookup(db, league_id=league_id, team_ids={team.id for team in teams})
    teams = sort_teams_by_record(teams)
    playoff_tournament = find_league_playoff_tournament(db, league_id)
    entry_config = (
        playoff_tournament.entry_config
        if playoff_tournament is not None and isinstance(playoff_tournament.entry_config, dict)
        else {}
    )
    show_division_record = entry_config.get("division_standings_basis") == "division_games"
    division_record_lookup = (
        build_division_record_lookup(
            db,
            season=season,
            league_id=league_id,
            team_ids={team.id for team in teams},
        )
        if show_division_record
        else {}
    )
    division_lookup, subleague_lookup = structure_lookups(db, teams)
    rules = db.scalars(select(RelegationRule).where(RelegationRule.from_league_id == league_id)).all()

    def base_row(team: Team, games_back: float) -> dict:
        return {
            **team_payload(team, league),
            **team_structure_fields(team, division_lookup=division_lookup, subleague_lookup=subleague_lookup),
            **run_fields_for_team(team.id, run_lookup),
            "win_pct": round(team.wins / max(team.wins + team.losses, 1), 3),
            "games_back": games_back,
            "streak": None,
            **(
                {
                    "division_record": {
                        "wins": division_record_lookup.get(team.id, (0, 0))[0],
                        "losses": division_record_lookup.get(team.id, (0, 0))[1],
                    }
                }
                if show_division_record
                else {}
            ),
        }

    # Plain: standings builder adds zone labels (promotion/relegation) per rule set.
    rows = build_standings_payload(
        db,
        league,
        teams,
        rules,
        division_lookup=division_lookup,
        subleague_lookup=subleague_lookup,
        base_row_builder=base_row,
    )
    if show_division_record:
        division_order = {}
        division_has_games: dict[int | None, bool] = {}
        for row in rows:
            division_id = row.get("division_id")
            division_order.setdefault(division_id, len(division_order))
            record = division_record_lookup.get(row["id"], (0, 0))
            if record != (0, 0):
                division_has_games[division_id] = True
            else:
                division_has_games.setdefault(division_id, False)

        def division_sort_key(row: dict) -> tuple:
            division_id = row.get("division_id")
            use_division_record = division_has_games.get(division_id, False)
            wins, losses = (
                division_record_lookup.get(row["id"], (0, 0))
                if use_division_record
                else (row.get("wins", 0), row.get("losses", 0))
            )
            return (
                division_order[division_id],
                -wins,
                losses,
                row.get("name") or "",
                row.get("nick_name") or "",
            )

        rows.sort(key=division_sort_key)
        division_ranks: dict[int | None, int] = {}
        for row in rows:
            division_id = row.get("division_id")
            division_ranks[division_id] = division_ranks.get(division_id, 0) + 1
            row["division_record_standing"] = division_ranks[division_id]
    from backend.standings_tiebreak_notes import attach_h2h_to_standings_rows

    return attach_power_ratings(
        db,
        attach_h2h_to_standings_rows(db, rows, season=season),
        league_id=league_id,
    )


@router.get("/{league_id}/schedule")
def get_league_schedule(
    league_id: int,
    preview: bool = False,
    season: int | None = None,
    db: Session = Depends(get_db),
) -> list[dict]:
    """
    Return games for the league — full list or a short preview window.

    With `preview=1` (League Detail sidebar) the user sees ~8 recent finals plus
    ~8 upcoming games. Without preview, every game in date order is returned.
    Pass `season=` to limit to one season (Wins by game chart).

    Defaults are plain Python values (not Query()) so the hub composite can call
    this function directly without binding a FastAPI Query object as ``season``.
    """
    filters = [Game.league_id == league_id]
    if isinstance(season, int):
        filters.append(Game.season == season)

    if preview:
        recent_final = db.scalars(
            select(Game)
            .where(*filters, Game.status == "final")
            .order_by(Game.date.desc(), Game.id.desc())
            .limit(8)
        ).all()
        upcoming = db.scalars(
            select(Game)
            .where(*filters, Game.status != "final")
            .order_by(Game.date, Game.id)
            .limit(8)
        ).all()
        games = list(reversed(recent_final)) + upcoming
        # Plain: compact game cards — date, matchup, score/status (skip park blobs).
        return game_payloads(db, games, include_park_details=False)

    games = db.scalars(select(Game).where(*filters).order_by(Game.date, Game.id)).all()
    return game_payloads(db, games)


# =============================================================================
# League leaders & structure
# =============================================================================


@router.get("/{league_id}/stats")
def get_league_stats(league_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return top-10 batting and pitching leaders for the league (current season stats).

    League Detail shows two small leader tables: OPS+, HR, RBI for hitters and
    ERA+, WHIP, K for pitchers who qualify by playing time.
    """
    team_ids = [team.id for team in db.scalars(select(Team).where(Team.league_id == league_id)).all()]
    player_ids = [player.id for player in db.scalars(select(Player).where(Player.team_id.in_(team_ids))).all()] if team_ids else []
    from backend.two_way import leaderboard_position_filter

    batting = db.scalars(
        select(PlayerSeasonStats)
        .join(Player, Player.id == PlayerSeasonStats.player_id)
        .where(
            PlayerSeasonStats.player_id.in_(player_ids),
            leaderboard_position_filter(pitcher_positions=False),
            PlayerSeasonStats.pa >= 1,
        )
        .order_by(PlayerSeasonStats.ops_plus.desc(), PlayerSeasonStats.hr.desc())
        .limit(10)
    ).all()
    pitching = db.scalars(
        select(PlayerSeasonStats)
        .join(Player, Player.id == PlayerSeasonStats.player_id)
        .where(
            PlayerSeasonStats.player_id.in_(player_ids),
            leaderboard_position_filter(pitcher_positions=True),
            PlayerSeasonStats.ip >= 5,
        )
        .order_by(PlayerSeasonStats.era_plus.desc(), PlayerSeasonStats.so.desc())
        .limit(10)
    ).all()
    stat_rows = batting + pitching
    player_ids = {row.player_id for row in stat_rows}
    team_id_set = {row.team_id for row in stat_rows if row.team_id}
    players = {
        player.id: player
        for player in db.scalars(select(Player).where(Player.id.in_(player_ids))).all()
    } if player_ids else {}
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_id_set))).all()
    } if team_id_set else {}

    def stat_row(row: PlayerSeasonStats) -> dict:
        player = players.get(row.player_id)
        team = teams.get(row.team_id) if row.team_id else None
        return {
            "player_id": row.player_id,
            "player": player.name if player else None,
            "team_id": row.team_id,
            "team": team_payload(team) if team else None,
            "team_abbreviation": team.abbreviation if team else None,
        }

    # Plain: { batting: [...], pitching: [...] } with name, team, and key stat columns.
    return {
        "batting": [
            {
                **stat_row(row),
                "ops_plus": row.ops_plus,
                "avg": row.avg,
                "hr": row.hr,
                "rbi": row.rbi,
            }
            for row in batting
        ],
        "pitching": [
            {
                **stat_row(row),
                "era_plus": row.era_plus,
                "era": row.era,
                "whip": row.whip,
                "so": row.so,
            }
            for row in pitching
        ],
    }


@router.get("/{league_id}/relegation-rules")
def get_league_relegation_rules(league_id: int, db: Session = Depends(get_db)) -> list[dict]:
    """
    Return promotion/relegation rules where this league is the source (`from_league`).

    Standings and League Detail use these to label zones (e.g. "Relegated to ESL 2")
    and to explain how many teams move up or down each season.
    """
    rules = db.scalars(select(RelegationRule).where(RelegationRule.from_league_id == league_id)).all()
    league_ids = {rule.to_league_id for rule in rules}
    league_ids.add(league_id)
    league_lookup = {
        row.id: row for row in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    }
    division_ids = {rule.from_division_id for rule in rules if rule.from_division_id}
    division_ids.update({rule.to_division_id for rule in rules if rule.to_division_id})
    division_lookup = {
        row.id: row
        for row in (
            db.scalars(select(LeagueDivision).where(LeagueDivision.id.in_(division_ids))).all()
            if division_ids
            else []
        )
    }
    subleague_ids = {row.subleague_id for row in division_lookup.values() if row.subleague_id}
    subleague_lookup = {}
    if subleague_ids:
        from backend.models import LeagueSubLeague

        subleague_lookup = {
            row.id: row
            for row in db.scalars(select(LeagueSubLeague).where(LeagueSubLeague.id.in_(subleague_ids))).all()
        }
    tournament_ids = {rule.tournament_id for rule in rules if rule.tournament_id}
    tournament_lookup = {}
    if tournament_ids:
        from backend.models import Tournament

        tournament_lookup = {
            row.id: row
            for row in db.scalars(select(Tournament).where(Tournament.id.in_(tournament_ids))).all()
        }
    # Plain: each rule includes human-readable from/to league and division names.
    return [
        serialize_relegation_rule(
            rule,
            league_lookup=league_lookup,
            division_lookup=division_lookup,
            tournament_lookup=tournament_lookup,
            subleague_lookup=subleague_lookup,
        )
        for rule in rules
    ]


@router.get("/{league_id}/divisions")
def get_league_divisions(league_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return subleagues and divisions for authoring tournament entry rules.

    Create/Edit Tournament shows dropdowns of division names tied to this league's
    structure (e.g. "East", "West" under "American League").
    """
    subleagues = db.scalars(select(LeagueSubLeague).where(LeagueSubLeague.league_id == league_id)).all()
    divisions = db.scalars(select(LeagueDivision).where(LeagueDivision.league_id == league_id)).all()
    sub_lookup = {subleague.id: subleague for subleague in subleagues}
    # Plain: { subleagues: [{id,name}], divisions: [{id,name,subleague,...}] }.
    return {
        "subleagues": [{"id": subleague.id, "name": subleague.name} for subleague in subleagues],
        "divisions": [division_payload(division, sub_lookup.get(division.subleague_id)) for division in divisions],
    }


@router.get("/{league_id}/hub")
def get_league_hub(league_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Composite League Detail payload: league, standings, stats, schedule preview,
    divisions, and relegation rules in one round-trip.
    """
    league_row = get_league(league_id, db)
    return {
        "league": league_row,
        "standings": get_league_standings(league_id, db),
        "stats": get_league_stats(league_id, db),
        "schedule": get_league_schedule(league_id, preview=True, season=None, db=db),
        "divisions": get_league_divisions(league_id, db),
        "relegation_rules": get_league_relegation_rules(league_id, db),
        "power_rankings": league_power_rankings(db, league_id),
        "power_rating_note": POWER_RATING_FORMULA_NOTE,
    }


@router.get("/{league_id}/timeline")
def get_league_timeline(league_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return multi-team season timeline modes for League Detail (SIM-343).

    League mode plots games back for every club; playoffs / GAC / tournaments
    plot placement per club. XII is omitted (clubs do not play Big XII). Missing seasons leave gaps.
    """
    timeline = build_league_timeline(db, league_id)
    if timeline is None:
        raise HTTPException(status_code=404, detail="League not found.")
    return timeline


# =============================================================================
# Create & update leagues
# =============================================================================


def _truthy_query_flag(value: str | bool | int | None) -> bool:
    if value is True or value == 1:
        return True
    if value is False or value is None or value == 0:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


@router.get("/{league_id}/clone-template")
def get_league_clone_template(
    league_id: int,
    copy_clubs: str | None = Query(None, description="1/true copies club identity into team rows"),
    db: Session = Depends(get_db),
) -> dict:
    """
    Return a Create League body copied from this league.

    Club rows are empty placeholders unless ``copy_clubs`` is set. Saving goes
    through POST /api/leagues, which assigns the new id after a rename.
    """
    league = db.get(League, league_id)
    if league is None:
        raise HTTPException(status_code=404, detail="League not found.")
    return build_league_clone_template(db, league, copy_clubs=_truthy_query_flag(copy_clubs))


@router.post("")
def post_league(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Create a new league from the JSON body built on Create League.

    On success the user is redirected or sees the new league card with name,
    abbreviation, level, and structure as submitted in the form.
    """
    # Plain: request body is the full league authoring payload (teams, divisions, etc.).
    try:
        league = create_league_from_payload(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    db.refresh(league)
    # Plain: response is the standard league summary object for the new row.
    return league_payload(league)


@router.patch("/{league_id}")
def patch_league(league_id: int, payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Update editable league fields from Edit League / Entity Edit.

    Metadata and Promo/Rel always apply. Schedule config (Create-parity ``schedule``
    object) is offseason-only and regenerates upcoming regular games when changed.
    """
    league = update_league_from_payload(db, league_id, payload)
    return league_payload(league)


@router.get("/{league_id}/delete-preview")
def get_league_delete_preview(league_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Counts and lock state for the delete confirm dialog.

    Names the league and counts teams, games, and attached playoff events.
    ``can_delete`` is false during the season or when this is the only league.
    """
    try:
        return league_delete_preview(db, league_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{league_id}")
def delete_league_by_id(
    league_id: int,
    dissolve_clubs: bool = False,
    db: Session = Depends(get_db),
) -> dict:
    """
    Delete one league during the offseason.

    Default keeps franchises and the players on those clubs. ``dissolve_clubs=true``
    also removes the clubs and sends active pros to free agency. 409 when this is
    the only league or the world is not in the offseason.
    """
    try:
        result = delete_league(db, league_id, dissolve_clubs=dissolve_clubs)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LeagueDeleteRejected as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    db.commit()
    from backend.tournament_detail_cache import clear_tournament_detail_cache

    clear_tournament_detail_cache()
    return result


@router.post("/import-csv")
def post_league_csv_import(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Create a league by pasting CSV text on Create League (import tab).

    The imported league appears in the league list with structure parsed from the
    spreadsheet columns (subleagues, divisions, teams, relegation rows).
    """
    csv_text = payload.get("csv_text") or payload.get("content")
    if not csv_text:
        raise HTTPException(status_code=400, detail="csv_text is required.")
    try:
        league = import_league_from_csv_text(db, csv_text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    db.refresh(league)
    return league_payload(league)
