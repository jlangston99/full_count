from __future__ import annotations

"""
FILE GUIDE — API response builders (serializers)
================================================
What this file does:
    Converts database models (Team, Game, Tournament, etc.) into JSON-friendly
    dictionaries for the frontend — including logos, venues, brackets, and stats.

Who calls it:
    Nearly every API router in backend/routers/ imports these payload functions.

Key concepts:
    - Payload: a plain dict sent as JSON to the browser.
    - Lookups: batch-load related divisions/subleagues to avoid N+1 queries.
"""

import math
import re
from collections import Counter, defaultdict
import copy
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

def _schedule_sort_tuple(db, tournament) -> tuple[int, int, int]:
    from backend.sim.season_schedule import schedule_sort_tuple

    return schedule_sort_tuple(db, tournament)
from backend.sim_clock import clock_fields
from backend.tournament_entrant_counts import tournament_entrant_counts, tournament_total_entrants
from backend.tournament_host_selection import host_payload_fields
from backend.tournament_advancement_markers import compute_pool_advancement_markers, compute_pool_standing_map
from backend.nation_ratings import (
    official_rating_payload,
    rating_for_team,
    rating_lookup,
    rating_lookup_at_event_start,
)
from backend.models import (
    BerthRecipe,
    BoxScoreLinePlayer,
    CurrentSeasonState,
    Game,
    GameLog,
    GACQualifierSpot,
    QualifierSpot,
    League,
    LeagueDivision,
    LeagueSubLeague,
    Nation,
    Player,
    PlayerSeasonStats,
    PlayerSkills,
    Team,
    Tournament,
    TournamentAdvancementRule,
    TournamentEntry,
    TournamentGame,
    TournamentGroup,
    TournamentStage,
    TransactionLog,
)

from backend.logo_utils import resolve_logo_path, resolve_logo_variants
from backend.standings_bar import coerce_standings_bar
from backend.tournament_advancement_descriptions import describe_advancement_rule
from backend.team_scope import is_national_team
from backend.team_location import team_location_fields
from backend.ballpark import get_ballpark, resolve_game_venue
from backend.park_adjustment import altitude_index
from backend.home_venue import resolve_home_venue_city, venue_label
from backend.team_ballpark import ballpark_summary
from backend.tournament_champions import tournament_champion_entries_by_id


def _logo_folder_for_team(team: Team) -> str:
    return "nations" if is_national_team(team) else "teams"


def _standings_bar_field(team: Team) -> dict | None:
    """Authored bar when set; null lets the client use the logo palette."""
    return coerce_standings_bar(getattr(team, "standings_bar", None))


def _heal_empty_logo_path(entity: Team | League | Tournament, resolved_main: str | None) -> None:
    """When DB logo_path is empty but disk has a match, persist the resolved path."""
    if not resolved_main or entity.logo_path:
        return
    entity.logo_path = resolved_main
    session = object_session(entity)
    if session is not None:
        session.info["pending_logo_heals"] = True


def _logo_fields(
    folder: str,
    name: str,
    nick_name: str | None,
    stored_path: str | None,
) -> dict:
    variants = resolve_logo_variants(folder, name, nick_name)
    main_path = variants.get("main")
    allowed_paths = set(variants.values())
    stored_path = stored_path if stored_path and (not allowed_paths or stored_path in allowed_paths) else None
    return {
        "logo_path": main_path or stored_path,
        "logo_paths": variants,
        "logo_missing": not variants,
    }


def _league_rule_fields(league: League) -> dict:
    """On-field rule pack columns, including chains stored as JSON."""
    from backend.rule_pack import pack_from_league, pack_to_dict

    return pack_to_dict(pack_from_league(league))


def league_payload(league: League) -> dict:
    """Serialize one league for API responses."""
    logos = _logo_fields("leagues", league.name, league.abbreviation, league.logo_path)
    _heal_empty_logo_path(league, logos["logo_path"] if logos["logo_paths"] else None)
    return {
        "id": league.id,
        "name": league.name,
        "abbreviation": league.abbreviation,
        "region": league.region,
        "type": league.type,
        "level": league.level,
        "prestige": getattr(league, "prestige", 5) or 5,
        "uses_dh": league.uses_dh,
        # SIM-247 / SIM-293: on-field rule pack (getattr-safe for partially migrated sessions).
        **_league_rule_fields(league),
        "logo_path": logos["logo_path"],
        "logo_paths": logos["logo_paths"],
        "logo_missing": logos["logo_missing"],
        "color_primary": league.color_primary,
        "color_secondary": league.color_secondary,
        "current_leader_team_id": league.current_leader_team_id,
    }


def team_card_payload(team: Team, league: League | None = None) -> dict:
    """Identity and branding for lists, games, and pickers — no park rotation queries."""
    folder = _logo_folder_for_team(team)
    nick = team.nick_name if folder == "teams" else team.abbreviation
    logos = _logo_fields(folder, team.name, nick, team.logo_path)
    _heal_empty_logo_path(team, logos["logo_path"] if logos["logo_paths"] else None)
    location = team_location_fields(team)
    return {
        "id": team.id,
        "name": team.name,
        "nick_name": team.nick_name,
        "display_name": (f"{team.name} {team.nick_name or ''}").strip(),
        "abbreviation": team.abbreviation,
        "country": team.country,
        "city": location["city"],
        "home_cities": location["home_cities"],
        "home_venue_policy": location.get("home_venue_policy") or getattr(team, "home_venue_policy", None) or "own",
        "city_geography_match": location["city_geography_match"],
        "region_abbreviation": location.get("region_abbreviation"),
        "region_name": location.get("region_name"),
        "country_abbreviation": location.get("country_abbreviation"),
        "location_label": location["location_label"],
        "league_id": team.league_id,
        "is_national": is_national_team(team),
        "league_name": league.name if league else None,
        "league_abbreviation": league.abbreviation if league else None,
        "logo_path": logos["logo_path"],
        "logo_paths": logos["logo_paths"],
        "logo_missing": logos["logo_missing"],
        "color_primary": team.color_primary,
        "color_secondary": team.color_secondary,
        "standings_bar": _standings_bar_field(team),
        "wins": team.wins,
        "losses": team.losses,
        "ties": int(getattr(team, "ties", 0) or 0),
    }


def team_payload(team: Team, league: League | None = None) -> dict:
    """Serialize one team with logos, colors, and record."""
    folder = _logo_folder_for_team(team)
    nick = team.nick_name if folder == "teams" else team.abbreviation
    logos = _logo_fields(folder, team.name, nick, team.logo_path)
    _heal_empty_logo_path(team, logos["logo_path"] if logos["logo_paths"] else None)
    location = team_location_fields(team)
    ballpark = None
    if getattr(team, "ballpark_id", None):
        session = object_session(team)
        if session is not None:
            from backend.models import Ballpark

            ballpark = session.get(Ballpark, team.ballpark_id)
    park_card = ballpark_summary(ballpark)
    session = object_session(team)
    ballparks: list[dict] = []
    if session is not None and not is_national_team(team):
        from backend.ballpark_rotation import home_ballparks_for_team

        ballparks = [ballpark_summary(park) for park in home_ballparks_for_team(session, team)]
    if not ballparks and park_card.get("id"):
        ballparks = [park_card]
    return {
        "id": team.id,
        "name": team.name,
        "nick_name": team.nick_name,
        "display_name": (f"{team.name} {team.nick_name or ''}").strip(),
        "abbreviation": team.abbreviation,
        "country": team.country,
        "city": location["city"],
        "home_cities": location["home_cities"],
        "home_venue_policy": location.get("home_venue_policy") or getattr(team, "home_venue_policy", None) or "own",
        "debut_season": getattr(team, "debut_season", None),
        "city_geography_match": location["city_geography_match"],
        "region_abbreviation": location.get("region_abbreviation"),
        "region_name": location.get("region_name"),
        "country_abbreviation": location.get("country_abbreviation"),
        "location_label": location["location_label"],
        "league_id": team.league_id,
        "is_national": is_national_team(team),
        "league_name": league.name if league else None,
        "league_abbreviation": league.abbreviation if league else None,
        "division_id": team.division_id,
        "subleague_id": team.subleague_id,
        "ballpark_id": team.ballpark_id if getattr(team, "ballpark_id", None) else None,
        "ballpark_ids": [park["id"] for park in ballparks if park.get("id")],
        "ballparks": ballparks,
        "ballpark": park_card,
        "logo_path": logos["logo_path"],
        "logo_paths": logos["logo_paths"],
        "logo_missing": logos["logo_missing"],
        "color_primary": team.color_primary,
        "color_secondary": team.color_secondary,
        "standings_bar": _standings_bar_field(team),
        "wins": team.wins,
        "losses": team.losses,
        "ties": int(getattr(team, "ties", 0) or 0),
        "parent_team_id": getattr(team, "parent_team_id", None),
    }


