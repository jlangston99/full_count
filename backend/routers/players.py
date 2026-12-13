"""
FILE GUIDE — Players (rosters, stats, editing)
==============================================

API area: Player directory, career pages, and admin edits to bio/skills.

Example URLs:
  GET   /api/players?season=2026&stat=ops_plus&limit=500
  GET   /api/players/directory
  POST  /api/players
  GET   /api/players/{id}
  PATCH /api/players/{id}
  PATCH /api/players/{id}/skills

Who calls it:
  - Players.jsx — sortable league-wide player table for the current season.
  - Player.jsx — player card with career stats, tournament stats, and skills history.
  - EntityEdit.jsx — edit name, team, position, etc.
  - PlayerSkillsEdit.jsx — edit rating sliders for the current season.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.authoring_create import create_player_from_payload
from backend.database import get_db
from backend.park_adjustment import stamp_park_scalars
from backend.awards import list_player_awards
from backend.hall_of_fame import get_inductee_for_player
from backend.retired_numbers import list_for_player as list_retired_numbers_for_player
from backend.milestones import list_player_milestones
from backend.models import (
    League,
    Nation,
    Player,
    PlayerSeasonStats,
    PlayerSkills,
    PlayerSplitStats,
    PlayerTournamentStats,
    Team,
    TeamSeasonHistory,
    Tournament,
)
from backend.serializers import (
    _national_team_id_by_name,
    player_payload,
    season_stats_payload,
    skills_payload,
    team_payload,
)
from backend.sim.development_pt import aggregate_playing_time, development_multiplier, playing_time_summary
from backend.team_records import resolve_season
from backend.team_scope import is_national_team
from backend.team_profile import player_trophy_case
from backend.tournament_player_stats import tournament_stats_payload
from backend.updates import update_player_from_payload, update_player_skills_from_payload


router = APIRouter(prefix="/api/players", tags=["players"])


def _current_contract_payload(db: Session, player: Player, team: Team | None) -> dict:
    from backend.sim.free_agent_offers import current_contract_for_player

    return current_contract_for_player(db, player, team)


def _nation_for_player(db: Session, player: Player) -> Nation | None:
    return db.get(Nation, player.nation_id) if player.nation_id else None


def _secondary_nation_for_player(db: Session, player: Player) -> Nation | None:
    secondary_id = getattr(player, "secondary_nation_id", None)
    return db.get(Nation, secondary_id) if secondary_id else None


def _nt_payload_context(db: Session) -> dict:
    """Current season and the national-team switch rule for eligibility display."""
    from backend.models import CurrentSeasonState
    from backend.nt_switch import get_nt_switch_policy

    mode, param = get_nt_switch_policy(db)
    state = db.get(CurrentSeasonState, 1)
    return {
        "season": state.season if state is not None else None,
        "lock_enabled": mode == "season",
        "nt_mode": mode,
        "nt_param": param,
    }


def _nt_appearances_for(db: Session, player_id: int) -> list[tuple]:
    from backend.nt_switch import load_nt_appearances

    return load_nt_appearances(db, [player_id]).get(player_id, [])


# =============================================================================
# Player list & detail
# =============================================================================


@router.get("")
def list_players(
    league: int | None = None,
    season: int | None = None,
    position: str | None = None,
    stat: str = Query(default="ops_plus"),
    limit: int = Query(default=500, le=1000),
    db: Session = Depends(get_db),
) -> list[dict]:
    """
    Return players ranked by a season stat (default OPS+), with team branding.

    Players page shows name, position, team logo/colors, and the chosen stat
    column for everyone with stats that season. Filters narrow by league or
    position (e.g. only SS, only ESL hitters).
    """
    resolved_season = resolve_season(db, season)
    sort_column = getattr(PlayerSeasonStats, stat, PlayerSeasonStats.ops_plus)

    query = (
        select(PlayerSeasonStats, Player, Team)
        .join(Player, Player.id == PlayerSeasonStats.player_id)
        .outerjoin(Team, Team.id == Player.team_id)
        .where(PlayerSeasonStats.season == resolved_season)
    )
    if league is not None:
        query = query.where(Team.league_id == league)
    if position:
        query = query.where(Player.position == position)
    # Amateurs and free agents have their own directories.
    query = query.where(Player.player_status.notin_(("amateur", "free_agent")))
    query = query.order_by(sort_column.desc()).limit(limit)

    rows = db.execute(query).all()
    league_ids = {team.league_id for _, _, team in rows if team is not None and team.league_id is not None}
    leagues = {
        row.id: row
        for row in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    } if league_ids else {}
    nation_ids: set[int] = set()
    for _, player, _ in rows:
        if player.nation_id is not None:
            nation_ids.add(player.nation_id)
        secondary_id = getattr(player, "secondary_nation_id", None)
        if secondary_id is not None:
            nation_ids.add(secondary_id)
    nations = {
        row.id: row
        for row in db.scalars(select(Nation).where(Nation.id.in_(nation_ids))).all()
    } if nation_ids else {}
    national_team_ids = _national_team_id_by_name(db)
    nt_context = _nt_payload_context(db)
    from backend.nt_switch import load_nt_appearances

    nt_appearances = load_nt_appearances(db, [player.id for _, player, _ in rows])

    payload_rows = []
    for stats, player, team in rows:
        nation = nations.get(player.nation_id) if player.nation_id else None
        secondary = nations.get(player.secondary_nation_id) if getattr(player, "secondary_nation_id", None) else None
        row = {
            **player_payload(
                player,
                team,
                nation,
                secondary,
                national_team_ids=national_team_ids,
                nt_appearances=nt_appearances.get(player.id, []),
                **nt_context,
            ),
            "season_stats": season_stats_payload(stats),
        }
        if team:
            team_league = leagues.get(team.league_id) if team.league_id else None
            team_data = team_payload(team, team_league)
            row.update(
                {
                    "abbreviation": team_data["abbreviation"],
                    "city": team_data["city"],
                    "country": team_data["country"],
                    "location_label": team_data["location_label"],
                    "city_geography_match": team_data["city_geography_match"],
                    "region_abbreviation": team_data.get("region_abbreviation"),
                    "country_abbreviation": team_data.get("country_abbreviation"),
                    "league_id": team.league_id,
                    "league_name": team_league.name if team_league else None,
                    "league_abbreviation": team_league.abbreviation if team_league else None,
                    "logo_path": team_data["logo_path"],
                    "logo_paths": team_data["logo_paths"],
                    "color_primary": team_data["color_primary"],
                    "color_secondary": team_data["color_secondary"],
                }
            )
        else:
            row.update({"league_id": None, "league_name": None, "league_abbreviation": None})
        payload_rows.append(row)
    return payload_rows


@router.get("/directory")
def list_directory(
    season: int | None = None,
    all_players: bool = Query(default=False, alias="all"),
    on_roster: bool = Query(default=True),
    retired: bool = Query(default=False),
    q: str | None = None,
    location: str | None = None,
    nation_id: int | None = None,
    nation_id_b: int | None = None,
    position: str | None = None,
    min_age: int | None = Query(default=None, ge=0, le=80),
    max_age: int | None = Query(default=None, ge=0, le=80),
    hof: str | None = Query(default=None, pattern="^(yes|no)$"),
    retired_number: str | None = Query(default=None, pattern="^(yes|no)$"),
    limit: int = Query(default=250, ge=1, le=200000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict:
    """
    Player List directory. Queries the player table, not only current-season stats.

    ``all=true`` lists every status. Otherwise On club roster / Retired select
    the pool; both off is free agents. ``total`` is the full match count even
    when the page is limited.
    """
    from backend.player_directory import list_player_directory

    return list_player_directory(
        db,
        season=season,
        all_players=all_players,
        on_roster=on_roster,
        retired=retired,
        q=q,
        location=location,
        nation_id=nation_id,
        nation_id_b=nation_id_b,
        position=position,
        min_age=min_age,
        max_age=max_age,
        hof=hof,
        retired_number=retired_number,
        limit=limit,
        offset=offset,
    )


@router.get("/amateurs")
def list_amateurs(
    nation_id: int | None = None,
    age: int | None = None,
    position: str | None = None,
    season: int | None = None,
    limit: int = Query(default=500, le=2000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict:
    """
    Amateur directory for the youth pool and youth events. There is no draft.

    Filters by nation, age, and position. Rows include skills and nation.
    Pro counting stats are empty until the player is signed. There is no U15
    event — youth_events lists U18 and/or U21 only.
    """
    from backend.sim.youth_players import amateur_directory_rows

    resolved_season = resolve_season(db, season)
    rows = amateur_directory_rows(
        db,
        nation_id=nation_id,
        age=age,
        position=position,
        season=resolved_season,
        limit=limit,
        offset=offset,
    )
    return {
        "season": resolved_season,
        "count": len(rows),
        "players": rows,
    }


@router.get("/free-agents")
def list_free_agents(
    nation_id: int | None = None,
    position: str | None = None,
    min_overall: int | None = Query(default=None, ge=0, le=80),
    season: int | None = None,
    limit: int = Query(default=500, le=2000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> dict:
    """
    Free-agent pool: active pros with no club.

    Filters by position, nation, and minimum overall. There is no contract
    or bid data — clubs sign these players in the offseason.
    """
    from backend.sim.free_agency import query_free_agents

    resolved_season = resolve_season(db, season)
    rows = query_free_agents(
        db,
        nation_id=nation_id,
        position=position,
        min_overall=min_overall,
        season=resolved_season,
        limit=limit,
        offset=offset,
    )
    return {
        "season": resolved_season,
        "count": len(rows),
        "players": rows,
    }


def _attach_career_competitions(
    db: Session,
    stat_rows: list[PlayerSeasonStats],
    payloads: list[dict],
) -> None:
    """Add the season's league and club so the Stats page can filter by league, not by year."""
    team_ids = {row.team_id for row in stat_rows if row.team_id is not None}
    teams = {
        row.id: row
        for row in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    seasons = {row.season for row in stat_rows}
    history_rows = (
        list(
            db.scalars(
                select(TeamSeasonHistory).where(
                    TeamSeasonHistory.team_id.in_(team_ids),
                    TeamSeasonHistory.season.in_(seasons),
                )
            ).all()
        )
        if team_ids and seasons
        else []
    )
    history = {(row.team_id, row.season): row for row in history_rows}
    league_ids: set[int] = set()
    for stats, payload in zip(stat_rows, payloads, strict=True):
        team = teams.get(stats.team_id) if stats.team_id else None
        archived = history.get((stats.team_id, stats.season)) if stats.team_id else None
        league_id = None
        if archived is not None and archived.league_id is not None:
            league_id = archived.league_id
        elif team is not None and team.league_id is not None:
            league_id = team.league_id
        payload["team_name"] = team.name if team else None
        payload["team_abbreviation"] = team.abbreviation if team else None
        payload["is_national"] = bool(team and is_national_team(team))
        payload["league_id"] = league_id
        if league_id is not None:
            league_ids.add(league_id)
    leagues = {
        row.id: row
        for row in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    } if league_ids else {}
    for payload in payloads:
        league = leagues.get(payload.get("league_id"))
        payload["league_name"] = league.name if league else None
        payload["league_abbreviation"] = league.abbreviation if league else None


@router.get("/{player_id}")
def get_player(player_id: int, db: Session = Depends(get_db)) -> dict:
    """
    Return one player with team, nation, skills history, and career stat lines.

    Player page header shows bio (age, bats/throws, position); tables below list
    every season's counting stats and skill ratings over time.
    """
    player = db.get(Player, player_id)
    if player is None:
        raise HTTPException(status_code=404, detail="Player not found.")
    team = db.get(Team, player.team_id) if player.team_id else None
    nation = _nation_for_player(db, player)
    secondary_nation = _secondary_nation_for_player(db, player)
    skills = db.scalars(select(PlayerSkills).where(PlayerSkills.player_id == player_id).order_by(PlayerSkills.season.desc())).all()
    stats = db.scalars(select(PlayerSeasonStats).where(PlayerSeasonStats.player_id == player_id).order_by(PlayerSeasonStats.season.desc())).all()
    tournament_rows = list(
        db.scalars(
            select(PlayerTournamentStats)
            .where(PlayerTournamentStats.player_id == player_id)
            .order_by(PlayerTournamentStats.season.desc(), PlayerTournamentStats.tournament_id.desc())
        )
    )
    tournament_ids = {row.tournament_id for row in tournament_rows}
    tournaments = {
        row.id: row
        for row in db.scalars(select(Tournament).where(Tournament.id.in_(tournament_ids))).all()
    } if tournament_ids else {}
    team_ids = {row.team_id for row in tournament_rows if row.team_id is not None}
    teams_by_id = {
        row.id: row
        for row in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    tournament_payloads = []
    for row in tournament_rows:
        payload = tournament_stats_payload(row, tournaments.get(row.tournament_id))
        squad = teams_by_id.get(row.team_id) if row.team_id else None
        payload["team_abbreviation"] = squad.abbreviation if squad else None
        payload["team_name"] = squad.name if squad else None
        payload["is_national"] = bool(squad and is_national_team(squad))
        tournament_payloads.append(payload)
    split_rows = list(
        db.scalars(
            select(PlayerSplitStats)
            .where(PlayerSplitStats.player_id == player_id)
            .order_by(PlayerSplitStats.season.desc(), PlayerSplitStats.split_type, PlayerSplitStats.split_value)
        ).all()
    )
    latest_skills = skills[0] if skills else None
    # Prefer last completed season with any PA/IP; fall back to newest stats row.
    pt_season = None
    for row in stats:
        if (row.pa or 0) > 0 or float(row.ip or 0) > 0:
            pt_season = row.season
            break
    if pt_season is None and stats:
        pt_season = stats[0].season
    last_season_pt = None
    if pt_season is not None:
        from backend.sim.development import injury_pt_factor
        from backend.sim.injuries import il_days_by_player

        pt = aggregate_playing_time(db, player_id, pt_season)
        last_season_pt = playing_time_summary(pt, multiplier=development_multiplier(pt))
        il_days = il_days_by_player(db, pt_season, player_id).get(player_id, 0)
        last_season_pt["il_days"] = il_days
        last_season_pt["injury_factor"] = round(injury_pt_factor(il_days), 3)

    career_stats = [season_stats_payload(row) for row in stats]
    _attach_career_competitions(db, stats, career_stats)
    stamp_park_scalars(db, career_stats)
    stamp_park_scalars(db, tournament_payloads)

    # SIM-515: read-only club offers for free agents (no negotiation UI).
    fa_offers: list[dict] = []
    if (getattr(player, "player_status", None) or "pro") == "free_agent":
        from backend.sim.free_agent_offers import list_offers_for_player, offer_to_dict

        fa_offers = []
        for offer in list_offers_for_player(db, player_id):
            row = offer_to_dict(offer)
            club = db.get(Team, offer.team_id)
            row["team_name"] = club.name if club is not None else None
            fa_offers.append(row)

    return {
        **player_payload(
            player,
            team,
            nation,
            secondary_nation,
            national_team_ids=_national_team_id_by_name(db),
            nt_appearances=_nt_appearances_for(db, player.id),
            **_nt_payload_context(db),
        ),
        "fa_offers": fa_offers,
        "current_contract": _current_contract_payload(db, player, team),
        "team": team_payload(team) if team else None,
        "current_overall": latest_skills.overall if latest_skills else None,
        "last_season_pt": last_season_pt,
        "skills_history": [skills_payload(row) for row in skills],
        "career_stats": career_stats,
        "tournament_stats": tournament_payloads,
        "trophy_case": player_trophy_case(db, player_id),
        "awards": list_player_awards(db, player_id=player_id),
        "milestones": list_player_milestones(db, player_id=player_id),
        "hall_of_fame": get_inductee_for_player(db, player_id),
        "retired_numbers": list_retired_numbers_for_player(db, player_id),
        "split_stats": [
            {
                "season": row.season,
                "split_type": row.split_type,
                "split_value": row.split_value,
                "games": row.games,
                "pa": row.pa,
                "ab": row.ab,
                "hits": row.hits,
                "doubles": row.doubles,
                "triples": row.triples,
                "hr": row.hr,
                "runs": row.runs,
                "rbi": row.rbi,
                "bb": row.bb,
                "so": row.so,
                "hbp": row.hbp,
                "sf": row.sf,
                "avg": row.avg,
                "obp": row.obp,
                "slg": row.slg,
                "ip": row.ip,
                "er": row.er,
                "h_allowed": row.h_allowed,
                "bb_allowed": row.bb_allowed,
                "so_pitched": row.so_pitched,
                "era": row.era,
            }
            for row in split_rows
        ],
    }


@router.get("/{player_id}/milestones")
def get_player_milestones(player_id: int, db: Session = Depends(get_db)) -> list[dict]:
    """Return career/season milestone timeline for one player (SIM-235)."""
    player = db.get(Player, player_id)
    if player is None:
        raise HTTPException(status_code=404, detail="Player not found.")
    return list_player_milestones(db, player_id=player_id)


# =============================================================================
# Player create & updates
# =============================================================================


@router.post("")
def create_player(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """Create a player from name, position, team, and age. Skills stay a follow-up."""
    player = create_player_from_payload(db, payload)
    team = db.get(Team, player.team_id) if player.team_id else None
    return {
        **player_payload(
            player,
            team,
            _nation_for_player(db, player),
            _secondary_nation_for_player(db, player),
            national_team_ids=_national_team_id_by_name(db),
            nt_appearances=_nt_appearances_for(db, player.id),
            **_nt_payload_context(db),
        ),
        "team": team_payload(team) if team else None,
    }


@router.patch("/{player_id}")
def patch_player(player_id: int, payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Save editable player fields from Entity Edit (name, team assignment, etc.).

    After save the user sees updated bio on the player page and in list tables.
    """
    player = update_player_from_payload(db, player_id, payload)
    team = db.get(Team, player.team_id) if player.team_id else None
    return {
        **player_payload(
            player,
            team,
            _nation_for_player(db, player),
            _secondary_nation_for_player(db, player),
            national_team_ids=_national_team_id_by_name(db),
            nt_appearances=_nt_appearances_for(db, player.id),
            **_nt_payload_context(db),
        ),
        "team": team_payload(team) if team else None,
    }


@router.patch("/{player_id}/skills")
def patch_player_skills(player_id: int, payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Save skill ratings for a season from Player Skills Edit.

    The user sees the new contact/power/eye/etc. values on save; response is the
    skills row for that season only.
    """
    skills = update_player_skills_from_payload(db, player_id, payload)
    return skills_payload(skills)
