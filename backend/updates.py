"""
FILE GUIDE — admin edits to teams, leagues, and players
=======================================================
What this file does:
    Applies user-submitted changes (from API PATCH requests) to teams, leagues,
    players, and player skill ratings. Validates input and recalculates overall
    ratings when skills change.

Who calls it:
    API routers under `backend/routers/` when an admin or editor updates entities.

Key concepts:
    - Payload: a dictionary of field names and new values from the HTTP request.
    - Partial update: only keys present in the payload are changed.
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.creation import apply_league_playoff_config, apply_relegation_rules_from_payload
from backend.enums import ScheduleConfigType
from backend.league_edit_guards import require_offseason
from backend.logo_utils import resolve_logo_path
from backend.standings_bar import normalize_standings_bar
from backend.models import (
    CurrentSeasonState,
    League,
    LeagueDivision,
    LeagueScheduleConfig,
    LeagueSubLeague,
    Nation,
    Player,
    PlayerSkills,
    RelegationRule,
    Team,
)
from backend.nation_quality import QUALITY_MAX, QUALITY_MIN, clamp_quality
from backend.rule_pack import (
    RulePackError,
    apply_pack_to_league,
    overlay_pack,
    pack_from_league,
    parse_rule_value,
    preset_pack,
    saved_presets_from_meta,
    stored_rule_value,
)
from backend.nation_ratings import nation_id_for_team
from backend.region_data import canonicalize_league_region
from backend.seed import compute_overall
from backend.sim.schedule import regenerate_league_schedule_for_season
from backend.team_scope import is_national_team

VALID_SCHEDULE_TYPES = {item.value for item in ScheduleConfigType}


# --- Section: Constants ---

MAIN_SKILL_FIELDS = ("contact", "power", "eye", "speed", "velocity", "control", "stuff", "stamina", "defense")
# SIM-296: range / arm / glove sit under defense. They do not enter the overall average.
FIELDING_SUBSKILL_FIELDS = ("field_range", "arm", "glove")
SKILL_FIELDS = MAIN_SKILL_FIELDS + FIELDING_SUBSKILL_FIELDS

STRUCTURE_OFFSEASON_ONLY = (
    "Structure and team placement can only be edited during the offseason. "
    "Mid-season allow-with-regenerate is not available — advance into offseason to change league structure."
)


# --- Section: Helpers ---

def _clean_text(value: object | None) -> str | None:
    """Strip whitespace from a text field; return None if empty."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_int(value: object | None) -> int | None:
    """Parse an optional integer field; blank/None stays None."""
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Schedule fields must be integers.") from exc


def _normalize_structure_payload(
    payload_subleagues: list,
    *,
    structure_fallback: str,
) -> list[dict]:
    """Normalize create-shaped subleagues into named rows with optional ids."""
    raw = payload_subleagues or [{"name": structure_fallback, "divisions": [{"name": structure_fallback}]}]
    normalized: list[dict] = []
    single_sub = len(raw) == 1
    for index, sub_payload in enumerate(raw):
        sub_name = _clean_text(sub_payload.get("name")) or (
            structure_fallback if single_sub else f"Subleague {index + 1}"
        )
        raw_divisions = sub_payload.get("divisions") or [{"name": structure_fallback}]
        single_div = len(raw_divisions) == 1
        divisions: list[dict] = []
        for div_index, div_payload in enumerate(raw_divisions):
            div_name = _clean_text(div_payload.get("name")) or (
                structure_fallback if single_div else f"Division {div_index + 1}"
            )
            divisions.append({"id": div_payload.get("id"), "name": div_name})
        if not divisions:
            divisions = [{"id": None, "name": structure_fallback}]
        normalized.append({"id": sub_payload.get("id"), "name": sub_name, "divisions": divisions})
    return normalized or [
        {"id": None, "name": structure_fallback, "divisions": [{"id": None, "name": structure_fallback}]}
    ]