def transaction_payload(
    row: TransactionLog,
    *,
    team: Team | None = None,
    player: Player | None = None,
    nation: Nation | None = None,
) -> dict:
    """Serialize one transaction log row with optional related entity snapshots."""
    return {
        "id": row.id,
        "type": row.event_type,
        "season": row.season,
        "headline": row.headline,
        "detail": row.detail,
        "team_id": row.team_id,
        "player_id": row.player_id,
        "nation_id": row.nation_id,
        "team": team_payload(team) if team else None,
        "player": (
            {
                "id": player.id,
                "name": player.name,
                "position": player.position,
                "is_active": player.is_active,
            }
            if player
            else None
        ),
        "nation": (
            {
                "id": nation.id,
                "name": nation.name,
                "abbreviation": nation.abbreviation,
            }
            if nation
            else None
        ),
        "payload": row.payload if isinstance(row.payload, dict) else {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def team_structure_fields(
    team: Team,
    *,
    division_lookup: dict[int, LeagueDivision] | None = None,
    subleague_lookup: dict[int, LeagueSubLeague] | None = None,
) -> dict:
    """Return division and subleague names for a team."""
    division = division_lookup.get(team.division_id) if team.division_id and division_lookup else None
    subleague = subleague_lookup.get(team.subleague_id) if team.subleague_id and subleague_lookup else None
    if subleague is None and division and division.subleague_id and subleague_lookup:
        subleague = subleague_lookup.get(division.subleague_id)
    return {
        "division_name": division.name if division else None,
        "subleague_name": subleague.name if subleague else None,
    }


def structure_lookups(db: Session, teams: list[Team]) -> tuple[dict[int, LeagueDivision], dict[int, LeagueSubLeague]]:
    """Batch-load division and subleague rows for a list of teams."""
    division_ids = {team.division_id for team in teams if team.division_id}
    subleague_ids = {team.subleague_id for team in teams if team.subleague_id}
    divisions = (
        db.scalars(select(LeagueDivision).where(LeagueDivision.id.in_(division_ids))).all() if division_ids else []
    )
    for division in divisions:
        if division.subleague_id:
            subleague_ids.add(division.subleague_id)
    subleagues = (
        db.scalars(select(LeagueSubLeague).where(LeagueSubLeague.id.in_(subleague_ids))).all()
        if subleague_ids
        else []
    )
    return {division.id: division for division in divisions}, {subleague.id: subleague for subleague in subleagues}


def _national_team_id_by_name(db: Session) -> dict[str, int]:
    """Map nation/country name → national Team.id for /nations/:teamId links.

    Keys are stored both as original ``Team.name`` and lowercased for tolerant
    lookups from club ``country`` / Nation.name fields.
    """
    mapping: dict[str, int] = {}
    for team in db.scalars(select(Team)).all():
        if not is_national_team(team):
            continue
        name = (team.name or "").strip()
        if not name:
            continue
        mapping[name] = team.id
        mapping[name.lower()] = team.id
        country = (team.country or "").strip()
        if country and country not in mapping:
            mapping[country] = team.id
            mapping[country.lower()] = team.id
    return mapping


def _lookup_national_team_id(national_team_ids: dict[str, int], name: str | None) -> int | None:
    """Resolve a national team id from a country/nation name (case-tolerant)."""
    if not name:
        return None
    key = name.strip()
    if not key:
        return None
    return national_team_ids.get(key) or national_team_ids.get(key.lower())


def _nation_citizenship_entry(nation: Nation, *, primary: bool, team_id: int | None = None) -> dict:
    """One citizenship entry for player API payloads (with optional nation logos)."""
    from backend.logo_utils import resolve_logo_variants

    variants = resolve_logo_variants("nations", nation.name, nation.abbreviation)
    return {
        "nation_id": nation.id,
        "team_id": team_id,
        "name": nation.name,
        "abbreviation": nation.abbreviation,
        "primary": primary,
        "logo_path": variants.get("main"),
        "logo_paths": variants,
        "logo_missing": not variants,
    }


def _eligible_nt_rows(
    player: Player,
    nation: Nation | None,
    secondary_nation: Nation | None,
    *,
    season: int | None,
    lock_enabled: bool,
    mode: str | None = None,
    param: int | None = None,
    appearances: list[tuple] | None = None,
) -> list[dict]:
    """Birth nation always; second nation when the heritage flag is set."""
    from backend.roster_utils import player_eligible_for_nation

    rows: list[dict] = []
    seen: set[int] = set()
    pairs: list[tuple[Nation | None, str]] = [(nation, "birth"), (secondary_nation, "heritage")]
    for entry_nation, role in pairs:
        if entry_nation is None or entry_nation.id in seen:
            continue
        if role == "heritage" and getattr(player, "secondary_nation_id", None) != entry_nation.id:
            continue
        seen.add(entry_nation.id)
        rows.append(
            {
                "nation_id": entry_nation.id,
                "name": entry_nation.name,
                "abbreviation": entry_nation.abbreviation,
                "role": role,
                "available": player_eligible_for_nation(
                    player,
                    entry_nation.id,
                    season=season,
                    lock_enabled=lock_enabled,
                    mode=mode,
                    param=param,
                    appearances=appearances,
                ),
            }
        )
    return rows


def _player_fa_preferences(player: Player) -> dict | None:
    raw = getattr(player, "fa_preferences", None) or None
    if not raw:
        return None
    from backend.sim.free_agent_preferences import map_legacy_fa_preferences

    mapped = map_legacy_fa_preferences(raw)
    return mapped if isinstance(mapped, dict) else None


def player_payload(
    player: Player,
    team: Team | None = None,
    nation: Nation | None = None,
    secondary_nation: Nation | None = None,
    *,
    national_team_ids: dict[str, int] | None = None,
    season: int | None = None,
    lock_enabled: bool = True,
    nt_mode: str | None = None,
    nt_param: int | None = None,
    nt_appearances: list[tuple] | None = None,
) -> dict:
    """Serialize one player with team, birthplace, and national-team eligibility."""
    from backend.birthplaces import format_birthplace
    from backend.nt_switch import describe_nt_lock, param_for_mode
    team_ids = national_team_ids or {}
    nationalities: list[dict] = []
    if nation is not None:
        nationalities.append(
            _nation_citizenship_entry(
                nation,
                primary=True,
                team_id=_lookup_national_team_id(team_ids, nation.name),
            )
        )
    if secondary_nation is not None and (
        nation is None or secondary_nation.id != nation.id
    ):
        nationalities.append(
            _nation_citizenship_entry(
                secondary_nation,
                primary=False,
                team_id=_lookup_national_team_id(team_ids, secondary_nation.name),
            )
        )

    nationality_label = None
    if nationalities:
        nationality_label = " / ".join(entry["name"] for entry in nationalities)
    effective_mode = nt_mode if nt_mode is not None else ("season" if lock_enabled else "off")
    effective_param = param_for_mode(effective_mode, nt_param)
    nation_labels: dict[int, str] = {}
    if nation is not None:
        nation_labels[nation.id] = nation.abbreviation or nation.name
    if secondary_nation is not None:
        nation_labels[secondary_nation.id] = secondary_nation.abbreviation or secondary_nation.name
    eligible_nts = _eligible_nt_rows(
        player,
        nation,
        secondary_nation,
        season=season,
        lock_enabled=lock_enabled,
        mode=effective_mode,
        param=effective_param,
        appearances=nt_appearances,
    )
    year_locked = any(not row["available"] for row in eligible_nts) and any(
        row["available"] for row in eligible_nts
    )
    lock_label = describe_nt_lock(
        player,
        mode=effective_mode,
        param=effective_param,
        season=season,
        appearances=nt_appearances,
        nation_labels=nation_labels,
    )

    return {
        "id": player.id,
        "name": player.name,
        "team_id": player.team_id,
        "team_name": f"{team.name} {team.nick_name}" if team else None,
        "nation_id": player.nation_id,
        "secondary_nation_id": getattr(player, "secondary_nation_id", None),
        "birth_city": getattr(player, "birth_city", None),
        "birth_state": getattr(player, "birth_state", None),
        "birthplace": format_birthplace(
            getattr(player, "birth_city", None),
            getattr(player, "birth_state", None),
        ),
        "birth_nation": nation.name if nation else None,
        "nt_locked_nation_id": getattr(player, "nt_locked_nation_id", None),
        "nt_lock_season": getattr(player, "nt_lock_season", None),
        "national_team_locked": year_locked,
        "one_nt_per_year": effective_mode == "season",
        "nt_switch_mode": effective_mode,
        "nt_switch_param": effective_param,
        "nt_lock_label": lock_label,
        "eligible_nts": eligible_nts,
        "nationality": nationality_label or (nation.name if nation else None),
        "nationality_abbreviation": nation.abbreviation if nation else None,
        "secondary_nationality": secondary_nation.name if secondary_nation else None,
        "secondary_nationality_abbreviation": (
            secondary_nation.abbreviation if secondary_nation else None
        ),
        "nationalities": nationalities,
        "position": player.position,
        "age": player.age,
        "birth_date": player.birth_date.isoformat() if getattr(player, "birth_date", None) else None,
        "draft_stock_modifier": float(getattr(player, "draft_stock_modifier", 0.0) or 0.0),
        "bats": player.bats,
        "throws": player.throws,
        "is_active": player.is_active,
        "retired_season": player.retired_season,
        "retirement_postponed_until_season": getattr(
            player, "retirement_postponed_until_season", None
        ),
        "is_two_way": bool(getattr(player, "is_two_way", False)),
        "player_status": getattr(player, "player_status", None) or "pro",
        "peak_age": player.peak_age,
        "max_pot": getattr(player, "max_pot", None) or 80,
        # SIM-230: commissioner-facing label for max_pot (current vs potential UI).
        "potential": getattr(player, "max_pot", None) or 80,
        # SIM-291: per-tool ceilings and career-curve shapes. Null until rolled.
        "skill_pot": getattr(player, "skill_pot", None) or None,
        "growth_shape": getattr(player, "growth_shape", None),
        "decline_shape": getattr(player, "decline_shape", None),
        # SIM-514: preference weights and separate hard/soft nos.
        "fa_preferences": _player_fa_preferences(player),
        # SIM-40: optional IL (meaningful when world injuries_enabled is on).
        "injury_days_remaining": int(getattr(player, "injury_days_remaining", 0) or 0),
        "injury_status": getattr(player, "injury_status", None),
        "is_injured": int(getattr(player, "injury_days_remaining", 0) or 0) > 0,
        # SIM-310: "with [Nation]" while a national tournament roster has this club player.
        "nt_duty_nation_id": getattr(player, "nt_duty_nation_id", None),
        "nt_duty_status": getattr(player, "nt_duty_status", None),
        "is_on_nt_duty": getattr(player, "nt_duty_nation_id", None) is not None,
    }


def skills_payload(skills: PlayerSkills) -> dict:
    """Serialize player skill ratings for one season."""
    defense = int(skills.defense or 40)

    def _subskill(name: str) -> int:
        value = getattr(skills, name, None)
        return int(value) if value is not None else defense

    return {
        "season": skills.season,
        "contact": skills.contact,
        "power": skills.power,
        "eye": skills.eye,
        "speed": skills.speed,
        "velocity": skills.velocity,
        "control": skills.control,
        "stuff": skills.stuff,
        "stamina": skills.stamina,
        "defense": skills.defense,
        "field_range": _subskill("field_range"),
        "arm": _subskill("arm"),
        "glove": _subskill("glove"),
        "overall": skills.overall,
    }


def season_stats_payload(stats: PlayerSeasonStats) -> dict:
    """Serialize batting and pitching counting stats for one season."""
    return {
        "season": stats.season,
        "team_id": stats.team_id,
        "uniform_number": None if getattr(stats, "uniform_number", None) is None else int(stats.uniform_number),
        "games": stats.games,
        "pa": stats.pa,
        "ab": stats.ab,
        "hits": stats.hits,
        "doubles": stats.doubles,
        "triples": stats.triples,
        "hr": stats.hr,
        "runs": stats.runs,
        "rbi": stats.rbi,
        "bb": stats.bb,
        "so": stats.so,
        "bb_allowed": int(getattr(stats, "bb_allowed", 0) or 0),
        "so_pitched": int(getattr(stats, "so_pitched", 0) or 0),
        "sb": stats.sb,
        "cs": stats.cs,
        "hbp": getattr(stats, "hbp", 0) or 0,
        "sf": getattr(stats, "sf", 0) or 0,
        "gdp": getattr(stats, "gdp", 0) or 0,
        "errors": getattr(stats, "errors", 0) or 0,
        "putouts": None if getattr(stats, "putouts", None) is None else int(stats.putouts),
        "assists": None if getattr(stats, "assists", None) is None else int(stats.assists),
        "double_plays": None if getattr(stats, "double_plays", None) is None else int(stats.double_plays),
        "avg": stats.avg,
        "obp": stats.obp,
        "slg": stats.slg,
        "ops": stats.ops,
        "ops_plus": stats.ops_plus,
        "gs": stats.gs,
        "ip": stats.ip,
        "w": stats.w,
        "l": stats.l,
        "sv": stats.sv,
        "hld": getattr(stats, "hld", 0) or 0,
        "bs": getattr(stats, "bs", 0) or 0,
        "cg": getattr(stats, "cg", 0) or 0,
        "sho": getattr(stats, "sho", 0) or 0,
        "qs": getattr(stats, "qs", 0) or 0,
        "gf": getattr(stats, "gf", 0) or 0,
        "irs": getattr(stats, "irs", 0) or 0,
        "ph": getattr(stats, "ph", 0) or 0,
        "pr": getattr(stats, "pr", 0) or 0,
        "era": stats.era,
        "whip": stats.whip,
        "h": stats.h,
        "er": stats.er,
        "runs_allowed": stats.runs_allowed,
        "hr_allowed": stats.hr_allowed,
        "era_plus": stats.era_plus,
    }


def game_payload(db: Session, game: Game, *, include_park_details: bool = True) -> dict:
    """Serialize one game with teams, venue, and ballpark info."""
    payloads = game_payloads(db, [game], include_park_details=include_park_details)
    return payloads[0] if payloads else {}


def game_payloads(
    db: Session,
    games: list[Game],
    *,
    include_park_details: bool = True,
    include_inning_scores: bool = True,
) -> list[dict]:
    """Serialize multiple games (batch version of game_payload)."""
    if not games:
        return []

    current_state = db.get(CurrentSeasonState, 1)
    phase_label = current_state.current_phase if current_state else None

    team_ids: set[int] = set()
    for game in games:
        if game.home_team_id is not None:
            team_ids.add(game.home_team_id)
        if game.away_team_id is not None:
            team_ids.add(game.away_team_id)

    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    league_ids = {team.league_id for team in teams.values() if team.league_id is not None}
    leagues = {
        league.id: league
        for league in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    } if league_ids else {}
    team_cards = {
        team_id: team_card_payload(team, leagues.get(team.league_id))
        for team_id, team in teams.items()
    }

    # Plain: many games share a venue — look each ballpark up once per batch.
    ballpark_cache: dict[tuple[str | None, str | None], object] = {}

    def _cached_ballpark(city: str | None, country: str | None):
        key = (city, country)
        if key not in ballpark_cache:
            ballpark_cache[key] = get_ballpark(db, city, country)
        return ballpark_cache[key]

    payloads: list[dict] = []
    for game in games:
        clock = clock_fields(game.date, game.season)
        home_team = teams.get(game.home_team_id)
        away_team = teams.get(game.away_team_id)
        venue_city, venue_country = resolve_game_venue(db, game, home_team)
        row = {
            "id": game.id,
            "league_id": game.league_id,
            "tournament_id": game.tournament_id,
            "season": game.season,
            "date": game.date.isoformat() if game.date else None,
            "display_day": clock["display_day"],
            "day": clock["day"],
            "year": clock["year"],
            "phase": phase_label,
            "phase_day": clock["day"],
            "status": game.status,
            "game_type": game.game_type,
            "game_type_label": game.game_type,
            "home_team": team_cards.get(game.home_team_id),
            "away_team": team_cards.get(game.away_team_id),
            "home_venue_city": venue_city,
            "venue_country": venue_country,
            "venue_label": venue_label(venue_city, venue_country),
            "home_score": game.home_score,
            "away_score": game.away_score,
        }
        if include_inning_scores:
            row["inning_scores"] = game.inning_scores or {"home": [], "away": []}
            row["result_note"] = (
                (game.inning_scores or {}).get("result_note") if isinstance(game.inning_scores, dict) else None
            )
            row["availability_notes"] = (
                list((game.inning_scores or {}).get("availability_notes") or [])
                if isinstance(game.inning_scores, dict)
                else []
            )
        if include_park_details:
            ballpark = _cached_ballpark(venue_city, venue_country)
            row["ballpark_id"] = ballpark.id if ballpark else None
            row["ballpark_name"] = ballpark.name if ballpark else None
            row["park_factors"] = {
                "hr": ballpark.hr_factor if ballpark else 100,
                "double": ballpark.double_factor if ballpark else 100,
                "triple": ballpark.triple_factor if ballpark else 100,
                "single": ballpark.single_factor if ballpark else 100,
                "contact": ballpark.contact_factor if ballpark else 100,
                "hr_lhb": ballpark.hr_factor_lhb if ballpark else 100,
                "hr_rhb": ballpark.hr_factor_rhb if ballpark else 100,
                "altitude": altitude_index(ballpark.altitude_ft) if ballpark else 100,
            }
            row["altitude_ft"] = ballpark.altitude_ft if ballpark else 0
            row["capacity"] = ballpark.capacity if ballpark else None
            row["fence_distances_ft"] = {
                "lf_pole": ballpark.lf_pole_ft if ballpark else 330,
                "lf": ballpark.lf_ft if ballpark else 330,
                "lcf_gap": ballpark.lcf_gap_ft if ballpark else 375,
                "cf": ballpark.cf_ft if ballpark else 400,
                "rcf_gap": ballpark.rcf_gap_ft if ballpark else 375,
                "rf": ballpark.rf_ft if ballpark else 330,
                "rf_pole": ballpark.rf_pole_ft if ballpark else 330,
            } if ballpark else None
        payloads.append(row)
    return payloads


def box_score_payload(lines: list[BoxScoreLinePlayer], db: Session) -> dict:
    """Serialize batting and pitching lines for one game's box score."""
    player_ids = {line.player_id for line in lines if line.player_id is not None}
    players = {
        player.id: player
        for player in db.scalars(select(Player).where(Player.id.in_(player_ids))).all()
    } if player_ids else {}
    grouped = defaultdict(lambda: {"batters": [], "pitchers": []})
    for line in lines:
        player = players.get(line.player_id)
        grouped[line.team_id]["pitchers" if line.is_pitcher else "batters"].append(
            {
                "player_id": line.player_id,
                "player_name": player.name if player else None,
                "batting_order": getattr(line, "batting_order", 0) or 0,
                "defensive_position": getattr(line, "defensive_position", "") or "",
                "entered_inning": getattr(line, "entered_inning", 0) or 0,
                "ab": line.ab,
                "r": line.r,
                "h": line.h,
                "doubles": getattr(line, "doubles", 0) or 0,
                "triples": getattr(line, "triples", 0) or 0,
                "hr": getattr(line, "hr", 0) or 0,
                "rbi": line.rbi,
                "bb": line.bb,
                "so": line.so,
                "sb": line.sb,
                "cs": getattr(line, "cs", 0) or 0,
                "hbp": getattr(line, "hbp", 0) or 0,
                "sf": getattr(line, "sf", 0) or 0,
                "gdp": getattr(line, "gdp", 0) or 0,
                "errors": getattr(line, "errors", 0) or 0,
                "avg": line.avg,
                "ip": line.ip,
                "h_allowed": line.h if line.is_pitcher else 0,
                "er": line.er,
                "hr_allowed": getattr(line, "hr_allowed", 0) or 0,
                "w": getattr(line, "w", 0) or 0,
                "l": getattr(line, "l", 0) or 0,
                "sv": getattr(line, "sv", 0) or 0,
                "hld": getattr(line, "hld", 0) or 0,
                "bs": getattr(line, "bs", 0) or 0,
                "cg": getattr(line, "cg", 0) or 0,
                "sho": getattr(line, "sho", 0) or 0,
                "qs": getattr(line, "qs", 0) or 0,
                "gf": getattr(line, "gf", 0) or 0,
                "irs": getattr(line, "irs", 0) or 0,
                "ph": getattr(line, "ph", 0) or 0,
                "pr": getattr(line, "pr", 0) or 0,
                "era": line.era,
            }
        )
    for team_bucket in grouped.values():
        team_bucket["batters"].sort(key=lambda row: (row.get("batting_order") or 99, row.get("player_name") or ""))
        team_bucket["pitchers"].sort(key=lambda row: (row.get("entered_inning") or 99, row.get("player_name") or ""))
    return grouped


def game_log_payload(logs: list[GameLog], db: Session) -> list[dict]:
    """Serialize play-by-play log entries for one game."""
    from backend.sim.play_archive import _with_state_fields

    player_ids = {log.batter_id for log in logs if log.batter_id} | {log.pitcher_id for log in logs if log.pitcher_id}
    players = {
        player.id: player
        for player in db.scalars(select(Player).where(Player.id.in_(player_ids))).all()
    } if player_ids else {}
    rows = []
    for log in logs:
        row = {
            "id": log.id,
            "inning": log.inning,
            "half": log.half,
            "event_text": log.event_text,
            "batter_id": log.batter_id,
            "batter_name": players[log.batter_id].name if log.batter_id and log.batter_id in players else None,
            "pitcher_id": log.pitcher_id,
            "pitcher_name": players[log.pitcher_id].name if log.pitcher_id and log.pitcher_id in players else None,
        }
        rows.append(_with_state_fields(row, getattr(log, "state", None)))
    return rows


def division_payload(division: LeagueDivision, subleague: LeagueSubLeague | None = None) -> dict:
    """Serialize one league division."""
    return {
        "id": division.id,
        "league_id": division.league_id,
        "subleague_id": division.subleague_id,
        "subleague_name": subleague.name if subleague else None,
        "name": division.name,
    }


def _host_league_for_tournament(tournament: Tournament, db: Session | None) -> League | None:
    if tournament.league_id is not None:
        if tournament.league is not None:
            return tournament.league
        if db is not None:
            return db.get(League, tournament.league_id)

    if db is None:
        return None

    league_ids = (tournament.entry_config or {}).get("league_ids") or []
    unique_ids = [league_id for league_id in league_ids if league_id is not None]
    if len(unique_ids) == 1:
        return db.get(League, unique_ids[0])
    return None


def _tournament_entry_summary(tournament: Tournament) -> str | None:
    if tournament.name == "World Baseball Classic":
        return (
            "Top 8 nations by baseball quality (ties broken alphabetically), split into two pools of four. "
            "National teams appear only in this international tournament — not in club standings."
        )
    if tournament.type == "gac":
        return "Club teams qualify via league results and downstream berths from prior tournaments."
    if tournament.team_source == "national" and tournament.age_band:
        label = str(tournament.age_band).upper()
        return (
            f"{label} national teams. Amateurs only, age 15 through {tournament.age_year} "
            "on 31 December of this season (birth date). Rosters auto-pick the top players "
            "per nation; the commissioner can edit them before sim. There is no U15."
        )
    if tournament.team_source == "national":
        return "National teams assemble from entry_config when the calendar reaches this phase."
    if tournament.team_source == "club" and tournament.entry_config:
        return "Club entrants resolve from league standings and entry_config when the phase begins."
    return None


def _champion_team_dict(team: Team, *, season: int) -> dict:
    """Branded champion payload for one tournament edition."""
    branding = team_payload(team, None)
    return {
        "season": season,
        "team_id": team.id,
        "team_name": team_name(team),
        "abbreviation": team.abbreviation,
        "is_national": branding["is_national"],
        "logo_path": branding["logo_path"],
        "logo_paths": branding["logo_paths"],
        "logo_missing": branding["logo_missing"],
        "color_primary": branding["color_primary"],
        "color_secondary": branding["color_secondary"],
    }


def _edition_champion_from_maps(
    tournament: Tournament,
    *,
    champions_by_tournament: dict[int, TournamentEntry],
    teams: dict[int, Team],
) -> dict | None:
    """Final-stage champion for this tournament row, if crowned."""
    champion_entry = champions_by_tournament.get(tournament.id)
    if champion_entry is None:
        return None
    team = teams.get(champion_entry.team_id)
    if team is None:
        return None
    return _champion_team_dict(team, season=tournament.season)


def _tournament_edition_champion(db: Session, tournament: Tournament) -> dict | None:
    champions_by_tournament = tournament_champion_entries_by_id(db, [tournament.id])
    champion_entry = champions_by_tournament.get(tournament.id)
    if champion_entry is None or champion_entry.team_id is None:
        return None
    team = db.get(Team, champion_entry.team_id)
    if team is None:
        return None
    return _champion_team_dict(team, season=tournament.season)


def _winner_summary_from_editions(
    editions: list[Tournament],
    *,
    champions_by_tournament: dict[int, TournamentEntry],
    teams: dict[int, Team],
) -> dict | None:
    champions: list[dict] = []
    for edition in editions:
        champion = _edition_champion_from_maps(
            edition,
            champions_by_tournament=champions_by_tournament,
            teams=teams,
        )
        if champion is not None:
            champions.append(champion)
    if not champions:
        return None
    counts = Counter(champion["team_name"] for champion in champions)
    most_common_name, most_common_count = counts.most_common(1)[0]
    recent = champions[0]
    most_common = next(champion for champion in champions if champion["team_name"] == most_common_name)
    return {
        "recent_winner": recent,
        "most_common_winner": {
            **most_common,
            "count": most_common_count,
        },
    }


def _tournament_winner_summary(db: Session, tournament: Tournament) -> dict | None:
    editions = list(
        db.scalars(
            select(Tournament)
            .where(Tournament.name == tournament.name)
            .order_by(Tournament.season.desc(), Tournament.id.desc())
        ).all()
    )
    if not editions:
        return None
    edition_ids = [edition.id for edition in editions]
    champions_by_tournament = tournament_champion_entries_by_id(db, edition_ids)
    team_ids = {
        entry.team_id for entry in champions_by_tournament.values() if entry.team_id is not None
    }
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    return _winner_summary_from_editions(
        editions,
        champions_by_tournament=champions_by_tournament,
        teams=teams,
    )


def _batch_winner_summaries_by_name(db: Session, tournament_names: set[str]) -> dict[str, dict | None]:
    """Compute winner summaries once per tournament name for list endpoints."""
    if not tournament_names:
        return {}
    editions = list(
        db.scalars(
            select(Tournament)
            .where(Tournament.name.in_(tournament_names))
            .order_by(Tournament.name, Tournament.season.desc(), Tournament.id.desc())
        ).all()
    )
    editions_by_name: dict[str, list[Tournament]] = defaultdict(list)
    for edition in editions:
        editions_by_name[edition.name].append(edition)
    edition_ids = [edition.id for edition in editions]
    champions_by_tournament = (
        tournament_champion_entries_by_id(db, edition_ids) if edition_ids else {}
    )
    team_ids = {
        entry.team_id for entry in champions_by_tournament.values() if entry.team_id is not None
    }
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    } if team_ids else {}
    return {
        name: _winner_summary_from_editions(
            editions_by_name.get(name, []),
            champions_by_tournament=champions_by_tournament,
            teams=teams,
        )
        for name in tournament_names
    }


def team_name(team: Team | None) -> str:
    """Format a display name from team city/name and nickname."""
    if team is None:
        return "Unknown"
    return (f"{team.name} {team.nick_name or ''}").strip() or team.abbreviation or team.name


_WINNER_SUMMARY_UNSET = object()
_CHAMPION_UNSET = object()


def tournament_payload(
    tournament: Tournament,
    db: Session | None = None,
    *,
    league_lookup: dict[int, League] | None = None,
    stages: list[TournamentStage] | None = None,
    winner_summary=_WINNER_SUMMARY_UNSET,
    champion=_CHAMPION_UNSET,
) -> dict:
    """Serialize tournament overview including entrant counts and winner summary."""
    host_league = None
    if league_lookup is not None:
        if tournament.league_id is not None:
            host_league = league_lookup.get(tournament.league_id)
        if host_league is None:
            league_ids = (tournament.entry_config or {}).get("league_ids") or []
            unique_ids = [league_id for league_id in league_ids if league_id is not None]
            if len(unique_ids) == 1:
                host_league = league_lookup.get(unique_ids[0])
    else:
        host_league = _host_league_for_tournament(tournament, db)
    abbreviation = tournament.abbreviation or ("WBC" if tournament.name == "World Baseball Classic" else None)

    if tournament.logo_path:
        logos = _logo_fields("tournaments", tournament.name, abbreviation, tournament.logo_path)
        _, color_primary, color_secondary = resolve_logo_path("tournaments", tournament.name, abbreviation)
    elif host_league is not None:
        logos = _logo_fields("leagues", host_league.name, host_league.abbreviation, host_league.logo_path)
        _heal_empty_logo_path(host_league, logos["logo_path"] if logos["logo_paths"] else None)
        if host_league.color_primary and host_league.color_secondary:
            color_primary = host_league.color_primary
            color_secondary = host_league.color_secondary
        else:
            _, color_primary, color_secondary = resolve_logo_path("leagues", host_league.name, host_league.abbreviation)
    else:
        logos = _logo_fields("tournaments", tournament.name, abbreviation, tournament.logo_path)
        _heal_empty_logo_path(tournament, logos["logo_path"] if logos["logo_paths"] else None)
        _, color_primary, color_secondary = resolve_logo_path("tournaments", tournament.name, abbreviation)

    if logos["logo_missing"]:
        from backend.wbl import FAMILY_LOGO_ABBR, FAMILY_LOGO_NAME, uses_family_logo

        if uses_family_logo(tournament):
            family_logos = _logo_fields("tournaments", FAMILY_LOGO_NAME, FAMILY_LOGO_ABBR, None)
            if not family_logos["logo_missing"]:
                logos = family_logos
                _, color_primary, color_secondary = resolve_logo_path(
                    "tournaments", FAMILY_LOGO_NAME, FAMILY_LOGO_ABBR
                )

    league = host_league if host_league is not None else tournament.league
    entry_config = tournament.entry_config or {}
    configured_league_ids = entry_config.get("league_ids") or []
    if not configured_league_ids and tournament.league_id is not None:
        configured_league_ids = [tournament.league_id]
    league_names: list[str] = []
    if configured_league_ids:
        if league_lookup is not None:
            league_names = [
                league_lookup[league_id].name
                for league_id in configured_league_ids
                if league_id in league_lookup
            ]
        elif db is not None:
            leagues = db.scalars(select(League).where(League.id.in_(configured_league_ids))).all()
            name_by_id = {league_row.id: league_row.name for league_row in leagues}
            league_names = [name_by_id[league_id] for league_id in configured_league_ids if league_id in name_by_id]
    total_entrants = None
    entrant_count_source = "unknown"
    if db is not None:
        total_entrants, entrant_count_source = tournament_total_entrants(db, tournament, stages=stages)

    if winner_summary is _WINNER_SUMMARY_UNSET:
        resolved_winner_summary = _tournament_winner_summary(db, tournament) if db is not None else None
    else:
        resolved_winner_summary = winner_summary

    if champion is _CHAMPION_UNSET:
        resolved_champion = _tournament_edition_champion(db, tournament) if db is not None else None
    else:
        resolved_champion = champion

    from backend.wbl import tournament_display_name

    display_name = tournament_display_name(tournament)

    return {
        "id": tournament.id,
        "name": display_name,
        "abbreviation": tournament.abbreviation,
        "type": tournament.type,
        "team_source": tournament.team_source,
        "age_band": getattr(tournament, "age_band", None),
        "age_year": getattr(tournament, "age_year", None),
        "season": tournament.season,
        "phase": tournament.phase,
        "league_id": tournament.league_id or (league.id if league else None),
        "league_name": league.name if league else None,
        "league_ids": configured_league_ids,
        "league_names": league_names,
        "entry_config": tournament.entry_config,
        "logo_path": logos["logo_path"],
        "stored_logo_path": tournament.logo_path,
        "logo_paths": logos["logo_paths"],
        "logo_missing": logos["logo_missing"],
        "color_primary": color_primary,
        "color_secondary": color_secondary,
        "status": tournament.status,
        "stage_count": tournament.stage_count,
        "is_recurring": tournament.is_recurring,
        "recurrence_years": tournament.recurrence_years,
        "prestige": getattr(tournament, "prestige", 5) or 5,
        "rule_pack": getattr(tournament, "rule_pack", None) or None,
        "family_key": getattr(tournament, "family_key", None),
        "family_tier": getattr(tournament, "family_tier", None),
        "entry_summary": _tournament_entry_summary(tournament),
        "total_entrants": total_entrants,
        "entrant_count_source": entrant_count_source,
        "champion": resolved_champion,
        "winner_summary": resolved_winner_summary,
        **host_payload_fields(db, tournament),
        "runtime_order": _schedule_sort_tuple(db, tournament),
    }


def tournament_payloads(db: Session, tournaments: list[Tournament]) -> list[dict]:
    """Batch-serialize tournaments for list endpoints (shared league/stage/winner lookups)."""
    if not tournaments:
        return []

    league_ids: set[int] = set()
    for tournament in tournaments:
        if tournament.league_id is not None:
            league_ids.add(tournament.league_id)
        for league_id in (tournament.entry_config or {}).get("league_ids") or []:
            if league_id is not None:
                league_ids.add(int(league_id))
    league_lookup = {
        league.id: league
        for league in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    } if league_ids else {}

    tournament_ids = [tournament.id for tournament in tournaments]
    stages_by_tournament: dict[int, list[TournamentStage]] = defaultdict(list)
    for stage in db.scalars(
        select(TournamentStage)
        .where(TournamentStage.tournament_id.in_(tournament_ids))
        .order_by(TournamentStage.tournament_id, TournamentStage.stage_number)
    ).all():
        stages_by_tournament[stage.tournament_id].append(stage)

    winner_by_name = _batch_winner_summaries_by_name(db, {tournament.name for tournament in tournaments})
    champions_by_tournament = tournament_champion_entries_by_id(db, tournament_ids)
    champion_team_ids = {
        entry.team_id for entry in champions_by_tournament.values() if entry.team_id is not None
    }
    champion_teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(champion_team_ids))).all()
    } if champion_team_ids else {}
    return [
        tournament_payload(
            tournament,
            db,
            league_lookup=league_lookup,
            stages=stages_by_tournament.get(tournament.id),
            winner_summary=winner_by_name.get(tournament.name),
            champion=_edition_champion_from_maps(
                tournament,
                champions_by_tournament=champions_by_tournament,
                teams=champion_teams,
            ),
        )
        for tournament in tournaments
    ]


