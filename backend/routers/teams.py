"""
FILE GUIDE — Teams & national squads
====================================

API area: Club and national teams — list, profile, roster, schedule, stats,
history, and admin edits.

Example URLs:
  GET   /api/teams?include_national=1
  POST  /api/teams
  GET   /api/teams/{id}
  GET   /api/teams/{id}/profile
  POST  /api/teams/{id}/retired-numbers
  POST  /api/teams/{id}/rivals
  DELETE /api/teams/{id}/rivals/{rival_team_id}
  GET   /api/teams/{id}/roster
  GET   /api/teams/{id}/schedule
  GET   /api/teams/{id}/stats
  GET   /api/teams/{id}/history
  GET   /api/teams/{id}/timeline
  GET   /api/teams/{id}/elo-history
  PATCH /api/teams/{id}

Who calls it:
  - Teams.jsx, ContextSwitcher, Tournament pages — team lists and pickers.
  - TeamDetail.jsx / Nations.jsx (`/nations/:id`) — full team or country profile.
  - EntityEdit.jsx — edit team name, colors, league assignment.
  - CreateTeam.jsx — short offseason form (POST /api/teams).
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.franchise_events import create_club_team
from backend.models import (
    BoxScoreLinePlayer,
    Game,
    League,
    Nation,
    Player,
    PlayerSeasonStats,
    PlayerSkills,
    PlayerTournamentStats,
    Team,
    TeamSeasonHistory,
)
from backend.nation_quality import quality_payload
from backend.park_adjustment import stamp_park_scalars
from backend.nation_ratings import nation_elo_history, nation_id_for_team
from backend.roster_utils import active_players_for_team
from backend.serializers import game_payloads, league_payload, season_stats_payload, skills_payload, team_card_payload, team_payload
from backend.sql_chunks import iter_id_chunks
from backend.stats_metrics import recompute_batting_rates, recompute_pitching_rates
from backend.retired_numbers import RetirementRefused, retire_player_number
from backend.rivalries import RivalryRefused, author_rival_pair, remove_rival_pair
from backend.team_profile import build_team_profile
from backend.team_timeline import build_team_timeline
from backend.team_records import (
    apply_team_record,
    build_intl_record_lookup,
    build_team_record_lookup,
    current_team_record,
    resolve_season,
)
from backend.team_scope import club_team_clause, is_national_team
from backend.tournament_player_stats import tournament_stats_payload
from backend.updates import update_team_from_payload


router = APIRouter(prefix="/api/teams", tags=["teams"])


def _attach_nation_quality(db: Session, team: Team, payload: dict) -> dict:
    """Add nation quality fields for national teams (used by edit UI)."""
    if not is_national_team(team):
        return payload
    nation_id = nation_id_for_team(db, team)
    if nation_id is None:
        return payload
    nation = db.get(Nation, nation_id)
    if nation is None:
        return payload
    from backend.nation_quality import (
        club_team_rows_for_proximity,
        neighbor_qualities_by_region,
        nation_rows_for_proximity,
    )
    from backend.region_data import league_region_for_nation_name

    all_nations = db.scalars(select(Nation)).all()
    club_teams = db.scalars(select(Team).where(Team.league_id.is_not(None))).all()
    neighbors_by_id = neighbor_qualities_by_region(
        nation_rows_for_proximity(
            all_nations,
            league_region_for_name=league_region_for_nation_name,
        ),
        teams=club_team_rows_for_proximity(club_teams),
    )
    payload["nation_id"] = nation.id
    payload["population"] = nation.population
    payload["ai_update_bq"] = bool(getattr(nation, "ai_update_bq", True))
    payload["bq_score"] = float(getattr(nation, "bq_score", 0.0) or 0.0)
    payload["bq_last_adjusted_season"] = getattr(nation, "bq_last_adjusted_season", None)
    payload.update(
        quality_payload(
            nation.baseball_quality,
            population=nation.population,
            gdp_per_capita=getattr(nation, "gdp_per_capita", 0) or 0,
            neighbor_stored_qualities=neighbors_by_id.get(nation.id, []),
            include_effective=False,
        )
    )
    return payload


def _serialize_team_row(
    team: Team,
    leagues: dict[int, League],
    record_lookup: dict[int, tuple[int, int]],
) -> dict:
    league = leagues.get(team.league_id) if team.league_id else None
    apply_team_record(team, record_lookup)
    payload = team_card_payload(team, league)
    if is_national_team(team):
        payload["league_name"] = "National"
        payload["league_abbreviation"] = "NAT"
    return payload


# =============================================================================
# Team list & detail
# =============================================================================


@router.get("")
def list_teams(include_national: bool = Query(False), db: Session = Depends(get_db)) -> list[dict]:
    """
    Return teams sorted by record, optionally including national squads.

    Teams page lists clubs only by default. Tournament berths and nation views
    pass `include_national=1` so USA, Japan, etc. appear in dropdowns.
    """
    query = select(Team).where(or_(Team.abbreviation.is_(None), ~Team.abbreviation.like("ZXS%")))
    if not include_national:
        query = query.where(club_team_clause())
    teams = list(db.scalars(query.order_by(Team.wins.desc(), Team.name, Team.nick_name)).all())
    league_ids = {team.league_id for team in teams if team.league_id is not None}
    leagues = {
        league.id: league
        for league in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    } if league_ids else {}

    season = resolve_season(db)
    club_ids = {team.id for team in teams if not is_national_team(team)}
    national_ids = {team.id for team in teams if is_national_team(team)}
    record_lookup: dict[int, tuple[int, int]] = {}
    if club_ids:
        record_lookup.update(build_team_record_lookup(db, season=season, team_ids=club_ids))
    if national_ids:
        record_lookup.update(build_intl_record_lookup(db, season=season, team_ids=national_ids))

    return [_serialize_team_row(team, leagues, record_lookup) for team in teams]


@router.post("")
def post_team(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Add one club during the offseason (name, nick, abbreviation, city, league, division).

    Reuses the expansion insert: unique abbreviation, logo and colors, roster fill,
    and an expansion audit row. Mid-season acknowledge is ignored. Colors, park,
    owner, and rivalries stay on the team edit form.
    """
    return create_club_team(db, payload)