def _apply_league_structure_and_placement(db: Session, league: League, payload: dict) -> None:
    """
    Sync subleagues/divisions and place teams (create-shaped payload). Offseason-only.

    Existing teams are reassigned by id; brand-new team rows without an id are created.
    Teams omitted from the payload keep prior placement unless their division is removed.
    """
    require_offseason(db, detail=STRUCTURE_OFFSEASON_ONLY)

    structure_fallback = str(
        _clean_text(payload.get("abbreviation")) or league.abbreviation or league.name or ""
    ).strip()

    existing_subs = list(
        db.scalars(select(LeagueSubLeague).where(LeagueSubLeague.league_id == league.id)).all()
    )
    existing_divs = list(
        db.scalars(select(LeagueDivision).where(LeagueDivision.league_id == league.id)).all()
    )
    sub_by_id = {sub.id: sub for sub in existing_subs}
    div_by_id = {div.id: div for div in existing_divs}

    if "subleagues" in payload:
        desired = _normalize_structure_payload(
            list(payload.get("subleagues") or []),
            structure_fallback=structure_fallback,
        )
    else:
        desired = []
        for sub in existing_subs:
            desired.append(
                {
                    "id": sub.id,
                    "name": sub.name,
                    "divisions": [
                        {"id": div.id, "name": div.name}
                        for div in existing_divs
                        if div.subleague_id == sub.id
                    ]
                    or [{"id": None, "name": structure_fallback}],
                }
            )
        if not desired:
            desired = [
                {
                    "id": None,
                    "name": structure_fallback,
                    "divisions": [{"id": None, "name": structure_fallback}],
                }
            ]

    for index, sub in enumerate(existing_subs):
        sub.name = f"__tmp_sub_{league.id}_{index}_{sub.id}"
    for index, div in enumerate(existing_divs):
        div.name = f"__tmp_div_{league.id}_{index}_{div.id}"
    db.flush()

    keep_sub_ids: set[int] = set()
    keep_div_ids: set[int] = set()
    division_lookup: dict[tuple[str, str], LeagueDivision] = {}

    for sub_spec in desired:
        sub_id = sub_spec.get("id")
        try:
            sub_id_int = int(sub_id) if sub_id is not None else None
        except (TypeError, ValueError):
            sub_id_int = None
        sub = sub_by_id.get(sub_id_int) if sub_id_int is not None else None
        if sub is None or sub.league_id != league.id:
            sub = LeagueSubLeague(league_id=league.id, name=sub_spec["name"])
            db.add(sub)
            db.flush()
        else:
            sub.name = sub_spec["name"]
        keep_sub_ids.add(sub.id)

        for div_spec in sub_spec["divisions"]:
            div_id = div_spec.get("id")
            try:
                div_id_int = int(div_id) if div_id is not None else None
            except (TypeError, ValueError):
                div_id_int = None
            division = div_by_id.get(div_id_int) if div_id_int is not None else None
            if division is None or division.league_id != league.id:
                division = LeagueDivision(
                    league_id=league.id,
                    subleague_id=sub.id,
                    name=div_spec["name"],
                )
                db.add(division)
                db.flush()
            else:
                division.name = div_spec["name"]
                division.subleague_id = sub.id
            keep_div_ids.add(division.id)
            division_lookup[(sub.name, division.name)] = division

    default_placement = next(iter(division_lookup), (structure_fallback, structure_fallback))
    default_division = division_lookup.get(default_placement) or next(iter(division_lookup.values()))

    league_teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
    team_by_id = {team.id: team for team in league_teams}

    for team in league_teams:
        if team.division_id is not None and team.division_id not in keep_div_ids:
            team.division_id = default_division.id
            team.subleague_id = default_division.subleague_id
        elif team.subleague_id is not None and team.subleague_id not in keep_sub_ids:
            team.division_id = default_division.id
            team.subleague_id = default_division.subleague_id

    doomed_div_ids = {div.id for div in existing_divs if div.id not in keep_div_ids}
    if doomed_div_ids:
        for rule in db.scalars(
            select(RelegationRule).where(
                (RelegationRule.from_division_id.in_(doomed_div_ids))
                | (RelegationRule.to_division_id.in_(doomed_div_ids))
            )
        ).all():
            if rule.from_division_id in doomed_div_ids:
                rule.from_division_id = None
            if rule.to_division_id in doomed_div_ids:
                rule.to_division_id = None
        db.flush()

    for div in existing_divs:
        if div.id not in keep_div_ids:
            db.delete(div)
    db.flush()
    for sub in existing_subs:
        if sub.id not in keep_sub_ids:
            db.delete(sub)
    db.flush()

    if "teams" not in payload:
        return

    for team_payload in list(payload.get("teams") or []):
        if not isinstance(team_payload, dict):
            continue
        team_id = team_payload.get("id")
        try:
            team_id_int = int(team_id) if team_id is not None else None
        except (TypeError, ValueError):
            team_id_int = None

        team_sub = _clean_text(team_payload.get("subleague")) or default_placement[0]
        team_div = _clean_text(team_payload.get("division")) or default_placement[1]
        division = division_lookup.get((team_sub, team_div)) or default_division

        if team_id_int is not None:
            team = team_by_id.get(team_id_int)
            if team is None or team.league_id != league.id:
                raise HTTPException(
                    status_code=400,
                    detail=f"Team {team_id_int} is not in this league.",
                )
            team.subleague_id = division.subleague_id
            team.division_id = division.id
            if "name" in team_payload:
                name = _clean_text(team_payload.get("name"))
                if name:
                    team.name = name
            if "nick_name" in team_payload:
                nick = _clean_text(team_payload.get("nick_name"))
                if nick:
                    team.nick_name = nick
            if "abbreviation" in team_payload:
                abbr = _clean_text(team_payload.get("abbreviation"))
                if abbr:
                    team.abbreviation = abbr.upper()
            if "country" in team_payload:
                country = _clean_text(team_payload.get("country"))
                if country:
                    team.country = country
            if "city" in team_payload:
                city = _clean_text(team_payload.get("city"))
                if city:
                    team.city = city
            if "logo_path" in team_payload:
                team.logo_path = _clean_text(team_payload.get("logo_path"))
            if "color_primary" in team_payload:
                team.color_primary = _clean_text(team_payload.get("color_primary"))
            if "color_secondary" in team_payload:
                team.color_secondary = _clean_text(team_payload.get("color_secondary"))
            continue

        name = _clean_text(team_payload.get("name"))
        nick = _clean_text(team_payload.get("nick_name"))
        abbr = _clean_text(team_payload.get("abbreviation"))
        country = _clean_text(team_payload.get("country"))
        if not (name and nick and abbr and country):
            raise HTTPException(
                status_code=400,
                detail="New teams need name, nickname, abbreviation, and country.",
            )
        team_logo, team_primary, team_secondary = resolve_logo_path("teams", name, nick)
        db.add(
            Team(
                name=name,
                nick_name=nick,
                abbreviation=abbr.upper(),
                league_id=league.id,
                subleague_id=division.subleague_id,
                division_id=division.id,
                country=country,
                city=_clean_text(team_payload.get("city")) or name,
                logo_path=_clean_text(team_payload.get("logo_path")) or team_logo,
                color_primary=_clean_text(team_payload.get("color_primary")) or team_primary,
                color_secondary=_clean_text(team_payload.get("color_secondary")) or team_secondary,
            )
        )
    # Session uses autoflush=False — flush so schedule rebuild sees new team rows.
    db.flush()