def _is_tiebreaker_game(db: Session, game_id: int) -> bool:
    game = db.get(Game, game_id)
    return game is not None and game.game_type == "tiebreaker"


_BRACKET_FORMATS = frozenset({"single_elim", "double_elim", "triple_elim"})
_BRACKET_INDEPENDENT_PREFIX = re.compile(r"^B\d+-", re.IGNORECASE)
_BRACKET_SLOT_ROUND = re.compile(r"^(?:B\d+-)?([WL]\d?|GF)-R(\d+)-M\d+$", re.IGNORECASE)


def _strip_independent_bracket_prefix(slot_key: str) -> str:
    """Remove B{n}- prefix used by independent multi-bracket stages."""
    return _BRACKET_INDEPENDENT_PREFIX.sub("", slot_key or "", count=1)


def _bracket_round_from_slot(slot_key: str, fallback: int = 1) -> int:
    body = _strip_independent_bracket_prefix(slot_key)
    gf = re.match(r"^GF-M(\d+)$", body, re.IGNORECASE)
    if gf:
        return int(gf.group(1))
    match = _BRACKET_SLOT_ROUND.match(slot_key or "")
    if match:
        return int(match.group(2))
    legacy = re.match(r"^R(\d+)-M\d+$", body, re.IGNORECASE)
    if legacy:
        return int(legacy.group(1))
    return fallback