@router.get("/picker")
def list_teams_picker(include_national: bool = Query(False), db: Session = Depends(get_db)) -> list[dict]:
    """
    Lightweight team list for dropdowns — identity and branding only, no W-L rebuild.

    Context switcher and tournament authoring use this instead of full `/api/teams`.
    """
    query = select(Team).where(or_(Team.abbreviation.is_(None), ~Team.abbreviation.like("ZXS%")))
    if not include_national:
        query = query.where(club_team_clause())
    teams = list(db.scalars(query.order_by(Team.name, Team.nick_name)).all())
    league_ids = {team.league_id for team in teams if team.league_id is not None}
    leagues = {
        league.id: league
        for league in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    } if league_ids else {}
    rows: list[dict] = []
    for team in teams:
        league = leagues.get(team.league_id) if team.league_id else None
        payload = team_card_payload(team, league)
        if is_national_team(team):
            payload["league_name"] = "National"
            payload["league_abbreviation"] = "NAT"
        rows.append(payload)
    return rows


@router.get("/{team_id}")
def get_team(team_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return core team identity, colors, logos, record, and parent league object.

    Team Detail header shows city/name, abbreviation, league badge, and W-L.
    National teams show `is_national` and may redirect to `/nations/:id` in UI.
    """
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="Team not found.")
    league = db.get(League, team.league_id) if team.league_id else None
    wins, losses = current_team_record(db, team)
    team.wins, team.losses = wins, losses
    payload = {
        **team_payload(team, league),
        "league": league_payload(league) if league else None,
    }
    from backend.sim.ownership import ownership_view

    payload["ownership"] = ownership_view(db, team)
    return _attach_nation_quality(db, team, payload)


@router.get("/{team_id}/profile")
def get_team_profile(team_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return the rich profile bundle: honors, tournament runs, title stat boxes.

    Team Detail loads this for trophy counts (league titles, WBC, GAC), best
    finishes, and narrative history blocks below the header.
    """
    profile = build_team_profile(db, team_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Team not found.")
    return profile


@router.post("/{team_id}/retired-numbers")
def post_retired_number(
    team_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
) -> dict:
    """
    Retire the number a player wore most for this franchise.

    The body is ``player_id`` only. The stored number is the most-worn uniform
    for this club, and the player must have five or more seasons here.
    National teams are refused. A number already retired for someone else is refused.
    """
    raw_player_id = payload.get("player_id")
    if raw_player_id is None:
        raise HTTPException(status_code=400, detail="player_id is required.")
    try:
        player_id = int(raw_player_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="player_id must be an integer.") from exc
    raw_season = payload.get("season_retired")
    season_retired = None
    if raw_season is not None:
        try:
            season_retired = int(raw_season)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="season_retired must be an integer.") from exc
    try:
        result = retire_player_number(
            db,
            franchise_id=team_id,
            player_id=player_id,
            season_retired=season_retired,
        )
    except RetirementRefused as exc:
        if exc.reason == "number_taken":
            status = 409
        elif exc.reason in {"team_not_found", "player_not_found"}:
            status = 404
        else:
            status = 400
        raise HTTPException(status_code=status, detail=exc.detail) from exc
    db.commit()
    return result


def _rivalry_http_error(exc: RivalryRefused) -> HTTPException:
    if exc.reason in {"team_not_found", "pair_not_found"}:
        status = 404
    else:
        status = 400
    return HTTPException(status_code=status, detail=exc.detail)


@router.post("/{team_id}/rivals")
def post_rival(
    team_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
) -> dict:
    """
    Author a rivalry between this club and another club.

    The body is ``rival_team_id``. The pair is stored once, regardless of which
    club is named first. Repeating the same pair returns the existing row.
    National teams are refused. Results and standings are not consulted.
    """
    raw_rival_id = payload.get("rival_team_id")
    if raw_rival_id is None:
        raise HTTPException(status_code=400, detail="rival_team_id is required.")
    try:
        rival_team_id = int(raw_rival_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="rival_team_id must be an integer.") from exc
    try:
        result = author_rival_pair(db, team_id=team_id, rival_team_id=rival_team_id)
    except RivalryRefused as exc:
        raise _rivalry_http_error(exc) from exc
    db.commit()
    return result


@router.delete("/{team_id}/rivals/{rival_team_id}")
def delete_rival(team_id: int, rival_team_id: int, db: Session = Depends(get_db)) -> dict:
    """Remove one commissioner-authored rivalry. Both club pages drop the pair."""
    try:
        result = remove_rival_pair(db, team_id=team_id, rival_team_id=rival_team_id)
    except RivalryRefused as exc:
        raise _rivalry_http_error(exc) from exc
    db.commit()
    return result


# =============================================================================
# National Elo chart
# =============================================================================


@router.get("/{team_id}/timeline")
def get_team_timeline(team_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return season-by-season performance modes for the team timeline chart (SIM-343).

    Modes: league games back (clubs), playoff / GAC / tournament placement, and
    XII conference tier (national teams only). Missing seasons are omitted; the chart leaves gaps.
    """
    timeline = build_team_timeline(db, team_id)
    if timeline is None:
        raise HTTPException(status_code=404, detail="Team not found.")
    return timeline


@router.get("/{team_id}/elo-history")
def get_team_elo_history(team_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return Elo rating time series for a national team (empty for clubs).

    Nations/Team Detail shows a line chart of world ranking over international
    games. Club teams get empty points so the chart section stays hidden.
    """
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="Team not found.")
    nation_id = nation_id_for_team(db, team)
    if nation_id is None:
        return {"elo_points": [], "rank_points": [], "summary": {}, "scale": {}}
    return nation_elo_history(db, nation_id)


# =============================================================================
# Team updates
# =============================================================================


@router.patch("/{team_id}")
def patch_team(team_id: int, payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Save team edits from Entity Edit (name, nick, colors, league, etc.).

    User sees updated branding on team cards and detail header after save.
    """
    team = update_team_from_payload(db, team_id, payload)
    league = db.get(League, team.league_id) if team.league_id else None
    result = {
        **team_payload(team, league),
        "league": league_payload(league) if league else None,
    }
    return _attach_nation_quality(db, team, result)


# =============================================================================
# Roster, schedule, stats, history
# =============================================================================


@router.get("/{team_id}/roster")
def get_team_roster(team_id: int, db: Session = Depends(get_db)) -> list[dict]:
    """
    Return club roster players with current-season skill ratings.

    National teams still use the eligibility pool. Club teams include reserve-list
    players (SIM-301) so commissioners can move them between active and reserve.
    """
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="Team not found")
    if team.league_id is None:
        players = sorted(
            active_players_for_team(db, team),
            key=lambda player: (player.position, player.name),
        )
    else:
        from backend.roster_limits import club_players, player_roster_list

        players = sorted(
            club_players(db, int(team.id)),
            key=lambda player: (player_roster_list(player), player.position, player.name),
        )
    current_season = resolve_season(db)
    if not players:
        return []
    player_ids = [player.id for player in players]
    current_skills = {}
    for chunk in iter_id_chunks(player_ids):
        for row in db.scalars(
            select(PlayerSkills).where(
                PlayerSkills.season == current_season,
                PlayerSkills.player_id.in_(chunk),
            )
        ).all():
            current_skills[row.player_id] = row
    from backend.roster_limits import player_roster_list

    return [
        {
            "id": player.id,
            "name": player.name,
            "position": player.position,
            "age": player.age,
            "bats": player.bats,
            "throws": player.throws,
            "roster_list": player_roster_list(player),
            "skills": skills_payload(current_skills[player.id]) if player.id in current_skills else None,
        }
        for player in players
    ]


@router.patch("/{team_id}/roster/{player_id}")
def patch_team_roster_player(
    team_id: int,
    player_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
) -> dict:
    """Move a club player between active and reserve (SIM-301 roster caps)."""
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="Team not found")
    if team.league_id is None:
        raise HTTPException(status_code=400, detail="National-team pools do not use active/reserve lists.")
    player = db.get(Player, player_id)
    if player is None or player.team_id != team.id:
        raise HTTPException(status_code=404, detail="Player not found on this team")
    roster_list = payload.get("roster_list")
    if roster_list is None:
        raise HTTPException(status_code=400, detail="roster_list is required.")
    from backend.roster_limits import RosterLimitError, player_roster_list, set_player_roster_list

    try:
        set_player_roster_list(db, player, str(roster_list))
        db.commit()
    except RosterLimitError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "id": player.id,
        "team_id": team.id,
        "roster_list": player_roster_list(player),
    }


@router.get("/{team_id}/schedule")
def get_team_schedule(
    team_id: int,
    preview: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> list[dict]:
    """
    Return games where this team is home or away, in date order.

    With `preview=1` (Team Detail) the user sees ~8 recent finals plus ~8 upcoming
    games. Without preview, every game in date order is returned.
    """
    team_filter = (Game.home_team_id == team_id) | (Game.away_team_id == team_id)
    if preview:
        recent_final = db.scalars(
            select(Game)
            .where(team_filter, Game.status == "final")
            .order_by(Game.date.desc(), Game.id.desc())
            .limit(8)
        ).all()
        upcoming = db.scalars(
            select(Game)
            .where(team_filter, Game.status != "final")
            .order_by(Game.date, Game.id)
            .limit(8)
        ).all()
        games = list(reversed(recent_final)) + list(upcoming)
        return game_payloads(db, games, include_park_details=False)

    games = db.scalars(select(Game).where(team_filter).order_by(Game.date, Game.id)).all()
    return game_payloads(db, games)


@router.get("/{team_id}/stats")
def get_team_stats(team_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return team season totals plus top-10 batters and pitchers by plus-stats.

    Team totals come from this team's final-game box scores (works for club and
    national squads). Club leaders use PlayerSeasonStats; national leaders use
    PlayerTournamentStats for the current season (international tournament lines).
    """
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="Team not found.")

    season = resolve_season(db)
    if is_national_team(team):
        rows = list(
            db.scalars(
                select(PlayerTournamentStats).where(
                    PlayerTournamentStats.team_id == team_id,
                    PlayerTournamentStats.season == season,
                )
            )
        )
        # A player may appear in multiple tournaments the same season — merge for leaders.
        merged = _merge_tournament_stat_rows(rows)
        batting = sorted(
            [row for row in merged if (row.ab or 0) > 0],
            key=lambda row: (row.ops_plus, row.hr, row.rbi),
            reverse=True,
        )[:10]
        pitching = sorted(
            [row for row in merged if (row.ip or 0) > 0],
            key=lambda row: (row.era_plus, row.so),
            reverse=True,
        )[:10]
        player_ids = {row.player_id for row in [*batting, *pitching]}
        players = {
            player.id: player
            for player in db.scalars(select(Player).where(Player.id.in_(player_ids))).all()
        } if player_ids else {}
        batting_rows = [
            tournament_stats_payload(row)
            | {
                "player_id": row.player_id,
                "player_name": players[row.player_id].name if row.player_id in players else None,
                "position": players[row.player_id].position if row.player_id in players else None,
            }
            for row in batting
        ]
        pitching_rows = [
            tournament_stats_payload(row)
            | {
                "player_id": row.player_id,
                "player_name": players[row.player_id].name if row.player_id in players else None,
                "position": players[row.player_id].position if row.player_id in players else None,
            }
            for row in pitching
        ]
        stamp_park_scalars(db, batting_rows)
        stamp_park_scalars(db, pitching_rows)
        return {
            "season": season,
            "team": _team_season_totals(db, team_id, season),
            "batting": batting_rows,
            "pitching": pitching_rows,
        }

    rows = db.scalars(
        select(PlayerSeasonStats).where(
            PlayerSeasonStats.team_id == team_id,
            PlayerSeasonStats.season == season,
        )
    ).all()
    batting = sorted(rows, key=lambda row: (row.ops_plus, row.hr, row.rbi), reverse=True)[:10]
    pitching = sorted(
        [row for row in rows if (row.ip or 0) > 0],
        key=lambda row: (row.era_plus, row.so),
        reverse=True,
    )[:10]
    player_ids = {row.player_id for row in [*batting, *pitching]}
    players = {
        player.id: player
        for player in db.scalars(select(Player).where(Player.id.in_(player_ids))).all()
    } if player_ids else {}
    batting_rows = [
        season_stats_payload(row)
        | {
            "player_id": row.player_id,
            "player_name": players[row.player_id].name if row.player_id in players else None,
            "position": players[row.player_id].position if row.player_id in players else None,
        }
        for row in batting
    ]
    pitching_rows = [
        season_stats_payload(row)
        | {
            "player_id": row.player_id,
            "player_name": players[row.player_id].name if row.player_id in players else None,
            "position": players[row.player_id].position if row.player_id in players else None,
        }
        for row in pitching
    ]
    stamp_park_scalars(db, batting_rows)
    stamp_park_scalars(db, pitching_rows)
    return {
        "season": season,
        "team": _team_season_totals(db, team_id, season),
        "batting": batting_rows,
        "pitching": pitching_rows,
    }


def _merge_tournament_stat_rows(rows: list[PlayerTournamentStats]) -> list[PlayerTournamentStats]:
    """Combine multiple tournament lines for the same player into one display row."""
    by_player: dict[int, PlayerTournamentStats] = {}
    for row in rows:
        existing = by_player.get(row.player_id)
        if existing is None:
            existing = PlayerTournamentStats(
                player_id=row.player_id,
                tournament_id=row.tournament_id,
                season=row.season,
                team_id=row.team_id,
                games=row.games,
                ab=row.ab,
                hits=row.hits,
                doubles=row.doubles,
                triples=row.triples,
                hr=row.hr,
                runs=row.runs,
                rbi=row.rbi,
                bb=row.bb,
                so=row.so,
                sb=row.sb,
                cs=row.cs,
                gs=row.gs,
                ip=row.ip,
                h=row.h,
                er=row.er,
                runs_allowed=row.runs_allowed,
                hr_allowed=row.hr_allowed,
            )
            by_player[row.player_id] = existing
        else:
            existing.games += row.games
            existing.ab += row.ab
            existing.hits += row.hits
            existing.doubles += row.doubles
            existing.triples += row.triples
            existing.hr += row.hr
            existing.runs += row.runs
            existing.rbi += row.rbi
            existing.bb += row.bb
            existing.so += row.so
            existing.sb += row.sb
            existing.cs += row.cs
            existing.gs += row.gs
            existing.ip = round(existing.ip + row.ip, 1)
            existing.h += row.h
            existing.er += row.er
            existing.runs_allowed += row.runs_allowed
            existing.hr_allowed += row.hr_allowed
        recompute_batting_rates(existing)
        recompute_pitching_rates(existing)
    return list(by_player.values())


def _team_season_totals(db: Session, team_id: int, season: int) -> dict:
    """Aggregate team batting/pitching from final-game box scores this season.

    National teams do not write PlayerSeasonStats under the national team_id
    (club season lines stay on the club), so box scores are the source of truth
    for both club and international squads.
    """
    games = list(
        db.scalars(
            select(Game).where(
                Game.season == season,
                Game.status == "final",
                or_(Game.home_team_id == team_id, Game.away_team_id == team_id),
            )
        )
    )
    game_ids = [g.id for g in games]
    runs = 0
    runs_allowed = 0
    for g in games:
        if g.home_team_id == team_id:
            runs += int(g.home_score or 0)
            runs_allowed += int(g.away_score or 0)
        else:
            runs += int(g.away_score or 0)
            runs_allowed += int(g.home_score or 0)

    lines = (
        list(
            db.scalars(
                select(BoxScoreLinePlayer).where(
                    BoxScoreLinePlayer.game_id.in_(game_ids),
                    BoxScoreLinePlayer.team_id == team_id,
                )
            )
        )
        if game_ids
        else []
    )
    bat = [ln for ln in lines if not ln.is_pitcher]
    pit = [ln for ln in lines if ln.is_pitcher]

    ab = sum(int(ln.ab or 0) for ln in bat)
    hits = sum(int(ln.h or 0) for ln in bat)
    doubles = sum(int(ln.doubles or 0) for ln in bat)
    triples = sum(int(ln.triples or 0) for ln in bat)
    hr = sum(int(ln.hr or 0) for ln in bat)
    bb_bat = sum(int(ln.bb or 0) for ln in bat)

    ip = round(sum(float(ln.ip or 0) for ln in pit), 1)
    er = sum(int(ln.er or 0) for ln in pit)
    hits_allowed = sum(int(ln.h or 0) for ln in pit)
    bb_pit = sum(int(ln.bb or 0) for ln in pit)
    so_pit = sum(int(ln.so or 0) for ln in pit)
    # Approximate BF from outs + hits + walks (box scores omit HBP/SF).
    outs = int(round(ip * 3))
    batters_faced = (outs + hits_allowed + bb_pit) if pit else 0

    total_bases = hits + doubles + 2 * triples + 3 * hr
    obp_den = ab + bb_bat
    avg = (hits / ab) if ab else 0.0
    obp = ((hits + bb_bat) / obp_den) if obp_den else 0.0
    slg = (total_bases / ab) if ab else 0.0
    era = (er * 9 / ip) if ip else 0.0
    whip = ((hits_allowed + bb_pit) / ip) if ip else 0.0
    k_pct = (so_pit / batters_faced) if batters_faced else 0.0
    bb_pct = (bb_pit / batters_faced) if batters_faced else 0.0

    return {
        "runs": runs,
        "hr": hr,
        "hits": hits,
        "avg": round(avg, 3),
        "obp": round(obp, 3),
        "slg": round(slg, 3),
        "era": round(era, 2),
        "so": so_pit,
        "k_pct": round(k_pct, 3),
        "whip": round(whip, 2),
        "bb": bb_pit,
        "bb_pct": round(bb_pct, 3),
        "runs_allowed": runs_allowed,
        "ip": ip,
    }


@router.get("/{team_id}/history")
def get_team_history(team_id: int, db: Session = Depends(get_db)) -> list[dict]:
    """
    Return season-by-season archived rows for the team.

    Shows each year's W-L, final standing, league/division ids, and promotion
    or relegation movement flag for history tables on the profile page.
    """
    from backend.sim_clock import EPOCH_YEAR

    history = db.scalars(
        select(TeamSeasonHistory)
        .where(
            TeamSeasonHistory.team_id == team_id,
            TeamSeasonHistory.season >= EPOCH_YEAR,
        )
        .order_by(TeamSeasonHistory.season.desc())
    ).all()
    return [
        {
            "season": row.season,
            "league_id": row.league_id,
            "division_id": row.division_id,
            "wins": row.wins,
            "losses": row.losses,
            "final_standing": row.final_standing,
            "movement": row.movement,
        }
        for row in history
    ]