def _validate_schedule_payload(schedule: object) -> dict:
    """Normalize Create-League-shaped schedule config for PATCH updates."""
    if not isinstance(schedule, dict):
        raise HTTPException(status_code=400, detail="schedule must be an object.")

    config_type = _clean_text(schedule.get("config_type")) or ScheduleConfigType.TOTAL_GAMES.value
    if config_type not in VALID_SCHEDULE_TYPES:
        raise HTTPException(
            status_code=400,
            detail="schedule.config_type must be total_games or by_opponent_class.",
        )

    total_games = _optional_int(schedule.get("total_games"))
    games_vs_division = _optional_int(schedule.get("games_vs_division"))
    games_vs_same_subleague = _optional_int(schedule.get("games_vs_same_subleague"))
    games_vs_other_subleague = _optional_int(schedule.get("games_vs_other_subleague"))

    if config_type == ScheduleConfigType.TOTAL_GAMES.value:
        if total_games is None or total_games < 1:
            raise HTTPException(status_code=400, detail="Set a total game count of at least 1.")
        return {
            "config_type": config_type,
            "total_games": total_games,
            "games_vs_division": None,
            "games_vs_same_subleague": None,
            "games_vs_other_subleague": None,
        }

    if (
        games_vs_division is None
        or games_vs_same_subleague is None
        or games_vs_other_subleague is None
        or games_vs_division < 0
        or games_vs_same_subleague < 0
        or games_vs_other_subleague < 0
    ):
        raise HTTPException(
            status_code=400,
            detail="Opponent-class schedules need non-negative games vs division, same subleague, and other subleague.",
        )
    # Soft B (SIM-418): optional total_games is a season max; omitted → exact class counts.
    if total_games is not None and total_games < 1:
        raise HTTPException(
            status_code=400,
            detail="When set on opponent-class schedules, total_games must be at least 1.",
        )
    return {
        "config_type": config_type,
        "total_games": total_games,
        "games_vs_division": games_vs_division,
        "games_vs_same_subleague": games_vs_same_subleague,
        "games_vs_other_subleague": games_vs_other_subleague,
    }