def _bracket_tree_from_slot(slot_key: str, fallback: str = "W") -> str:
    body = _strip_independent_bracket_prefix(slot_key)
    if re.match(r"^GF-M\d+$", body, re.IGNORECASE):
        return "GF"
    match = re.match(r"^([WL]\d?)-R\d+-M\d+$", body, re.IGNORECASE)
    if match:
        return match.group(1).upper()
    if re.match(r"^R\d+-M\d+$", body, re.IGNORECASE):
        return "W"
    return fallback


def _configured_series_games(value: object, fallback: int = 1) -> int:
    """Normalize a configured best-of value from scalar or object form."""
    if isinstance(value, dict):
        value = value.get("games", value.get("best_of", fallback))
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return max(1, fallback)


def _bracket_best_of(
    config: dict | None,
    *,
    slot_key: str,
    round_number: int,
    bracket_tree: str | None,
) -> int:
    """Resolve the configured series length for one bracket slot."""
    config = config or {}
    by_slot = config.get("series_games_by_slot") or {}
    if slot_key in by_slot:
        return _configured_series_games(by_slot[slot_key])
    if bracket_tree == "GF" or slot_key.upper().startswith("GF-"):
        return _configured_series_games(
            config.get("grand_final_games", config.get("default_games", 1))
        )
    for spec in config.get("rounds", []):
        if str(spec.get("round")) == str(round_number):
            return _configured_series_games(spec)
    for key in ("round_games", "matchups_by_round"):
        by_round = config.get(key) or {}
        if round_number in by_round:
            return _configured_series_games(by_round[round_number])
        if str(round_number) in by_round:
            return _configured_series_games(by_round[str(round_number)])
    return _configured_series_games(config.get("default_games", 1))


def _series_handicap_payload(config: dict | None, slot_key: str) -> dict | None:
    """Head-start series wins for the higher seed in this slot, when configured."""
    config = config or {}
    try:
        wins = max(0, int(config.get("higher_seed_series_handicap") or 0))
    except (TypeError, ValueError):
        wins = 0
    if not wins:
        return None
    meta = (config.get("slot_meta") or {}).get(slot_key) or {}
    team_id = meta.get("higher_seed_id")
    if team_id is None:
        return None
    return {"team_id": team_id, "wins": wins}


def _bracket_label_round(row: dict) -> int:
    """Round used for display labels. Zero is the losers play-in, not a missing round."""
    for key in ("bracket_round", "round_number"):
        value = row.get(key)
        if value is None or value == "":
            continue
        return int(value)
    return 1


def _add_bracket_best_of(
    config: dict | None,
    rows: list[dict],
    *,
    max_round_by_tree: dict[str, int] | None = None,
    winners_finals_label: str = "Winner Finals",
) -> list[dict]:
    """Attach series length, handicap, and display round labels to bracket rows.

    When ``max_round_by_tree`` locks a tree (classic SE from live entrant count),
    do not let stale higher-R preview/ghost rows inflate QF/SF/Finals naming.
    Classic single-elim passes ``winners_finals_label=\"Finals\"`` (no losers tree).
    """
    from backend.sim.multi_elim_bracket import bracket_round_label

    locked_max = dict(max_round_by_tree or {})
    max_by_tree: dict[str, int] = dict(locked_max)
    for row in rows:
        tree = row.get("bracket_tree") or _bracket_tree_from_slot(row.get("bracket_slot") or "")
        round_number = _bracket_label_round(row)
        if tree in locked_max:
            continue
        max_by_tree[tree] = max(max_by_tree.get(tree, 1), round_number)

    for row in rows:
        slot_key = row.get("bracket_slot") or ""
        tree = row.get("bracket_tree") or _bracket_tree_from_slot(slot_key)
        round_number = _bracket_label_round(row)
        if row.get("bracket_tree") is None and tree:
            row["bracket_tree"] = tree
        row["best_of"] = _bracket_best_of(
            config,
            slot_key=slot_key,
            round_number=round_number,
            bracket_tree=tree,
        )
        row["round_label"] = bracket_round_label(
            tree,
            round_number,
            max_by_tree.get(tree),
            winners_finals_label=winners_finals_label,
        )
        from backend.sim.multi_elim_sim import full_split_round_label

        compact_label = full_split_round_label(tree, round_number, max_by_tree.get(tree), config)
        if compact_label:
            row["round_label"] = compact_label
        handicap = _series_handicap_payload(config, slot_key)
        if handicap is not None:
            row["series_handicap"] = handicap
    return rows


def _preview_matchup_payload(
    db: Session,
    *,
    slot_key: str,
    round_number: int,
    away_team_id: int | None,
    home_team_id: int | None,
    bracket_tree: str | None = None,
    bracket_round: int | None = None,
) -> dict:
    away_team = db.get(Team, away_team_id) if away_team_id is not None else None
    home_team = db.get(Team, home_team_id) if home_team_id is not None else None
    return {
        "id": None,
        "bracket_slot": slot_key,
        "bracket_tree": bracket_tree,
        "bracket_round": bracket_round if bracket_round is not None else _bracket_round_from_slot(slot_key),
        "round_number": round_number,
        "series_game_number": 1,
        "is_tiebreaker": False,
        "game": {
            "id": None,
            "status": "scheduled",
            "away_team": team_payload(away_team) if away_team is not None else None,
            "home_team": team_payload(home_team) if home_team is not None else None,
        },
    }


def _seed_slot_teams_from_entries(
    entries: list[TournamentEntry],
    blueprint,
    config: dict | None = None,
) -> dict[str, list[int | None]]:
    seed_to_team = {
        entry.seed or index + 1: entry.team_id
        for index, entry in enumerate(sorted(entries, key=lambda row: row.seed or 999))
    }
    config = config or {}
    winners_seeds = 0
    middle_seeds = 0
    if config.get("entry_by_finish"):
        winners_seeds = max(0, int(config.get("winners_seeds") or 0))
        middle_seeds = max(0, int(config.get("middle_seeds") or 0))

    slot_teams: dict[str, list[int | None]] = {}
    for slot in blueprint.slots.values():
        pair: list[int | None] = [None, None]
        if slot.source_a.kind == "seed" and slot.source_a.seed is not None:
            seed = slot.source_a.seed
            if not (winners_seeds and seed > winners_seeds):
                pair[0] = seed_to_team.get(seed)
        if slot.source_b.kind == "seed" and slot.source_b.seed is not None:
            seed = slot.source_b.seed
            if not (winners_seeds and seed > winners_seeds):
                pair[1] = seed_to_team.get(seed)
        if pair[0] is not None or pair[1] is not None:
            slot_teams[slot.key] = pair

    team_count = int(config.get("team_count") or 0)
    has_l1 = any(slot.tree == "L1" and int(slot.round) == 1 for slot in blueprint.slots.values())
    has_l2 = any(slot.tree == "L2" and int(slot.round) == 1 for slot in blueprint.slots.values())
    three_band = winners_seeds > 0 and middle_seeds > 0 and has_l1 and has_l2

    def _fill_tree_r1(tree: str, seeds: list[int]) -> None:
        if not seeds:
            return
        slots = sorted(
            (
                key
                for key, slot in blueprint.slots.items()
                if slot.tree == tree and int(slot.round) == 1
            ),
            key=lambda key: int(key.rsplit("-M", 1)[1]),
        )
        if not slots:
            return
        teams = [seed_to_team[seed] for seed in seeds]
        if len(teams) == len(slots) * 2:
            from backend.sim.playoff_bracket import ncaa_bracket_seed_order

            order = ncaa_bracket_seed_order(len(teams))
            ordered = [teams[seed - 1] for seed in order]
            for index, slot_key in enumerate(slots):
                pair_start = index * 2
                slot_teams[slot_key] = [ordered[pair_start], ordered[pair_start + 1]]
        elif 0 < len(teams) <= len(slots):
            for slot_key, team_id in zip(slots, teams):
                slot_teams[slot_key] = [team_id, None]

    # Full split-entry: non-winners open in losers trees (L / L1 / L2).
    # SIM-367: also seat asymmetric DE bands (winners_seeds < team_count < 2*winners_seeds).
    asymmetric_split = (
        winners_seeds > 0
        and team_count > winners_seeds
        and team_count < winners_seeds * 2
        and middle_seeds <= 0
        and any(
            str(value).strip().lower() == "losers"
            for value in (config.get("entry_by_finish") or {}).values()
        )
    )
    if winners_seeds > 0 and (
        three_band
        or team_count == winners_seeds * 2
        or (middle_seeds > 0 and team_count >= winners_seeds + middle_seeds)
        or asymmetric_split
    ):
        non_winners = sorted(seed for seed in seed_to_team if seed > winners_seeds)
        if three_band:
            middle = [seed for seed in non_winners if seed <= winners_seeds + middle_seeds]
            losers = [seed for seed in non_winners if seed > winners_seeds + middle_seeds]
            _fill_tree_r1("L1", middle)
            _fill_tree_r1("L2", losers)
        else:
            # Classic two-band (DE L-R1, or TE L1-R1 when no middle band).
            tree_names = []
            for slot in blueprint.slots.values():
                if slot.tree.startswith("L") and slot.tree not in tree_names:
                    tree_names.append(slot.tree)
            tree_names.sort(key=lambda name: (len(name), name))
            target_tree = tree_names[0] if tree_names else "L"
            _fill_tree_r1(target_tree, non_winners)
    return slot_teams


def _multi_elim_blueprint_for_stage(stage: TournamentStage, entries: list[TournamentEntry]):
    """Load or build the multi-elim blueprint, honoring independent-bracket config."""
    from backend.sim.multi_elim_bracket import blueprint_for_format, load_blueprint_from_config

    config = stage.config or {}
    if config.get("me_slots") and config.get("me_waves"):
        return load_blueprint_from_config(config)
    team_count = int(config.get("team_count") or len(entries))
    if team_count <= 0:
        return None
    independent_bracket_count = int(config.get("independent_bracket_count") or 0) or None
    teams_per_bracket = int(config.get("teams_per_bracket") or 0) or None
    opening_seed_allocation = config.get("opening_seed_allocation")
    return blueprint_for_format(
        stage.format,
        team_count,
        independent_bracket_count=independent_bracket_count,
        teams_per_bracket=teams_per_bracket,
        opening_seed_allocation=opening_seed_allocation,
        no_grand_finals=bool(config.get("no_grand_finals") or config.get("advance_wb_and_lb")),
    )


def _display_reseed_each_round(config: dict) -> bool:
    """Independent mini-brackets always use the fixed tree for display resolves."""
    if int(config.get("independent_bracket_count") or 0) > 1:
        return False
    from backend.sim.bracket_seeding import parse_bracket_seeding_config

    return parse_bracket_seeding_config(config).reseed_each_round


def _multi_elim_bracket_games_payload(
    db: Session,
    stage: TournamentStage,
    games: list[TournamentGame],
    entries: list[TournamentEntry],
) -> list[dict]:
    """Merge persisted bracket games with resolved slot matchups from me_state."""
    from backend.sim.multi_elim_sim import (
        _maybe_apply_losers_round_reseed,
        _maybe_apply_play_in_reseed,
        _maybe_apply_winners_round_reseed,
        _maybe_pair_full_split_winners_r2,
        _maybe_pair_full_split_continuation,
        _resolve_slot_participants,
        play_in_byes_count,
        _compact_full_split_unused_slot,
    )
    from backend.sim.playoff_bracket import bracket_slot_sort_key

    config = copy.deepcopy(stage.config or {})
    blueprint = _multi_elim_blueprint_for_stage(stage, entries)
    if blueprint is None:
        return []

    reseed_each_round = _display_reseed_each_round(config)
    # Avoid mutating display config with reseed helpers that miss B{n}- slots.
    if reseed_each_round:
        _maybe_apply_play_in_reseed(db, stage, blueprint, config)
        _maybe_apply_winners_round_reseed(db, stage, blueprint, config)
        _maybe_apply_losers_round_reseed(db, stage, blueprint, config)

    play_in_byes = play_in_byes_count(config)
    if blueprint is not None:
        _maybe_pair_full_split_winners_r2(db, stage, blueprint, config, persist=False)
        _maybe_pair_full_split_continuation(db, stage, blueprint, config, persist=False)
    me_state = config.get("me_state") or {}
    gf_pair_losses = me_state.get("gf_pair_losses") or {}
    payload: list[dict] = []
    slots_with_games: set[str] = set()
    me_state_for_unused = config.get("me_state") or {}
    for tournament_game in games:
        if tournament_game.group_id is not None or not tournament_game.bracket_slot:
            continue
        if _compact_full_split_unused_slot(me_state_for_unused, tournament_game.bracket_slot):
            continue
        slots_with_games.add(tournament_game.bracket_slot)
        slot = blueprint.slots.get(tournament_game.bracket_slot)
        row = {
            "id": tournament_game.id,
            "bracket_slot": tournament_game.bracket_slot,
            "bracket_tree": slot.tree if slot is not None else None,
            "bracket_round": slot.round if slot is not None else _bracket_round_from_slot(tournament_game.bracket_slot),
            "round_number": tournament_game.round_number,
            "series_game_number": tournament_game.series_game_number,
            "is_tiebreaker": _is_tiebreaker_game(db, tournament_game.game_id),
            "game": game_payload(db, db.get(Game, tournament_game.game_id)),
        }
        pair_losses = gf_pair_losses.get(tournament_game.bracket_slot)
        if pair_losses:
            row["pair_losses"] = {
                int(team_id): int(losses) for team_id, losses in pair_losses.items()
            }
        payload.append(row)
    slot_teams = _seed_slot_teams_from_entries(entries, blueprint, config)
    for slot_key, teams in (me_state.get("slot_teams") or {}).items():
        if teams and (teams[0] is not None or teams[1] is not None):
            slot_teams[slot_key] = [teams[0], teams[1]]
    slot_winners = dict(me_state.get("slot_winners") or {})
    display_state: dict = {
        "slot_teams": slot_teams,
        "slot_winners": slot_winners,
        "play_in_reseed_applied": me_state.get("play_in_reseed_applied"),
        "full_split_wr2_paired": me_state.get("full_split_wr2_paired"),
        "full_split_l1_r1_paired": me_state.get("full_split_l1_r1_paired"),
        "full_split_l1_r2_paired": me_state.get("full_split_l1_r2_paired"),
        "full_split_l2_r2_paired": me_state.get("full_split_l2_r2_paired"),
        "full_split_l2_r3_paired": me_state.get("full_split_l2_r3_paired"),
        "compact_unused_slots": me_state.get("compact_unused_slots"),
        "split_entry_losers_seeded": me_state.get("split_entry_losers_seeded"),
        "winners_reseeded_rounds": me_state.get("winners_reseeded_rounds"),
        "losers_reseeded_rounds": me_state.get("losers_reseeded_rounds"),
    }

    for slot_key in sorted(blueprint.slots.keys(), key=bracket_slot_sort_key):
        if slot_key in slots_with_games:
            continue
        if _compact_full_split_unused_slot(display_state, slot_key):
            continue
        slot = blueprint.slots[slot_key]
        seeded = slot_teams.get(slot_key, [None, None])
        team_a_id, team_b_id = seeded[0], seeded[1]
        if not reseed_each_round or team_a_id is None or team_b_id is None:
            team_a_id, team_b_id = _resolve_slot_participants(
                slot,
                state=display_state,
                slot_winners=slot_winners,
                reseed_each_round=reseed_each_round,
                play_in_byes=play_in_byes,
            )
        if team_a_id is None and team_b_id is None:
            continue
        # Compact Gold Cup byes and half-filled drop slots are not real series.
        # Showing them makes the first middle round look like a later round and
        # leaves empty losers-bracket cards.
        from backend.sim.multi_elim_sim import _full_split_compact_active

        if _full_split_compact_active(blueprint, config):
            if team_a_id is None or team_b_id is None:
                continue
            if str(slot_key).startswith("L1-R1-") and not display_state.get("full_split_l1_r1_paired"):
                continue
            if str(slot_key).startswith("L1-R2-") and not display_state.get("full_split_l1_r2_paired"):
                continue
            if str(slot_key).startswith("L2-R2-") and not display_state.get("full_split_l2_r2_paired"):
                continue
            if str(slot_key).startswith("L2-R3-") and not display_state.get("full_split_l2_r3_paired"):
                continue
        preview = _preview_matchup_payload(
            db,
            slot_key=slot_key,
            round_number=slot.round,
            away_team_id=team_a_id,
            home_team_id=team_b_id,
            bracket_tree=slot.tree,
            bracket_round=slot.round,
        )
        pair_losses = gf_pair_losses.get(slot_key)
        if pair_losses:
            preview["pair_losses"] = {
                int(team_id): int(losses) for team_id, losses in pair_losses.items()
            }
        payload.append(preview)

    from backend.sim.multi_elim_sim import _full_split_compact_active

    if _full_split_compact_active(blueprint, config):
        payload = [
            row
            for row in payload
            if (row.get("game") or {}).get("away_team") and (row.get("game") or {}).get("home_team")
        ]
    return payload


def _multi_elim_preview_games(db: Session, stage: TournamentStage, entries: list[TournamentEntry]) -> list[dict]:
    blueprint = _multi_elim_blueprint_for_stage(stage, entries)
    if blueprint is None:
        return []
    config = stage.config or {}
    saved_slot_teams = (config.get("me_state") or {}).get("slot_teams") or {}
    slot_teams = _seed_slot_teams_from_entries(entries, blueprint, config)
    for slot_key, teams in saved_slot_teams.items():
        if slot_key not in slot_teams and (teams[0] is not None or teams[1] is not None):
            slot_teams[slot_key] = [teams[0], teams[1]]

    from backend.sim.playoff_bracket import bracket_slot_sort_key

    preview: list[dict] = []
    for slot_key in sorted(slot_teams.keys(), key=bracket_slot_sort_key):
        team_a_id, team_b_id = slot_teams[slot_key]
        if team_a_id is None and team_b_id is None:
            continue
        slot = blueprint.slots.get(slot_key)
        round_number = slot.round if slot is not None else _bracket_round_from_slot(slot_key)
        preview.append(
            _preview_matchup_payload(
                db,
                slot_key=slot_key,
                round_number=round_number,
                away_team_id=team_a_id,
                home_team_id=team_b_id,
                bracket_tree=slot.tree if slot is not None else None,
                bracket_round=round_number,
            )
        )
    return preview