def _schedule_values_equal(config: LeagueScheduleConfig | None, values: dict) -> bool:
    if config is None:
        return False
    return (
        config.config_type == values["config_type"]
        and config.total_games == values["total_games"]
        and config.games_vs_division == values["games_vs_division"]
        and config.games_vs_same_subleague == values["games_vs_same_subleague"]
        and config.games_vs_other_subleague == values["games_vs_other_subleague"]
    )


def _regenerate_league_current_schedule(db: Session, league: League) -> bool:
    """Rebuild current-season scheduled regulars for a league (keeps finals)."""
    state = db.get(CurrentSeasonState, 1)
    if state is None:
        return False
    team_count = int(db.scalar(select(func.count(Team.id)).where(Team.league_id == league.id)) or 0)
    if team_count < 2:
        return False
    config = db.scalar(select(LeagueScheduleConfig).where(LeagueScheduleConfig.league_id == league.id))
    if config is None:
        return False
    regenerate_league_schedule_for_season(db, league.id, int(state.season))
    return True


def _apply_schedule_config_update(
    db: Session,
    league: League,
    schedule_payload: object,
    *,
    regenerate: bool = True,
) -> bool:
    """
    Apply schedule config during offseason and optionally regenerate upcoming regular games.

    Returns True when the stored config changed. When ``regenerate`` is False, the caller
    is expected to rebuild after other membership changes (e.g. new teams) land.
    """
    require_offseason(
        db,
        detail=(
            "Schedule configuration can only be edited during the offseason. "
            "Mid-season regenerate is not allowed."
        ),
    )
    values = _validate_schedule_payload(schedule_payload)
    config = db.scalar(select(LeagueScheduleConfig).where(LeagueScheduleConfig.league_id == league.id))
    unchanged = _schedule_values_equal(config, values)
    if config is None:
        config = LeagueScheduleConfig(league_id=league.id, **values)
        db.add(config)
    else:
        config.config_type = values["config_type"]
        config.total_games = values["total_games"]
        config.games_vs_division = values["games_vs_division"]
        config.games_vs_same_subleague = values["games_vs_same_subleague"]
        config.games_vs_other_subleague = values["games_vs_other_subleague"]

    if unchanged:
        return False

    db.flush()
    if regenerate:
        _regenerate_league_current_schedule(db, league)
    return True


# --- Section: Team and league updates ---

def _apply_team_division_placement(db: Session, team: Team, payload: dict) -> None:
    """
    Apply division_id from team PATCH (SIM-30).

    Placement changes are offseason-only (same policy as SIM-27). Subleague is
    derived from the division. Cross-league division ids are rejected.
    """
    raw = payload.get("division_id")
    if raw in (None, ""):
        new_division_id = None
    else:
        try:
            new_division_id = int(raw)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="division_id must be an integer.") from exc

    if new_division_id == team.division_id:
        return

    require_offseason(db, detail=STRUCTURE_OFFSEASON_ONLY)

    if new_division_id is None:
        team.division_id = None
        team.subleague_id = None
        return

    division = db.get(LeagueDivision, new_division_id)
    if division is None:
        raise HTTPException(status_code=400, detail="Division not found.")
    if team.league_id is None or division.league_id != team.league_id:
        raise HTTPException(
            status_code=400,
            detail="Division does not belong to this team's league.",
        )
    team.division_id = division.id
    team.subleague_id = division.subleague_id