def _single_elim_preview_games(db: Session, stage: TournamentStage, entries: list[TournamentEntry]) -> list[dict]:
    from backend.sim.bracket_seeding import parse_bracket_seeding_config
    from backend.sim.playoff_bracket import (
        division_aware_bracket_pairings,
        divisional_pairing_mode,
        locked_bracket_pairings,
        play_in_first_round_pairings,
    )
    from backend.sim.tournament_engine import _ensure_play_in_byes

    config = dict(stage.config or {})
    ordered_entries = sorted(entries, key=lambda row: row.seed or 999)
    teams_by_id = {
        team.id: team
        for team in (db.get(Team, entry.team_id) for entry in ordered_entries)
        if team is not None
    }
    play_in_byes = _ensure_play_in_byes(config, len(ordered_entries))
    mode = divisional_pairing_mode(config)
    if play_in_byes > 0:
        pairings = play_in_first_round_pairings(
            ordered_entries, teams_by_id, play_in_byes=play_in_byes, mode=mode
        )
        round_number = 1
    else:
        teams = [teams_by_id[entry.team_id] for entry in ordered_entries if entry.team_id in teams_by_id]
        seeding = parse_bracket_seeding_config(config)
        if not seeding.reseed_each_round and not mode:
            pairings = locked_bracket_pairings(teams)
        else:
            pairings = division_aware_bracket_pairings(teams, mode=mode)
        round_number = 1

    preview: list[dict] = []
    for slot_index, (higher_team, lower_team) in enumerate(pairings, start=1):
        slot_key = f"R{round_number}-M{slot_index}"
        preview.append(
            _preview_matchup_payload(
                db,
                slot_key=slot_key,
                round_number=round_number,
                away_team_id=higher_team.id,
                home_team_id=lower_team.id,
            )
        )
    return preview


def _single_elim_match_count(entry_count: int, round_number: int, play_in_byes: int) -> int:
    """How many matchup slots a single-elim round should show."""
    from backend.sim.multi_elim_bracket import bracket_size_for

    if entry_count < 2:
        return 0
    if play_in_byes > 0:
        if round_number == 1:
            return max(0, (entry_count - play_in_byes) // 2)
        teams_after = play_in_byes + max(0, (entry_count - play_in_byes) // 2)
        teams_in_round = teams_after // (2 ** (round_number - 2))
        return max(0, teams_in_round // 2)
    return max(0, (bracket_size_for(entry_count) // (2 ** (round_number - 1))) // 2)


def _single_elim_future_preview_games(
    db: Session,
    stage: TournamentStage,
    entries: list[TournamentEntry],
    existing_slots: set[str],
) -> list[dict]:
    """Preview seed matchups and TBD later rounds while series are in progress."""
    from backend.sim.tournament_engine import (
        _ensure_play_in_byes,
        _round_series_length,
        _series_decided,
        _single_elim_total_rounds,
        scrub_classic_single_elim_ghost_state,
    )

    config = dict(stage.config or {})
    entry_count = len(entries) or int(config.get("team_count") or 0)
    if entry_count < 2:
        return []
    entry_team_ids = {entry.team_id for entry in entries if entry.team_id is not None}
    # Scrub a copy for preview only — persist via sync_single_elim_entry_statuses.
    scrub_classic_single_elim_ghost_state(config, entry_team_ids, entry_count=entry_count)
    play_in_byes = _ensure_play_in_byes(config, entry_count)
    # Use the real SE round count. log2(bracket_size)+1 overcounts when byes are
    # present (WWF 82 → phantom round 8), so Finals never appears in the UI.
    winners_rounds = _single_elim_total_rounds(config, entry_count=entry_count)

    series_wins = config.get("series_wins") or {}
    slot_meta = config.get("slot_meta") or {}
    preview: list[dict] = []
    preview_slots: set[str] = set()

    def _add(row: dict) -> None:
        slot = row.get("bracket_slot")
        if not slot or slot in existing_slots or slot in preview_slots:
            return
        round_number = int(row.get("bracket_round") or row.get("round_number") or 0)
        if winners_rounds and round_number > winners_rounds:
            return
        away_id = ((row.get("game") or {}).get("away_team") or {}).get("id")
        home_id = ((row.get("game") or {}).get("home_team") or {}).get("id")
        for team_id in (away_id, home_id):
            if team_id is not None and entry_team_ids and int(team_id) not in entry_team_ids:
                return
        preview_slots.add(slot)
        preview.append(row)

    # Opening round from seeds when R1 has not been materialized yet.
    if not any(str(slot).startswith("R1-M") for slot in existing_slots | set(series_wins)):
        for row in _single_elim_preview_games(db, stage, entries):
            _add(row)

    # Known series from config that do not yet have TournamentGame rows.
    for slot, wins in series_wins.items():
        if not str(slot).startswith("R"):
            continue
        round_number = _bracket_round_from_slot(slot)
        if winners_rounds and round_number > winners_rounds:
            continue
        meta = slot_meta.get(slot) or {}
        higher_id = meta.get("higher_seed_id")
        lower_id = meta.get("lower_seed_id")
        if higher_id is None or lower_id is None:
            team_ids = [int(team_id) for team_id in wins]
            if len(team_ids) < 2:
                continue
            higher_id, lower_id = team_ids[0], team_ids[1]
        if entry_team_ids and (
            int(higher_id) not in entry_team_ids or int(lower_id) not in entry_team_ids
        ):
            continue
        _add(
            _preview_matchup_payload(
                db,
                slot_key=slot,
                round_number=round_number,
                away_team_id=int(higher_id),
                home_team_id=int(lower_id),
            )
        )

    # When a round is fully decided, preview the next round's pairings.
    for round_number in range(1, winners_rounds):
        prefix = f"R{round_number}-M"
        next_round = round_number + 1
        next_prefix = f"R{next_round}-M"
        if any(str(slot).startswith(next_prefix) for slot in existing_slots | set(series_wins) | preview_slots):
            continue
        round_slots = sorted(
            (slot for slot in series_wins if str(slot).startswith(prefix)),
            key=lambda key: int(str(key).rsplit("-M", 1)[-1]),
        )
        if not round_slots:
            continue
        series_length = _round_series_length(config, round_number)
        if not all(_series_decided(series_wins[slot], series_length) for slot in round_slots):
            continue
        winner_ids = [int(max(series_wins[slot].items(), key=lambda item: item[1])[0]) for slot in round_slots]
        if play_in_byes > 0 and round_number == 1:
            bye_ids = [
                entry.team_id
                for entry in sorted(entries, key=lambda row: row.seed or 999)
                if (entry.seed or 0) <= play_in_byes
            ]
            winner_ids = bye_ids + winner_ids
        from backend.sim.bracket_seeding import parse_bracket_seeding_config
        from backend.sim.playoff_bracket import division_aware_bracket_pairings, divisional_pairing_mode

        reseed_each_round = parse_bracket_seeding_config(config).reseed_each_round
        slot_index = 1
        if reseed_each_round:
            winner_teams = [db.get(Team, team_id) for team_id in winner_ids]
            winner_teams = [team for team in winner_teams if team is not None]
            for higher_team, lower_team in division_aware_bracket_pairings(
                winner_teams, mode=divisional_pairing_mode(config)
            ):
                _add(
                    _preview_matchup_payload(
                        db,
                        slot_key=f"R{next_round}-M{slot_index}",
                        round_number=next_round,
                        away_team_id=higher_team.id,
                        home_team_id=lower_team.id,
                    )
                )
                slot_index += 1
        else:
            for index in range(0, len(winner_ids) - 1, 2):
                _add(
                    _preview_matchup_payload(
                        db,
                        slot_key=f"R{next_round}-M{slot_index}",
                        round_number=next_round,
                        away_team_id=winner_ids[index],
                        home_team_id=winner_ids[index + 1],
                    )
                )
                slot_index += 1

    # TBD skeleton for rounds that still have no known matchups.
    for round_number in range(2, winners_rounds + 1):
        match_count = _single_elim_match_count(entry_count, round_number, play_in_byes)
        for slot_index in range(1, match_count + 1):
            _add(
                _preview_matchup_payload(
                    db,
                    slot_key=f"R{round_number}-M{slot_index}",
                    round_number=round_number,
                    away_team_id=None,
                    home_team_id=None,
                )
            )

    return preview


def _bracket_games_payload(
    db: Session,
    stage: TournamentStage,
    games: list[TournamentGame],
    game_payload_by_id: dict[int, dict] | None = None,
) -> list[dict]:
    raw_entries = db.query(TournamentEntry).filter(TournamentEntry.stage_id == stage.id, TournamentEntry.group_id.is_(None)).all()

    uses_multi_elim_slots = stage.format in {"double_elim", "triple_elim"} or (
        stage.format == "single_elim"
        and (
            int((stage.config or {}).get("independent_bracket_count") or 0) > 1
            or bool((stage.config or {}).get("me_slots"))
        )
    )
    if uses_multi_elim_slots and raw_entries:
        from backend.sim.multi_elim_bracket import max_rounds_by_tree

        blueprint = _multi_elim_blueprint_for_stage(stage, raw_entries)
        max_rounds = max_rounds_by_tree(blueprint.slots) if blueprint is not None else None
        return _add_bracket_best_of(
            stage.config,
            _multi_elim_bracket_games_payload(db, stage, games, raw_entries),
            max_round_by_tree=max_rounds,
        )

    def _game_payload(game_id: int) -> dict:
        if game_payload_by_id is not None:
            return game_payload_by_id.get(game_id, {})
        return game_payload(db, db.get(Game, game_id))

    bracket_games = [
        {
            "id": tournament_game.id,
            "bracket_slot": tournament_game.bracket_slot,
            "bracket_tree": None,
            "bracket_round": _bracket_round_from_slot(tournament_game.bracket_slot or ""),
            "round_number": tournament_game.round_number,
            "series_game_number": tournament_game.series_game_number,
            "is_tiebreaker": (_game_payload(tournament_game.game_id) or {}).get("game_type") == "tiebreaker",
            "game": _game_payload(tournament_game.game_id),
        }
        for tournament_game in games
        if tournament_game.group_id is None
    ]

    max_rounds = None
    if stage.format == "single_elim":
        from backend.sim.tournament_engine import (
            _ensure_play_in_byes,
            _single_elim_total_rounds,
            scrub_classic_single_elim_ghost_state,
        )

        config = dict(stage.config or {})
        team_count = len(raw_entries) or int(config.get("team_count") or 0)
        entry_team_ids = {entry.team_id for entry in raw_entries if entry.team_id is not None}
        # Scrub a copy for labeling/filtering; persist via sync/repair paths.
        scrub_classic_single_elim_ghost_state(config, entry_team_ids, entry_count=team_count)
        winners_rounds = 0
        if team_count > 1:
            _ensure_play_in_byes(config, team_count)
            # Match sim round count — do not add a phantom round for play-in byes.
            winners_rounds = _single_elim_total_rounds(config, entry_count=team_count)
            max_rounds = {"W": winners_rounds}

        def _row_team_ids(row: dict) -> set[int]:
            game = row.get("game") or {}
            ids: set[int] = set()
            for side in ("away_team", "home_team"):
                team = game.get(side) or {}
                team_id = team.get("id")
                if team_id is not None:
                    ids.add(int(team_id))
            return ids

        # Defense in depth: drop ghost slots / outsider teams from the live payload.
        filtered_games: list[dict] = []
        for row in bracket_games:
            round_number = int(row.get("bracket_round") or row.get("round_number") or 0)
            if winners_rounds and round_number > winners_rounds:
                continue
            team_ids = _row_team_ids(row)
            if entry_team_ids and team_ids and not team_ids.issubset(entry_team_ids):
                continue
            filtered_games.append(row)
        bracket_games = filtered_games

        existing_slots = {row["bracket_slot"] for row in bracket_games if row.get("bracket_slot")}
        if raw_entries:
            bracket_games.extend(
                _single_elim_future_preview_games(db, stage, raw_entries, existing_slots)
            )
        # Classic SE has no losers tree — championship is "Finals", not "Winner Finals".
        return _add_bracket_best_of(
            config,
            bracket_games,
            max_round_by_tree=max_rounds,
            winners_finals_label="Finals",
        )

    if bracket_games or stage.format not in _BRACKET_FORMATS:
        if stage.format == "best_of_series":
            from backend.sim.tournament_engine import _best_of_series_length

            config = dict(stage.config or {})
            config.setdefault("default_games", _best_of_series_length(config))
            return _add_bracket_best_of(config, bracket_games, max_round_by_tree=max_rounds)
        return _add_bracket_best_of(stage.config, bracket_games, max_round_by_tree=max_rounds)

    if not raw_entries:
        return []

    return _add_bracket_best_of(
        stage.config,
        _single_elim_preview_games(db, stage, raw_entries),
        max_round_by_tree=max_rounds,
        winners_finals_label="Finals",
    )


def _preview_standing_row(mark: dict, seed: int) -> dict:
    """One unplayed national row so the table can show the nation logo."""
    return {
        "standing": seed,
        "entry_id": None,
        "team_id": mark.get("team_id"),
        "seed": seed,
        "status": "preview",
        "wins": 0,
        "losses": 0,
        "run_diff": 0,
        "win_pct": 0,
        "team": mark,
        "pool_standing": seed,
        "advancement_markers": [],
    }


def _preview_group_payload(group_id: int, name: str, marks: list[dict], *, synthetic: bool = False) -> dict:
    payload = {
        "id": group_id,
        "name": name,
        "entries": [
            {
                "id": None,
                "team": mark,
                "seed": index,
                "status": "preview",
                "pool_standing": index,
                "advancement_markers": [],
            }
            for index, mark in enumerate(marks, start=1)
        ],
        "standings": [_preview_standing_row(mark, index) for index, mark in enumerate(marks, start=1)],
        "game_count": 0,
        "games": [],
        "preview": True,
    }
    if synthetic:
        payload["synthetic"] = True
    return payload


def _national_field_preview(
    db: Session,
    tournament: Tournament | None,
    stage: TournamentStage,
    groups: list[TournamentGroup],
    entries: list[TournamentEntry],
) -> list[dict] | None:
    """Show configured nations before the calendar assembles entries.

    Conference XIII's groups are drawn at random when the stage opens, so the
    preview is one field list instead of a fake draw. Named groups (I–XII)
    keep their authored membership.
    """
    if entries or tournament is None or tournament.team_source != "national":
        return None
    config = tournament.entry_config or {}
    if not config:
        return None
    from backend.wbl import nation_mark_payloads

    spec_groups = [group for group in (config.get("groups") or []) if group.get("nation_ids")]
    if spec_groups:
        marks_by_name = {
            group.get("name") or "": nation_mark_payloads(
                db, [int(nation_id) for nation_id in (group.get("nation_ids") or [])]
            )
            for group in spec_groups
        }
        if not any(marks_by_name.values()):
            return None
        if not groups:
            return [
                _preview_group_payload(index, name, marks, synthetic=True)
                for index, (name, marks) in enumerate(marks_by_name.items(), start=1)
            ]
        return [
            _preview_group_payload(group.id, group.name, marks_by_name.get(group.name) or [])
            for group in groups
        ]

    marks = nation_mark_payloads(db, [int(nation_id) for nation_id in (config.get("nation_ids") or [])])
    if not marks:
        return None
    if len(groups) == 1:
        return [_preview_group_payload(groups[0].id, groups[0].name, marks)]
    return [_preview_group_payload(groups[0].id if groups else 0, "Field", marks, synthetic=not groups)]


def tournament_stage_payload(
    db: Session,
    stage: TournamentStage,
    *,
    tournament: Tournament | None = None,
    stages: list[TournamentStage] | None = None,
    stage_counts: dict[int, tuple[int, str]] | None = None,
    include_games: bool = True,
) -> dict:
    """Serialize one tournament stage with groups, standings, and optional games.

    When ``include_games`` is False (default for parent tournament detail), omit
    ``bracket_games`` / group ``games`` bodies and only report counts. Use
    ``GET /api/tournaments/{id}/stages/{n}`` for the full game tree.
    """
    groups = db.query(TournamentGroup).filter(TournamentGroup.stage_id == stage.id).all()
    entries = db.query(TournamentEntry).filter(TournamentEntry.stage_id == stage.id).all()
    if tournament is None:
        tournament = db.get(Tournament, stage.tournament_id)
    if stages is None and tournament is not None:
        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number)
            ).all()
        )
    if stage_counts is None and tournament is not None and stages:
        stage_counts = tournament_entrant_counts(db, tournament, stages)
    entry_count = 0
    entry_count_source = "unknown"
    if stage_counts is not None:
        entry_count, entry_count_source = stage_counts.get(stage.id, (0, "unknown"))
    if include_games and stage.format == "triple_elim":
        from backend.sim.multi_elim_sim import repair_unseated_split_losers

        if repair_unseated_split_losers(db, stage):
            db.info["pending_bracket_repair"] = True
            db.refresh(stage)
    games = db.query(TournamentGame).filter(TournamentGame.stage_id == stage.id).all()
    pool_stage_formats = frozenset({"pool_play", "swiss", "swiss_pool_race", "round_robin"})
    # SIM-349: reclaim pool games wrongly stored as bracket before counting / standings.
    if stage.format in pool_stage_formats:
        from backend.sim.tournament_engine import repair_orphaned_pool_games

        if repair_orphaned_pool_games(db, stage):
            db.info["pending_pool_game_repair"] = True
            games = db.query(TournamentGame).filter(TournamentGame.stage_id == stage.id).all()
    team_to_group = {
        entry.team_id: entry.group_id
        for entry in entries
        if entry.team_id is not None and entry.group_id is not None
    }

    def _effective_group_id(tournament_game: TournamentGame) -> int | None:
        if tournament_game.group_id is not None:
            return tournament_game.group_id
        if stage.format not in pool_stage_formats:
            return None
        home_group = team_to_group.get(tournament_game.home_team_id)
        away_group = team_to_group.get(tournament_game.away_team_id)
        if home_group is not None and home_group == away_group:
            return home_group
        return None

    game_count_by_group: dict[int | None, int] = defaultdict(int)
    bracket_game_count = 0
    for tournament_game in games:
        owner = _effective_group_id(tournament_game)
        game_count_by_group[owner] += 1
        if owner is None:
            bracket_game_count += 1
    advancement_rules = db.scalars(
        select(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id == stage.id)
    ).all()
    advancement_payload = []
    for rule in advancement_rules:
        to_stage = db.get(TournamentStage, rule.to_stage_id)
        from_group = db.get(TournamentGroup, rule.from_group_id) if rule.from_group_id else None
        to_group = db.get(TournamentGroup, rule.to_group_id) if rule.to_group_id else None
        advancement_payload.append(
            {
                "id": rule.id,
                "from_group": from_group.name if from_group else None,
                "to_stage": to_stage.stage_number if to_stage else None,
                "to_group": to_group.name if to_group else None,
                "qualifier_type": rule.qualifier_type,
                "spots": rule.spots,
                "description": describe_advancement_rule(
                    rule,
                    from_group=from_group.name if from_group else None,
                    to_stage_number=to_stage.stage_number if to_stage else None,
                ),
            }
        )
    entries_by_group = defaultdict(list)
    # Plain: rank each group once and share the result — ranking scans every
    # group game and box score, which dominated response time on big events.
    ordered_cache: dict[int, list[TournamentEntry]] = {}
    pool_markers = compute_pool_advancement_markers(db, stage, advancement_rules, entries, ordered_cache=ordered_cache)
    pool_standing_by_team = compute_pool_standing_map(db, stage, entries, ordered_cache=ordered_cache)
    # SIM-476: Big XII Table berth recipes → league-shaped — P / — R quals.
    # Tournament detail Stage 1 pool standings (PoolStandings) read these; do not rely on
    # family_key alone — type=wbl covers older rows. Always attach the key for WBL events.
    movement_recipes = None
    family_tier = None
    attach_wbl_movement_quals = False
    if tournament is not None:
        from backend.wbl import movement_qualification_for_standing, uses_family_logo

        if uses_family_logo(tournament):
            attach_wbl_movement_quals = True
            family_tier = int(getattr(tournament, "family_tier", None) or 0)
            movement_recipes = list(
                db.scalars(
                    select(BerthRecipe)
                    .where(BerthRecipe.source_tournament_id == tournament.id)
                    .order_by(BerthRecipe.id)
                ).all()
            )
    use_elo = tournament is not None and tournament.team_source == "national"
    # Live Elo for rating display; phase-start ranks stay locked on entries.
    live_elo_lookup = rating_lookup(db) if use_elo else None
    official_elo_lookup = None
    if use_elo and tournament is not None:
        needs_official = any(entry.elo_rank is None for entry in entries)
        if needs_official:
            official_elo_lookup = rating_lookup_at_event_start(db, tournament)
        else:
            # Rank snapshots are complete — skip expensive replay for rank fallback.
            official_elo_lookup = None

    entry_team_ids = {entry.team_id for entry in entries if entry.team_id is not None}
    entry_teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(entry_team_ids))).all()
    } if entry_team_ids else {}
    entry_team_cards = {team_id: team_card_payload(team) for team_id, team in entry_teams.items()}
    seed_label_config = dict(stage.config or {})
    from backend.sim.bracket_seeding import group_letter_from_name, uses_pool_seed_labels

    if uses_pool_seed_labels(seed_label_config):
        pool_groups = dict(seed_label_config.get("entry_pool_groups") or {})
        pool_ranks = dict(seed_label_config.get("entry_pool_ranks") or {})
        group_id_by_team = {
            entry.team_id: entry.group_id
            for entry in entries
            if entry.team_id is not None and entry.group_id is not None
        }
        # Pool tables already know finish-in-group; use that instead of the global seed.
        for team_id, rank in pool_standing_by_team.items():
            if rank is not None:
                pool_ranks.setdefault(str(team_id), rank)
        unresolved_team_ids = {
            entry.team_id
            for entry in entries
            if entry.team_id is not None
            and (
                str(entry.team_id) not in pool_groups
                or str(entry.team_id) not in pool_ranks
                or entry.team_id not in group_id_by_team
            )
        }
        if unresolved_team_ids and stage.tournament_id is not None:
            previous_stages = db.scalars(
                select(TournamentStage)
                .where(
                    TournamentStage.tournament_id == stage.tournament_id,
                    TournamentStage.stage_number < stage.stage_number,
                )
                .order_by(TournamentStage.stage_number.desc())
            ).all()
            for previous_stage in previous_stages:
                if previous_stage.format not in pool_stage_formats:
                    continue
                previous_entries = db.scalars(
                    select(TournamentEntry).where(TournamentEntry.stage_id == previous_stage.id)
                ).all()
                previous_standings = compute_pool_standing_map(db, previous_stage, previous_entries)
                for previous_entry in previous_entries:
                    if previous_entry.team_id is None or previous_entry.team_id not in unresolved_team_ids:
                        continue
                    if previous_entry.group_id is not None:
                        group_id_by_team.setdefault(previous_entry.team_id, previous_entry.group_id)
                    rank = previous_standings.get(previous_entry.team_id)
                    if rank is not None:
                        pool_ranks.setdefault(str(previous_entry.team_id), rank)
                    if (
                        previous_entry.team_id in group_id_by_team
                        and str(previous_entry.team_id) in pool_ranks
                    ):
                        unresolved_team_ids.discard(previous_entry.team_id)
                if not unresolved_team_ids:
                    break
        group_ids = set(group_id_by_team.values())
        group_names = {
            group_id: group.name
            for group_id in group_ids
            if (group := db.get(TournamentGroup, group_id)) is not None
        }
        for team_id, group_id in group_id_by_team.items():
            if group_id not in group_names:
                continue
            letter = group_letter_from_name(group_names[group_id])
            if letter:
                pool_groups.setdefault(str(team_id), letter)
        if pool_groups:
            seed_label_config["entry_pool_groups"] = pool_groups
        if pool_ranks:
            seed_label_config["entry_pool_ranks"] = pool_ranks

    def _entry_payload(entry: TournamentEntry) -> dict:
        from backend.sim.bracket_seeding import format_pool_seed_label

        team = entry_teams.get(entry.team_id)
        entry_payload = {
            "id": entry.id,
            "team": entry_team_cards.get(entry.team_id),
            "seed": entry.seed,
            "seed_label": format_pool_seed_label(entry.seed, entry.team_id, seed_label_config),
            "status": entry.status,
            "pool_standing": pool_standing_by_team.get(entry.team_id),
            "advancement_markers": pool_markers.get(entry.team_id, []),
        }
        if stage.format in {"double_elim", "triple_elim"} or (
            stage.format == "single_elim"
            and (
                int((stage.config or {}).get("independent_bracket_count") or 0) > 1
                or bool((stage.config or {}).get("me_slots"))
            )
        ):
            # loss_counts is rebuilt from recorded bracket results and is the
            # authoritative elimination source; entry.status can go stale after
            # bracket repairs/rewinds, so always send the loss count (0 before
            # any series has been decided).
            loss_counts = (stage.config or {}).get("loss_counts") or {}
            entry_payload["bracket_losses"] = int(loss_counts.get(str(entry.team_id)) or 0)
        if use_elo:
            live = rating_for_team(db, team, lookup=live_elo_lookup)
            official = rating_for_team(db, team, lookup=official_elo_lookup)
            rating_payload = official_rating_payload(entry=entry, live=live, official=official)
            if rating_payload:
                entry_payload.update(rating_payload)
        return entry_payload

    for entry in entries:
        entries_by_group[entry.group_id].append(_entry_payload(entry))

    game_payload_by_id: dict[int, dict] = {}
    if include_games:
        # Plain: serialize all stage games in one batch instead of one query per game.
        stage_game_ids = [tournament_game.game_id for tournament_game in games]
        stage_games = (
            db.scalars(select(Game).where(Game.id.in_(stage_game_ids))).all() if stage_game_ids else []
        )
        game_payload_by_id = {
            game.id: payload
            for game, payload in zip(
                stage_games,
                game_payloads(db, stage_games, include_park_details=False, include_inning_scores=False),
            )
        }

    bracket_entries = [] if stage.format in pool_stage_formats else sorted(
        entries_by_group[None],
        key=lambda row: row.get("seed") or 999,
    )

    def _group_standings_payload(group) -> list[dict]:
        if stage.format not in pool_stage_formats:
            return []

        from backend.sim.group_tiebreakers import group_standings_snapshot

        rows: list[dict] = []
        for snapshot in group_standings_snapshot(db, stage, entries, group_id=group.id, ordered=ordered_cache.get(group.id)):
            team = entry_teams.get(snapshot["team_id"])
            standing = snapshot["standing"]
            row = {
                **snapshot,
                "team": entry_team_cards.get(snapshot["team_id"]),
                "pool_standing": standing,
                "advancement_markers": pool_markers.get(snapshot["team_id"], []),
            }
            if use_elo:
                live = rating_for_team(db, team, lookup=live_elo_lookup)
                official = rating_for_team(db, team, lookup=official_elo_lookup)
                rating_payload = official_rating_payload(
                    entry=next((entry for entry in entries if entry.team_id == snapshot["team_id"]), None),
                    live=live,
                    official=official,
                )
                if rating_payload:
                    row.update(rating_payload)
            rows.append(row)
        return rows

    def _group_games_payload(group) -> list[dict]:
        if not include_games:
            return []
        return [
            {
                "id": tournament_game.id,
                "bracket_slot": tournament_game.bracket_slot,
                "round_number": tournament_game.round_number,
                "series_game_number": tournament_game.series_game_number,
                "is_tiebreaker": (game_payload_by_id.get(tournament_game.game_id) or {}).get("game_type")
                == "tiebreaker",
                "game": game_payload_by_id.get(tournament_game.game_id, {}),
            }
            for tournament_game in games
            if _effective_group_id(tournament_game) == group.id
        ]

    # SIM-349: pool/swiss stages never expose a bracket tree — orphan games that
    # still have group_id null must not hide PoolStandings on Home.
    if stage.format in pool_stage_formats or not include_games:
        bracket_games = []
    else:
        pool_owned_game_ids = {
            tournament_game.id
            for tournament_game in games
            if _effective_group_id(tournament_game) is not None
        }
        bracket_source_games = [
            tournament_game
            for tournament_game in games
            if tournament_game.id not in pool_owned_game_ids
        ]
        bracket_games = _bracket_games_payload(db, stage, bracket_source_games, game_payload_by_id)
    from backend.wbl import group_display_name, uses_family_logo

    wbl_stage = bool(tournament is not None and uses_family_logo(tournament))
    group_rows = [
        {
            "id": group.id,
            "name": group_display_name(group.name, wbl=True) if wbl_stage else group.name,
            "entries": entries_by_group[group.id],
            "standings": _group_standings_payload(group),
            "game_count": game_count_by_group.get(group.id, 0),
            "games": _group_games_payload(group),
        }
        for group in groups
    ]
    preview_groups = _national_field_preview(db, tournament, stage, groups, entries)
    if preview_groups is not None:
        group_rows = preview_groups

    # SIM-476: stamp after preview swap — national field preview rebuilds standings
    # without going through _group_standings_payload (UAT: Big XII Table).
    if attach_wbl_movement_quals:
        for group in group_rows:
            for row in group.get("standings") or []:
                standing = row.get("pool_standing") if row.get("pool_standing") is not None else row.get("standing")
                row["qualifications"] = movement_qualification_for_standing(
                    tier=family_tier or 0,
                    standing=standing,
                    recipes=movement_recipes,
                )
            for entry_row in group.get("entries") or []:
                standing = entry_row.get("pool_standing")
                entry_row["qualifications"] = movement_qualification_for_standing(
                    tier=family_tier or 0,
                    standing=standing,
                    recipes=movement_recipes,
                )

    stage_name = stage.name
    if tournament is not None:
        from backend.wbl import stage_display_name, uses_family_logo

        if uses_family_logo(tournament):
            stage_name = stage_display_name(stage.name, wbl=True)

    return {
        "id": stage.id,
        "tournament_id": stage.tournament_id,
        "stage_number": stage.stage_number,
        "name": stage_name,
        "format": stage.format,
        "config": stage.config,
        "status": stage.status,
        "current_bracket_round": stage.current_bracket_round,
        "entry_count": entry_count,
        "entry_count_source": entry_count_source,
        "games_included": bool(include_games),
        "game_count": len(games),
        "bracket_game_count": bracket_game_count,
        "advancement_rules": advancement_payload,
        "entries": bracket_entries,
        "groups": group_rows,
        "bracket_games": bracket_games,
    }