def update_team_from_payload(db: Session, team_id: int, payload: dict) -> Team:
    """Apply allowed team field changes and save to the database."""
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="Team not found.")

    before_identity = {
        "name": team.name,
        "nick_name": team.nick_name,
        "abbreviation": team.abbreviation,
        "city": team.city,
        "country": team.country,
        "ballpark_id": team.ballpark_id,
        "home_venue_policy": getattr(team, "home_venue_policy", None) or "own",
    }

    league_changed = False
    if "name" in payload:
        name = _clean_text(payload["name"])
        if not name:
            raise HTTPException(status_code=400, detail="Team name is required.")
        team.name = name
    if "nick_name" in payload:
        team.nick_name = _clean_text(payload["nick_name"]) or team.name
    if "abbreviation" in payload:
        abbr = _clean_text(payload["abbreviation"])
        if not abbr:
            raise HTTPException(status_code=400, detail="Abbreviation is required.")
        team.abbreviation = abbr.upper()
    if "country" in payload:
        country = _clean_text(payload["country"])
        if country:
            team.country = country
            # City may arrive in the same PATCH; rebind after both fields are applied below.
            if "city" not in payload and "home_venue_policy" not in payload and "cities" not in payload:
                from backend.team_ballpark import relocate_team_ballpark

                relocate_team_ballpark(db, team)
    venues_configured = False
    if "home_venue_policy" in payload or "cities" in payload:
        from backend.team_ballpark import cities_from_payload, configure_team_home_venues, normalize_home_venue_policy

        policy = normalize_home_venue_policy(
            payload.get("home_venue_policy"),
            default=getattr(team, "home_venue_policy", None) or "own",
        )
        cities = cities_from_payload(payload)
        explicit_parks = bool(payload.get("ballpark_ids")) or "ballpark_id" in payload
        configure_team_home_venues(
            db,
            team,
            policy=policy,
            cities=cities,
            bind_parks=not explicit_parks,
        )
        venues_configured = True
    if "city" in payload and not venues_configured:
        city = _clean_text(payload["city"])
        if city:
            from backend.team_ballpark import cities_from_payload, configure_team_home_venues

            explicit_parks = bool(payload.get("ballpark_ids")) or "ballpark_id" in payload
            configure_team_home_venues(
                db,
                team,
                policy="own",
                cities=cities_from_payload({"city": city}),
                bind_parks=not explicit_parks,
            )
    if payload.get("ballpark_ids"):
        from backend.team_ballpark import apply_explicit_ballpark_ids

        apply_explicit_ballpark_ids(db, team, payload["ballpark_ids"])
    elif "ballpark_id" in payload:
        from backend.models import Ballpark
        from backend.team_ballpark import assign_team_ballparks

        ballpark_id = payload["ballpark_id"]
        if ballpark_id is None:
            assign_team_ballparks(db, team, [])
        else:
            park = db.get(Ballpark, int(ballpark_id))
            if park is None:
                raise HTTPException(status_code=400, detail="Ballpark not found.")
            assign_team_ballparks(db, team, [park])
    if "league_id" in payload:
        league_id = payload["league_id"]
        if league_id is not None:
            league = db.get(League, league_id)
            if league is None:
                raise HTTPException(status_code=400, detail="League not found.")
        if league_id != team.league_id:
            league_changed = True
        team.league_id = league_id
    if "logo_path" in payload:
        team.logo_path = _clean_text(payload["logo_path"])
    if "color_primary" in payload:
        team.color_primary = _clean_text(payload["color_primary"])
    if "color_secondary" in payload:
        team.color_secondary = _clean_text(payload["color_secondary"])
    if "standings_bar" in payload:
        team.standings_bar = normalize_standings_bar(payload.get("standings_bar"))
    if "baseball_quality" in payload and payload["baseball_quality"] is not None:
        if not is_national_team(team):
            raise HTTPException(status_code=400, detail="Baseball quality can only be set on national teams.")
        quality = int(payload["baseball_quality"])
        if quality < QUALITY_MIN or quality > QUALITY_MAX:
            raise HTTPException(
                status_code=400,
                detail=f"Baseball quality must be between {QUALITY_MIN} and {QUALITY_MAX}.",
            )
        nation_id = nation_id_for_team(db, team)
        if nation_id is None:
            raise HTTPException(status_code=400, detail="Could not resolve nation for this team.")
        nation = db.get(Nation, nation_id)
        if nation is None:
            raise HTTPException(status_code=400, detail="Nation not found for this team.")
        nation.baseball_quality = clamp_quality(quality)
    if "ai_update_bq" in payload and payload["ai_update_bq"] is not None:
        if not is_national_team(team):
            raise HTTPException(status_code=400, detail="Let AI update BQ can only be set on national teams.")
        nation_id = nation_id_for_team(db, team)
        if nation_id is None:
            raise HTTPException(status_code=400, detail="Could not resolve nation for this team.")
        nation = db.get(Nation, nation_id)
        if nation is None:
            raise HTTPException(status_code=400, detail="Nation not found for this team.")
        nation.ai_update_bq = bool(payload["ai_update_bq"])

    if "parent_team_id" in payload:
        from backend.sim.ownership import set_parent_team

        raw_parent = payload.get("parent_team_id")
        parent_id = None if raw_parent in (None, "") else int(raw_parent)
        try:
            set_parent_team(db, team.id, parent_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    if "division_id" in payload:
        _apply_team_division_placement(db, team, payload)
    elif league_changed and team.division_id is not None:
        # League affiliation changed without an explicit placement — drop orphan division.
        division = db.get(LeagueDivision, team.division_id)
        if division is None or division.league_id != team.league_id:
            team.division_id = None
            team.subleague_id = None

    from backend.franchise_events import maybe_log_relocation_from_team_patch

    maybe_log_relocation_from_team_patch(db, team, before=before_identity)

    db.commit()
    db.refresh(team)
    return team


_EXPLICIT_RULE_KEYS = (
    "uses_dh",
    "pitchers_hit",
    "regulation_innings",
    "extra_inning_ghost_runner",
    "ghost_runner_from_inning",
    "ghost_steps",
    "mercy_rule_enabled",
    "mercy_rule_after_inning",
    "mercy_rule_run_diff",
    "mercy_walkoff",
    "mercy_steps",
    "tie_after_inning",
    "tied_game_result",
    "roster_limit_mode",
    "active_roster_min",
    "active_roster_max",
    "active_pitchers_min",
    "active_pitchers_max",
    "active_hitters_min",
    "active_hitters_max",
    "reserve_roster_max",
    "constant_ballpark",
    "league_ballpark_id",
    "balls_for_walk",
    "strikes_for_strikeout",
    "max_pitches_per_game",
    "min_batters_faced",
    "pitcher_reentry",
    "lose_dh_when_starter_leaves",
    "drop_third_strike",
    "defense_shape",
)


def _apply_explicit_rule_fields(league: League, payload: dict) -> None:
    """Per-field rule edits win over a preset or nested pack already applied."""
    for key in _EXPLICIT_RULE_KEYS:
        if key not in payload or payload[key] is None:
            continue
        try:
            setattr(league, key, stored_rule_value(key, parse_rule_value(key, payload[key])))
        except RulePackError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


def _apply_league_rule_pack_payload(db: Session, league: League, payload: dict) -> None:
    """Apply a preset or nested rule_pack before per-field overrides."""
    from backend.models import WorldMeta

    pack = None
    saved = saved_presets_from_meta(db.get(WorldMeta, 1))
    if payload.get("rule_pack_preset"):
        try:
            pack = preset_pack(str(payload["rule_pack_preset"]), saved=saved)
        except RulePackError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    raw = payload.get("rule_pack")
    if isinstance(raw, dict) and raw:
        base = pack if pack is not None else pack_from_league(league)
        try:
            pack = overlay_pack(base, raw)
        except RulePackError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if pack is not None:
        apply_pack_to_league(league, pack)


def update_league_from_payload(db: Session, league_id: int, payload: dict) -> League:
    """Apply allowed league field changes and save to the database."""
    league = db.get(League, league_id)
    if league is None:
        raise HTTPException(status_code=404, detail="League not found.")

    if "name" in payload:
        name = _clean_text(payload["name"])
        if not name:
            raise HTTPException(status_code=400, detail="League name is required.")
        league.name = name
    if "abbreviation" in payload:
        abbr = _clean_text(payload["abbreviation"])
        if not abbr:
            raise HTTPException(status_code=400, detail="Abbreviation is required.")
        league.abbreviation = abbr.upper()
    if "region" in payload:
        raw_region = _clean_text(payload["region"])
        if raw_region:
            canonical = canonicalize_league_region(raw_region, db=db)
            if canonical is None:
                raise HTTPException(
                    status_code=400,
                    detail="Region must be a world-map region, custom region, or nation name.",
                )
            league.region = canonical
    if "type" in payload:
        league.type = _clean_text(payload["type"]) or league.type
    if "level" in payload and payload["level"] is not None:
        # Unused display column. Keep accepting old payloads as text so
        # None / Top / 1 all persist instead of failing an int() cast.
        league.level = str(payload["level"])
    # SIM-293: preset or rule_pack writes the shared pack, then explicit keys below win.
    _apply_league_rule_pack_payload(db, league, payload)
    _apply_explicit_rule_fields(league, payload)
    if "logo_path" in payload:
        league.logo_path = _clean_text(payload["logo_path"])
    if "color_primary" in payload:
        league.color_primary = _clean_text(payload["color_primary"])
    if "color_secondary" in payload:
        league.color_secondary = _clean_text(payload["color_secondary"])
    if "prestige" in payload and payload["prestige"] is not None:
        prestige = int(payload["prestige"])
        if prestige < 1 or prestige > 10:
            raise HTTPException(status_code=400, detail="Prestige must be between 1 and 10.")
        league.prestige = prestige

    if "relegation_rules" in payload:
        try:
            apply_relegation_rules_from_payload(
                db,
                league,
                list(payload.get("relegation_rules") or []),
                replace_existing=True,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    structure_touched = "subleagues" in payload or "teams" in payload
    if "schedule" in payload:
        # Defer regenerate when structure/teams also change so new clubs are included.
        _apply_schedule_config_update(
            db,
            league,
            payload.get("schedule"),
            regenerate=not structure_touched,
        )

    if structure_touched:
        _apply_league_structure_and_placement(db, league, payload)
        # Always rebuild when membership/structure is edited — schedule config may be unchanged.
        _regenerate_league_current_schedule(db, league)

    if "playoff" in payload:
        require_offseason(
            db,
            detail=(
                "Playoff configuration can only be edited during the offseason. "
                "Mid-season or mid-postseason regenerate is not allowed."
            ),
        )
        playoff = payload.get("playoff")
        if playoff is None:
            playoff = {"enabled": False}
        if not isinstance(playoff, dict):
            raise HTTPException(status_code=400, detail="playoff must be an object.")
        try:
            apply_league_playoff_config(db, league, playoff)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    db.commit()
    db.refresh(league)
    return league


def update_nation_from_payload(db: Session, nation_id: int, payload: dict) -> Nation:
    """Apply allowed nation field changes (quality, abbreviation, etc.)."""
    nation = db.get(Nation, nation_id)
    if nation is None:
        raise HTTPException(status_code=404, detail="Nation not found.")

    if "baseball_quality" in payload and payload["baseball_quality"] is not None:
        quality = int(payload["baseball_quality"])
        if quality < QUALITY_MIN or quality > QUALITY_MAX:
            raise HTTPException(
                status_code=400,
                detail=f"Baseball quality must be between {QUALITY_MIN} and {QUALITY_MAX}.",
            )
        nation.baseball_quality = clamp_quality(quality)
    if "ai_update_bq" in payload and payload["ai_update_bq"] is not None:
        nation.ai_update_bq = bool(payload["ai_update_bq"])
    if "abbreviation" in payload:
        abbr = _clean_text(payload["abbreviation"])
        if abbr:
            nation.abbreviation = abbr.upper()
    if "name" in payload:
        name = _clean_text(payload["name"])
        if name:
            nation.name = name

    db.commit()
    db.refresh(nation)
    return nation


# --- Section: Player updates ---

def update_player_from_payload(db: Session, player_id: int, payload: dict) -> Player:
    """Apply allowed player biographical and roster field changes."""
    player = db.get(Player, player_id)
    if player is None:
        raise HTTPException(status_code=404, detail="Player not found.")

    if "name" in payload:
        name = _clean_text(payload["name"])
        if not name:
            raise HTTPException(status_code=400, detail="Player name is required.")
        player.name = name
    if "team_id" in payload:
        team_id = payload["team_id"]
        if team_id is not None:
            team = db.get(Team, team_id)
            if team is None:
                raise HTTPException(status_code=400, detail="Team not found.")
        player.team_id = team_id
    if "position" in payload:
        position = _clean_text(payload["position"])
        if position:
            player.position = position.upper()
    if "age" in payload and payload["age"] is not None:
        from backend.sim.career_curve import MAX_PLAYER_AGE, MIN_PLAYER_AGE

        age = int(payload["age"])
        if age < MIN_PLAYER_AGE or age > MAX_PLAYER_AGE:
            raise HTTPException(
                status_code=400,
                detail=f"Age must be between {MIN_PLAYER_AGE} and {MAX_PLAYER_AGE}.",
            )
        player.age = age
    if "bats" in payload:
        bats = _clean_text(payload["bats"])
        if bats:
            player.bats = bats.upper()
    if "throws" in payload:
        throws = _clean_text(payload["throws"])
        if throws:
            player.throws = throws.upper()
    if "is_active" in payload:
        player.is_active = bool(payload["is_active"])
    if "retired_season" in payload:
        retired = payload["retired_season"]
        player.retired_season = int(retired) if retired not in (None, "") else None
    if "retirement_postponed_until_season" in payload:
        postponed = payload["retirement_postponed_until_season"]
        player.retirement_postponed_until_season = (
            int(postponed) if postponed not in (None, "") else None
        )
    if "is_two_way" in payload:
        player.is_two_way = bool(payload["is_two_way"])

    db.commit()
    db.refresh(player)
    return player


def _skill_max_pot(player: Player) -> int:
    """Ceiling for editable skill ratings (1 … max_pot), matching seed/dev caps."""
    return max(20, min(99, getattr(player, "max_pot", None) or 80))


def update_player_skills_from_payload(db: Session, player_id: int, payload: dict) -> PlayerSkills:
    """Update one season's skill ratings and recompute the overall rating."""
    player = db.get(Player, player_id)
    if player is None:
        raise HTTPException(status_code=404, detail="Player not found.")

    if "season" not in payload or payload["season"] is None:
        raise HTTPException(status_code=400, detail="Season is required.")

    try:
        season = int(payload["season"])
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Season must be an integer.") from exc

    skills = db.scalar(
        select(PlayerSkills).where(PlayerSkills.player_id == player_id, PlayerSkills.season == season)
    )
    if skills is None:
        raise HTTPException(status_code=404, detail="Skills for season not found.")

    max_pot = _skill_max_pot(player)
    for field in SKILL_FIELDS:
        if field not in payload:
            continue
        value = payload[field]
        if value is None or value == "":
            if field == "defense":
                raise HTTPException(
                    status_code=400,
                    detail=f"defense must be an integer between 1 and {max_pot}.",
                )
            setattr(skills, field, None)
            continue
        try:
            parsed = int(value)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=400,
                detail=f"{field} must be an integer between 1 and {max_pot}.",
            ) from exc
        if parsed < 1 or parsed > max_pot:
            raise HTTPException(
                status_code=400,
                detail=f"{field} must be between 1 and {max_pot} (player max potential).",
            )
        setattr(skills, field, parsed)

    skill_values = {field: getattr(skills, field) for field in MAIN_SKILL_FIELDS}
    skills.overall = compute_overall(skill_values)

    db.commit()
    db.refresh(skills)
    return skills