def _tournament_source_payload(tournament: Tournament) -> dict:
    """Compact tournament identity + logo fields for berth source cells."""
    logos = _logo_fields(
        "tournaments",
        tournament.name,
        tournament.abbreviation,
        tournament.logo_path,
    )
    _heal_empty_logo_path(tournament, logos["logo_path"] if logos["logo_paths"] else None)
    _, color_primary, color_secondary = resolve_logo_path(
        "tournaments", tournament.name, tournament.abbreviation
    )
    return {
        "id": tournament.id,
        "name": tournament.name,
        "abbreviation": tournament.abbreviation,
        "season": tournament.season,
        "logo_path": logos["logo_path"],
        "logo_paths": logos["logo_paths"],
        "logo_missing": not bool(logos["logo_paths"]),
        "color_primary": color_primary,
        "color_secondary": color_secondary,
    }


def _qualifier_spot_dict(
    spot: QualifierSpot,
    *,
    source_tournament: Tournament | None,
    target_tournament: Tournament | None,
    league: League | None,
    assigned_team: Team | None,
    target_series_name: str | None = None,
    recipe: BerthRecipe | None = None,
    fill_state: str | None = None,
    assigned_teams: list[Team] | None = None,
) -> dict:
    from backend.berth_recipes import display_fill_state, recipe_label
    from backend.wbl import rewrite_legacy_brand_text, tournament_display_name

    source_season = source_tournament.season if source_tournament is not None else None
    is_next_edition = source_season is not None and int(spot.target_season) > int(source_season)
    pending_next = is_next_edition and spot.target_tournament_id is None
    raw_series_name = (
        tournament_display_name(target_tournament)
        if target_tournament is not None
        else target_series_name
    )
    series_name = rewrite_legacy_brand_text(raw_series_name)
    if pending_next:
        display_name = (
            f"Next edition of {series_name} ({spot.target_season})"
            if series_name
            else f"Next edition ({spot.target_season})"
        )
    elif target_tournament is not None:
        display_name = tournament_display_name(target_tournament)
        if is_next_edition:
            display_name = f"{display_name} ({spot.target_season})"
    else:
        display_name = series_name
    team_list = assigned_teams if assigned_teams is not None else ([assigned_team] if assigned_team else [])
    first_team = team_list[0] if team_list else assigned_team
    source_name = (
        tournament_display_name(source_tournament) if source_tournament is not None else None
    )
    return {
        "id": spot.id,
        "target_season": spot.target_season,
        "target_tournament_id": spot.target_tournament_id,
        "target_tournament_name": display_name,
        "target_series_key": getattr(spot, "target_series_key", None),
        "target_series_name": series_name,
        "target_edition": "next" if is_next_edition else "this",
        "is_next_edition": is_next_edition,
        "pending_next_edition": pending_next,
        "target_team_source": target_tournament.team_source if target_tournament else None,
        "target_tournament_type": target_tournament.type if target_tournament else None,
        "gac_season": spot.target_season,
        "source_tournament_id": spot.source_tournament_id,
        "source_tournament_name": source_name,
        "source_tournament": (
            _tournament_source_payload(source_tournament) if source_tournament else None
        ),
        "source_season": source_season,
        "source_league_id": league.id if league else spot.source_league_id,
        "source_league_name": league.name if league else None,
        "source_league": league_payload(league) if league else None,
        "qualifier_type": spot.qualifier_type,
        "spots": spot.spots,
        "notes": rewrite_legacy_brand_text(spot.notes),
        "assigned_team_id": first_team.id if first_team is not None else spot.assigned_team_id,
        "assigned_team": team_payload(first_team) if first_team else None,
        "assigned_teams": [team_payload(team) for team in team_list],
        "auto_assigned": first_team is not None and spot.assigned_team_id is None,
        "status": spot.status,
        "fill_state": fill_state or display_fill_state(spot),
        "recipe_id": getattr(spot, "recipe_id", None),
        "recipe_slot": getattr(spot, "recipe_slot", None),
        "recipe_kind": recipe.kind if recipe is not None else None,
        "recipe_label": recipe_label(recipe.kind) if recipe is not None else None,
        "source_stage_number": getattr(spot, "source_stage_number", None),
    }


def qualifier_spot_payload(db: Session, spot: QualifierSpot) -> dict:
    """Serialize one qualifier spot with source/target tournament names."""
    rows = qualifier_spot_payloads(db, [spot])
    return rows[0]


def qualifier_spot_payloads(db: Session, spots: list[QualifierSpot]) -> list[dict]:
    """Batch-serialize qualifier spots, sharing tournament/league/team lookups."""
    from backend.sim.tournament_engine import display_team_for_qualifier_spot

    if not spots:
        return []

    tournament_ids = {
        spot_id
        for spot in spots
        for spot_id in (spot.source_tournament_id, spot.target_tournament_id)
        if spot_id is not None
    }
    league_ids = {spot.source_league_id for spot in spots if spot.source_league_id is not None}
    assigned_team_ids = {spot.assigned_team_id for spot in spots if spot.assigned_team_id is not None}
    recipe_ids = {spot.recipe_id for spot in spots if getattr(spot, "recipe_id", None) is not None}

    tournaments = {
        tournament.id: tournament
        for tournament in db.scalars(select(Tournament).where(Tournament.id.in_(tournament_ids))).all()
    } if tournament_ids else {}
    leagues = {
        league.id: league
        for league in db.scalars(select(League).where(League.id.in_(league_ids))).all()
    } if league_ids else {}
    teams = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(assigned_team_ids))).all()
    } if assigned_team_ids else {}
    recipes = {
        recipe.id: recipe
        for recipe in db.scalars(select(BerthRecipe).where(BerthRecipe.id.in_(recipe_ids))).all()
    } if recipe_ids else {}

    from backend.sim.berth_backfill import chronological_berth_display

    display_teams, display_fills = chronological_berth_display(db, spots)
    extra_team_ids = {
        team.id
        for awarded in display_teams.values()
        for team in awarded
        if team.id not in teams
    }
    if extra_team_ids:
        teams.update(
            {
                team.id: team
                for team in db.scalars(select(Team).where(Team.id.in_(extra_team_ids))).all()
            }
        )

    from backend.qualifier_targets import inferred_source_league_id, series_display_name

    rows: list[dict] = []
    for spot in spots:
        # Clones may drop source_league_id while the source tournament still
        # points at the league. Resolve that inferred league before payload
        # serialization so the Source cell can render its logo (SIM-479).
        resolved_league = None
        inferred_league_id = inferred_source_league_id(db, spot)
        if inferred_league_id is not None:
            resolved_league = leagues.get(inferred_league_id)
            if resolved_league is None:
                resolved_league = db.get(League, inferred_league_id)
                if resolved_league is not None:
                    leagues[inferred_league_id] = resolved_league
        display_list = list(display_teams.get(spot.id) or []) if spot.id is not None else []
        if not display_list and spot.assigned_team_id is not None:
            one = teams.get(spot.assigned_team_id)
            display_list = [one] if one is not None else []
        elif not display_list:
            one = display_team_for_qualifier_spot(db, spot)
            display_list = [one] if one is not None else []
        assigned_list: list[Team] = []
        for display_team in display_list:
            teams.setdefault(display_team.id, display_team)
            assigned_list.append(teams.get(display_team.id, display_team))
        assigned_team = assigned_list[0] if assigned_list else None
        source_tournament = tournaments.get(spot.source_tournament_id) if spot.source_tournament_id else None
        target_tournament = tournaments.get(spot.target_tournament_id) if spot.target_tournament_id else None
        target_series_name = None
        if target_tournament is None:
            target_series_name = series_display_name(db, getattr(spot, "target_series_key", None))
            if target_series_name is None and source_tournament is not None:
                target_series_name = source_tournament.name
        rows.append(
            _qualifier_spot_dict(
                spot,
                source_tournament=source_tournament,
                target_tournament=target_tournament,
                league=resolved_league,
                assigned_team=assigned_team,
                assigned_teams=assigned_list,
                target_series_name=target_series_name,
                recipe=recipes.get(spot.recipe_id) if getattr(spot, "recipe_id", None) else None,
                fill_state=display_fills.get(spot.id) if spot.id is not None else None,
            )
        )
    return rows


def gac_spot_payload(db: Session, spot: QualifierSpot) -> dict:
    """Serialize a GAC qualifier spot (legacy alias wrapper)."""
    return qualifier_spot_payload(db, spot)

