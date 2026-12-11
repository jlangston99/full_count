from __future__ import annotations

"""
FILE GUIDE — initial database population
========================================
What this file does:
    Creates the game world on first run: nations, leagues, teams, players,
    schedules, tournaments, and the season calendar. Also repairs inconsistent
    data after code updates.

Who calls it:
    main.py calls ensure_seeded() at startup. Benchmarks call seed_database().
    On-demand repair: Settings → Repair save / scripts/repair_save.py / POST /api/world/repair
    (SIM-459). Dev tools may also call repair_database() or reset_database().

Key concepts:
    - Seeding: filling an empty database with starter content.
    - Lock file: prevents two processes from seeding at the same time.
    - CURRENT_SEASON: the year the sim starts (2000).
"""

import os
import random
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import date
from pathlib import Path
from statistics import mean
from typing import Any

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import close_all_sessions
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.database import Base, SessionLocal
import backend.database as database
from backend.logo_utils import resolve_logo_path
from backend.models import (

    CurrentSeasonState,
    League,
    LeagueDivision,
    LeagueScheduleConfig,
    LeagueSubLeague,
    Nation,
    Player,
    PlayerSeasonStats,
    PlayerSkills,
    RelegationRule,
    SeasonCalendar,
    SimulationResult,
    Team,
    Tournament,
)
from backend.names_parser import OOTPNameGenerator, get_name_generator
from backend.nation_gdp import resolve_gdp_per_capita
from backend.nation_quality import max_pot_for_nation
from backend.birthplaces import assign_player_birthplace
from backend.second_nations import assign_birth_city_secondary_nation, assign_nationalities
from backend.sim.free_agent_preferences import fork_rng, generate_preferences
from backend.ballpark_seed_data import seed_ballparks
from backend.seed_data import LEAGUE_SPECS, RELEGATION_RULES
from backend.skill_draw import scaled_skill_draw
from backend.prestige import resolve_league_prestige_default
from backend.region_data import NATION_NAME_ALIASES, league_region_for_nation_name
from backend.postseason_seed import (
    create_tournaments_from_specs,
    ensure_gac_tournament,
    repair_league_playoff_tournaments,
)
from backend.team_records import cleanup_orphan_team_season_history, recalculate_team_records_from_games
from backend.sim.schedule import generate_league_schedule
from backend.sim.league_calendar import sync_league_phase_end_day


CURRENT_SEASON = 2000
EPOCH_DATE = date(2000, 1, 1)
CURRENT_DATE = EPOCH_DATE
PHASE_WINDOWS = [
    ("offseason", 1, 1, "pending"),
    ("intl_phase_i", 1, 1, "pending"),
    ("intl_phase_ii", 1, 1, "pending"),
    ("intl_phase_iii", 1, 1, "pending"),
    ("preseason_phase_i", 1, 1, "pending"),
    ("preseason_phase_ii", 1, 1, "pending"),
    ("preseason_phase_iii", 1, 1, "pending"),
    ("league", 1, 1, "pending"),
    ("postseason_i", 1, 31, "pending"),
    ("postseason_ii", 1, 31, "pending"),
    ("gac", 1, 31, "pending"),
]
ROSTER_POSITIONS = ["C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "DH", "SP", "SP", "SP", "SP", "SP", "RP", "RP", "RP", "CL"]


# --- Section: Skill and score helpers ---

def clamp(value: int | float, low: int, high: int) -> int:
    """Clamp a number to an integer range (used for skill ratings)."""
    return max(low, min(high, int(round(value))))


def compute_overall(skill_map: dict[str, int | None]) -> int:
    """Average all non-null skill values into a single overall rating."""
    values = [value for value in skill_map.values() if value is not None]
    return clamp(mean(values), 1, 99) if values else 40


def build_scoreline(total_runs: int, rng: random.Random, innings: int = 9) -> list[int]:
    """Distribute total runs randomly across innings for a fake scoreline."""
    scores = [0] * innings
    for _ in range(total_runs):
        scores[rng.randrange(innings)] += 1
    return scores


# --- Section: World creation ---

def _nation_from_profile(generator: OOTPNameGenerator, profile) -> Nation:
    """Build a Nation ORM row from a geography name-generator profile."""
    primary_etid = profile.primary_etid or (profile.ethnicity_weights[0][0] if profile.ethnicity_weights else None)
    return Nation(
        etid=primary_etid,
        name=profile.name,
        abbreviation=profile.abbreviation,
        continent=profile.continent,
        region=profile.region_code,
        # Product intent: everyone starts Non-existent; BQ is earned via auto-adjust (SIM-19).
        baseball_quality=0,
        ai_update_bq=True,
        bq_score=0.0,
        population=profile.population,
        gdp_per_capita=resolve_gdp_per_capita(
            abbreviation=profile.abbreviation,
            continent=profile.continent,
        ),
        ethnicity_name=generator.ethnicity_names.get(primary_etid) if primary_etid is not None else None,
    )


def create_nations(db: Session, generator: OOTPNameGenerator) -> dict[str, Nation]:
    """Insert Nation rows from geography/name data; return lookup by nation name."""
    nation_lookup: dict[str, Nation] = {}
    for profile in sorted(generator.nations.values(), key=lambda item: item.name):
        nation = _nation_from_profile(generator, profile)
        db.add(nation)
        nation_lookup[profile.name] = nation
    db.flush()
    return nation_lookup


def _remove_stale_nation(db: Session, nation: Nation) -> None:
    """Drop a Nation no longer in geography, clearing dependent FKs first."""
    from sqlalchemy import delete

    from backend.models import (
        CustomRegionNation,
        NationRating,
        NationSeasonSummary,
        NationalTeamAppearance,
        Tournament,
        TransactionLog,
    )

    nation_id = nation.id
    nation_name = nation.name

    rating = db.get(NationRating, nation_id)
    if rating is not None:
        db.delete(rating)

    db.execute(delete(NationSeasonSummary).where(NationSeasonSummary.nation_id == nation_id))
    db.execute(delete(NationalTeamAppearance).where(NationalTeamAppearance.nation_id == nation_id))

    for player in db.scalars(select(Player).where(Player.nation_id == nation_id)).all():
        player.nation_id = None
    for player in db.scalars(select(Player).where(Player.secondary_nation_id == nation_id)).all():
        player.secondary_nation_id = None
    for player in db.scalars(select(Player).where(Player.nt_locked_nation_id == nation_id)).all():
        player.nt_locked_nation_id = None
    for player in db.scalars(select(Player).where(Player.nt_duty_nation_id == nation_id)).all():
        player.nt_duty_nation_id = None
        player.nt_duty_tournament_id = None
        player.nt_duty_status = None

    for row in db.scalars(select(TransactionLog).where(TransactionLog.nation_id == nation_id)).all():
        row.nation_id = None
    for tournament in db.scalars(select(Tournament).where(Tournament.host_nation_id == nation_id)).all():
        tournament.host_nation_id = None

    for membership in db.scalars(
        select(CustomRegionNation).where(CustomRegionNation.nation_name == nation_name)
    ).all():
        db.delete(membership)

    try:
        from backend.global_regions_store import remove_nation_from_all_regions

        remove_nation_from_all_regions(nation_name)
    except Exception:
        pass

    # Soft-clean entry_config nation_ids; leave national Team rows (may be in history).
    for tournament in db.scalars(select(Tournament)).all():
        config = tournament.entry_config
        if not isinstance(config, dict):
            continue
        updated = False
        if "nation_ids" in config and isinstance(config["nation_ids"], list):
            filtered = [nid for nid in config["nation_ids"] if nid != nation_id]
            if len(filtered) != len(config["nation_ids"]):
                config = {**config, "nation_ids": filtered}
                updated = True
        if "groups" in config and isinstance(config["groups"], list):
            new_groups = []
            for group in config["groups"]:
                if not isinstance(group, dict):
                    new_groups.append(group)
                    continue
                group_copy = dict(group)
                ids = group_copy.get("nation_ids")
                if isinstance(ids, list):
                    filtered = [nid for nid in ids if nid != nation_id]
                    if len(filtered) != len(ids):
                        group_copy["nation_ids"] = filtered
                        updated = True
                new_groups.append(group_copy)
            if updated:
                config = {**config, "groups": new_groups}
        if updated:
            from sqlalchemy.orm.attributes import flag_modified

            tournament.entry_config = config
            flag_modified(tournament, "entry_config")

    db.delete(nation)
    db.flush()


def _repair_all_nations_entry_configs(db: Session) -> bool:
    """Rebuild flat all-nations entry_config lists (e.g. Olympics) to match Nation table."""
    from sqlalchemy.orm.attributes import flag_modified

    from backend.postseason_seed import resolve_national_entry_config
    from backend.seed_data import all_nations_flat_entry_config

    nation_ids = list(db.scalars(select(Nation.id).order_by(Nation.id)).all())
    if not nation_ids:
        return False

    changed = False
    expected_flat = resolve_national_entry_config(db, all_nations_flat_entry_config())
    expected_ids = list(expected_flat.get("nation_ids") or [])

    for tournament in db.scalars(select(Tournament)).all():
        config = tournament.entry_config
        if not isinstance(config, dict):
            continue
        ids = config.get("nation_ids")
        if not isinstance(ids, list):
            continue
        # Heuristic: flat list that was meant to be every nation (Olympics / all_nations).
        if len(ids) < max(200, len(expected_ids) - 20):
            continue
        if list(ids) == expected_ids:
            continue
        tournament.entry_config = {"nation_ids": expected_ids}
        flag_modified(tournament, "entry_config")
        for stage in tournament.stages:
            cfg = dict(stage.config or {})
            if "team_count" in cfg and int(cfg.get("team_count") or 0) != len(expected_ids):
                cfg["team_count"] = len(expected_ids)
                stage.config = cfg
                flag_modified(stage, "config")
        changed = True
    return changed


def _rename_nation_row(db: Session, nation: Nation, new_name: str) -> None:
    """Rename a Nation in place and rewrite string references that used the old label."""
    from backend.models import CustomRegionNation

    old_name = nation.name
    if old_name == new_name:
        return

    nation.name = new_name

    for team in db.scalars(select(Team).where(or_(Team.name == old_name, Team.country == old_name))).all():
        if team.name == old_name:
            team.name = new_name
        if team.country == old_name:
            team.country = new_name

    for membership in db.scalars(
        select(CustomRegionNation).where(CustomRegionNation.nation_name == old_name)
    ).all():
        membership.nation_name = new_name

    try:
        from backend.global_regions_store import rename_nation_in_all_regions

        rename_nation_in_all_regions(old_name, new_name)
    except Exception:
        pass

    try:
        from backend.region_taxonomy import rename_nation_in_taxonomy

        rename_nation_in_taxonomy(old_name, new_name)
    except Exception:
        pass

    db.flush()


def _rename_aliased_nations(db: Session, by_name: dict[str, Nation], geo_names: set[str]) -> bool:
    """Apply NATION_NAME_ALIASES renames in place before add/drop so ids stay stable."""
    changed = False
    for alias, canonical in NATION_NAME_ALIASES.items():
        if canonical not in geo_names:
            continue
        if alias not in by_name:
            continue
        if canonical in by_name:
            continue
        nation = by_name.pop(alias)
        _rename_nation_row(db, nation, canonical)
        by_name[canonical] = nation
        changed = True
    return changed


def migrate_nations_to_geography(db: Session | None = None) -> bool:
    """Soft-migrate Nation rows to match current geography (add missing, drop stale).

    Always safe to call on activate/load. Returns True when the DB changed.
    """
    own_session = db is None
    if own_session:
        db = SessionLocal()
    try:
        generator = get_name_generator()
        generator.ensure_loaded()
        existing = list(db.scalars(select(Nation)).all())
        by_name = {nation.name: nation for nation in existing}
        geo_names = {profile.name for profile in generator.nations.values()}

        changed = _rename_aliased_nations(db, by_name, geo_names)

        for profile in sorted(generator.nations.values(), key=lambda item: item.name):
            if profile.name in by_name:
                continue
            nation = _nation_from_profile(generator, profile)
            db.add(nation)
            by_name[profile.name] = nation
            changed = True
        if changed:
            db.flush()

        for nation in list(by_name.values()):
            if nation.name in geo_names:
                continue
            _remove_stale_nation(db, nation)
            changed = True

        if _repair_all_nations_entry_configs(db):
            changed = True

        if changed:
            from backend.nation_ratings import ensure_all_nation_ratings
            from backend.club_power_ratings import ensure_all_club_power_ratings

            ensure_all_nation_ratings(db)
            ensure_all_club_power_ratings(db)
            if own_session:
                db.commit()
            else:
                db.flush()
        return changed
    finally:
        if own_session:
            db.close()


def create_league_world(db: Session) -> dict[str, dict]:
    """Create all leagues, divisions, teams, and schedule configs from seed_data."""
    lookup: dict[str, dict] = {}

    for spec in LEAGUE_SPECS:
        logo_path, primary, secondary = resolve_logo_path("leagues", spec["name"], spec["abbreviation"])
        league = League(
            name=spec["name"],
            abbreviation=spec["abbreviation"],
            region=spec["region"],
            type=spec["type"],
            level=spec["level"],
            prestige=spec.get(
                "prestige",
                resolve_league_prestige_default(spec["abbreviation"], spec["name"]),
            ),
            logo_path=logo_path,
            color_primary=primary,
            color_secondary=secondary,
            uses_dh=spec["uses_dh"],
            max_teams_per_division=spec["max_teams_per_division"],
        )
        db.add(league)
        db.flush()

        schedule = spec["schedule"]
        db.add(
            LeagueScheduleConfig(
                league_id=league.id,
                config_type=schedule["config_type"],
                total_games=schedule.get("total_games"),
                games_vs_division=schedule.get("games_vs_division"),
                games_vs_same_subleague=schedule.get("games_vs_same_subleague"),
                games_vs_other_subleague=schedule.get("games_vs_other_subleague"),
            )
        )

        subleague_lookup: dict[str, LeagueSubLeague] = {}
        division_lookup: dict[tuple[str, str], LeagueDivision] = {}
        # Blank subleague/division names fall back to the league abbreviation (Create League rule).
        structure_fallback = str(spec.get("abbreviation") or spec.get("name") or "").strip()

        for raw_subleague_name, divisions in spec["subleagues"].items():
            subleague_name = str(raw_subleague_name or "").strip() or structure_fallback
            if not subleague_name:
                continue
            subleague = LeagueSubLeague(league_id=league.id, name=subleague_name)
            db.add(subleague)
            db.flush()
            subleague_lookup[subleague_name] = subleague
            division_names = divisions if divisions else [structure_fallback]
            for raw_division_name in division_names:
                division_name = str(raw_division_name or "").strip() or structure_fallback
                if not division_name:
                    continue
                division = LeagueDivision(league_id=league.id, subleague_id=subleague.id, name=division_name)
                db.add(division)
                db.flush()
                division_lookup[(subleague_name, division_name)] = division

        teams: list[Team] = []
        for team_spec in spec["teams"]:
            if not team_spec.get("name") or not team_spec.get("abbreviation"):
                continue
            team_sub = str(team_spec.get("subleague") or "").strip() or structure_fallback
            team_div = str(team_spec.get("division") or "").strip() or structure_fallback
            division_key = (team_sub, team_div)
            if division_key not in division_lookup:
                continue
            team_logo, color_primary, color_secondary = resolve_logo_path("teams", team_spec["name"], team_spec["nick_name"])
            division = division_lookup[division_key]
            team = Team(
                name=team_spec["name"],
                nick_name=team_spec["nick_name"],
                abbreviation=team_spec["abbreviation"],
                league_id=league.id,
                subleague_id=division.subleague_id,
                division_id=division.id,
                country=team_spec["country"],
                city=team_spec.get("city") or team_spec["name"],
                logo_path=team_logo,
                color_primary=color_primary,
                color_secondary=color_secondary,
            )
            db.add(team)
            db.flush()
            teams.append(team)

        lookup[league.abbreviation] = {
            "league": league,
            "teams": teams,
            "divisions": division_lookup,
            "subleagues": subleague_lookup,
            "spec": spec,
        }

    db.flush()
    return lookup


def create_relegation_rules(db: Session, lookup: dict[str, dict]) -> None:
    """Insert promotion/relegation rules linking leagues and divisions."""
    for rule in RELEGATION_RULES:
        if rule["from_league"] not in lookup or rule["to_league"] not in lookup:
            continue
        source = lookup[rule["from_league"]]
        target = lookup[rule["to_league"]]
        league_scope = bool(rule.get("league_scope"))
        from_sub = str(rule.get("from_subleague") or "").strip()
        from_div = str(rule.get("from_division") or "").strip()
        if league_scope or not from_sub or not from_div:
            division = None
        else:
            division = source["divisions"].get((from_sub, from_div))

        target_division = None
        to_div = str(rule.get("to_division") or "").strip()
        to_sub = str(rule.get("to_subleague") or "").strip()
        if to_div:
            if to_sub:
                target_division = target["divisions"].get((to_sub, to_div))
            if target_division is None:
                matches = [
                    value
                    for (_, division_name), value in target["divisions"].items()
                    if division_name == to_div
                ]
                if len(matches) == 1:
                    target_division = matches[0]
        if target_division is None and len(target["divisions"]) == 1:
            target_division = next(iter(target["divisions"].values()))

        spots = int(rule["spots"])
        rule_type = str(rule["rule_type"])
        db.add(
            RelegationRule(
                from_league_id=source["league"].id,
                from_division_id=division.id if division else None,
                to_league_id=target["league"].id,
                to_division_id=target_division.id if target_division else None,
                spots=spots,
                rule_type=rule_type,
            )
        )
        # Optional standings-zone companion (does not move teams).
        if bool(rule.get("include_wildcard")) and rule_type in {"top_n", "bottom_n", "playoff"}:
            wildcard_spots = max(1, int(rule.get("wildcard_spots") or 1))
            db.add(
                RelegationRule(
                    from_league_id=source["league"].id,
                    from_division_id=division.id if division else None,
                    to_league_id=target["league"].id,
                    to_division_id=target_division.id if target_division else None,
                    spots=wildcard_spots,
                    rule_type="wildcard",
                )
            )


def random_hitter_skills(rng: random.Random, *, max_pot: int = 80) -> dict[str, int | None]:
    """Generate plausible batting skill ratings for a new position player."""
    skill_map = {
        "contact": scaled_skill_draw(rng, 52, 12, max_pot=max_pot),
        "power": scaled_skill_draw(rng, 48, 14, max_pot=max_pot),
        "eye": scaled_skill_draw(rng, 50, 12, max_pot=max_pot),
        "speed": scaled_skill_draw(rng, 49, 13, max_pot=max_pot),
        "defense": scaled_skill_draw(rng, 50, 11, max_pot=max_pot),
        "velocity": None,
        "control": None,
        "stuff": None,
        "stamina": None,
    }
    skill_map["overall"] = compute_overall(skill_map)
    from backend.sim.realism import draw_fielding_subskills

    skill_map.update(
        draw_fielding_subskills(
            rng,
            defense=int(skill_map["defense"] or 40),
            speed=skill_map["speed"],
            max_pot=max_pot,
        )
    )
    return skill_map


def random_pitcher_skills(position: str, rng: random.Random, *, max_pot: int = 80) -> dict[str, int | None]:
    """Generate plausible pitching skill ratings (starter vs reliever stamina differs)."""
    baseline = 56 if position == "SP" else 52
    stamina_mean = 60 if position == "SP" else 42
    skill_map = {
        "contact": None,
        "power": None,
        "eye": None,
        "speed": None,
        "velocity": scaled_skill_draw(rng, baseline, 12, max_pot=max_pot),
        "control": scaled_skill_draw(rng, 50, 11, max_pot=max_pot),
        "stuff": scaled_skill_draw(rng, baseline, 13, max_pot=max_pot),
        "stamina": scaled_skill_draw(rng, stamina_mean, 10, max_pot=max_pot),
        "defense": scaled_skill_draw(rng, 47, 9, max_pot=max_pot),
    }
    skill_map["overall"] = compute_overall(skill_map)
    from backend.sim.realism import draw_fielding_subskills

    skill_map.update(
        draw_fielding_subskills(
            rng,
            defense=int(skill_map["defense"] or 40),
            speed=None,
            max_pot=max_pot,
        )
    )
    return skill_map


def random_two_way_skills(position: str, rng: random.Random, *, max_pot: int = 80) -> dict[str, int | None]:
    """Generate dual batting + pitching ratings for a two-way player (SIM-231)."""
    from backend.two_way import merge_two_way_skills

    pitch_pos = position if position in {"SP", "RP", "CL"} else "SP"
    return merge_two_way_skills(
        random_hitter_skills(rng, max_pot=max_pot),
        random_pitcher_skills(pitch_pos, rng, max_pot=max_pot),
        compute_overall=compute_overall,
        max_pot=max_pot,
    )


def create_rosters(
    db: Session,
    generator: OOTPNameGenerator,
    lookup: dict[str, dict],
    nations: dict[str, Nation],
    rng: random.Random,
) -> tuple[dict[int, list[Player]], dict[int, dict[int, dict[str, int | float]]]]:
    """Generate full 18-man rosters with skills for every club team."""
    from backend.nation_quality import (
        club_team_rows_for_proximity,
        neighbor_qualities_by_region,
        nation_rows_for_proximity,
    )

    team_players: dict[int, list[Player]] = defaultdict(list)
    team_strengths: dict[int, dict[int, dict[str, int | float]]] = defaultdict(dict)

    nation_rows = nation_rows_for_proximity(
        nations.values(),
        league_region_for_name=league_region_for_nation_name,
    )
    all_teams = [team for entry in lookup.values() for team in entry["teams"]]
    neighbors_by_id = neighbor_qualities_by_region(
        nation_rows,
        teams=club_team_rows_for_proximity(all_teams),
    )

    for entry in lookup.values():
        league = entry["league"]
        for team in entry["teams"]:
            for slot_index, position in enumerate(ROSTER_POSITIONS):
                nation_profile = generator.choose_nation_for_league_region(league.region, rng=rng)
                nation_id, secondary_nation_id, name_profile, secondary_profile = assign_nationalities(
                    nation_profile, generator, nations, rng=rng
                )
                full_name, _ = generator.generate_name_for_nation(name_profile, rng=rng)
                age = clamp(rng.normalvariate(27, 5.5), 17, 38)
                debut_age = clamp(rng.normalvariate(21, 1.5), 17, min(age, 25))
                peak_age = clamp(rng.normalvariate(29, 2), max(26, age), 35)
                bats = "S" if position == "DH" and rng.random() < 0.12 else ("L" if rng.random() < 0.28 else "R")
                throws = "L" if position in {"SP", "RP", "CL"} and rng.random() < 0.22 else "R"
                nation_row = nations.get(nation_profile.name)
                player_max_pot = max_pot_for_nation(
                    stored_quality=nation_row.baseball_quality if nation_row else 0,
                    population=nation_row.population if nation_row else nation_profile.population,
                    gdp_per_capita=nation_row.gdp_per_capita if nation_row else 0,
                    neighbor_stored_qualities=neighbors_by_id.get(nation_row.id, []) if nation_row else [],
                )
                from backend.two_way import roll_two_way

                two_way = roll_two_way(rng)
                player = Player(
                    name=full_name,
                    team_id=team.id,
                    nation_id=nation_id,
                    secondary_nation_id=secondary_nation_id,
                    position=position,
                    age=age,
                    debut_age=debut_age,
                    peak_age=peak_age,
                    bats=bats,
                    throws=throws,
                    is_active=True,
                    retired_season=None,
                    is_two_way=two_way,
                    max_pot=player_max_pot,
                    birth_date=date(CURRENT_SEASON - int(age), 1, 1),
                    fa_preferences=generate_preferences(fork_rng(rng)).to_dict(),
                )
                assign_player_birthplace(
                    player,
                    birth_source_id=nation_profile.source_id,
                    heritage_source_id=secondary_profile.source_id if secondary_profile else None,
                    rng=rng,
                )
                assign_birth_city_secondary_nation(
                    player,
                    primary_source_id=nation_profile.source_id,
                    generator=generator,
                    nations_by_name=nations,
                    rng=rng,
                )
                db.add(player)
                db.flush()

                if two_way:
                    skills = random_two_way_skills(position, rng, max_pot=player_max_pot)
                elif position in {"SP", "RP", "CL"}:
                    skills = random_pitcher_skills(position, rng, max_pot=player_max_pot)
                else:
                    skills = random_hitter_skills(rng, max_pot=player_max_pot)
                from backend.sim.development import assign_development_profile

                assign_development_profile(player, skills)
                skill_row = PlayerSkills(player_id=player.id, season=CURRENT_SEASON, **skills)
                db.add(skill_row)
                db.add(PlayerSeasonStats(player_id=player.id, season=CURRENT_SEASON, team_id=team.id))
                team_players[team.id].append(player)
                team_strengths[team.id][player.id] = skills

    return team_players, team_strengths


def create_schedule_and_results(
    db: Session,
    lookup: dict[str, dict],
    rng: random.Random,
) -> None:
    """Generate the regular-season schedule for each league that has enough teams."""
    for entry in lookup.values():
        league = entry["league"]
        if len(entry["teams"]) < 2:
            continue
        generate_league_schedule(db, league.id, CURRENT_SEASON, EPOCH_DATE, rng)


def create_calendar(db: Session) -> None:
    """Create season calendar rows and the singleton current-season state."""
    _add_season_calendar_rows(db, CURRENT_SEASON)

    db.add(
        CurrentSeasonState(
            id=1,
            season=CURRENT_SEASON,
            current_phase="offseason",
            phase_day=1,
            season_progress_day=0,
            current_bracket_round=None,
            paused_for_review=False,
            current_date=CURRENT_DATE,
        )
    )
    db.flush()
    offseason_row = db.scalar(
        select(SeasonCalendar).where(
            and_(SeasonCalendar.season == CURRENT_SEASON, SeasonCalendar.phase == "offseason")
        )
    )
    if offseason_row is not None:
        offseason_row.status = "in_progress"


def _add_season_calendar_rows(
    db: Session,
    season: int,
    *,
    league_status: str | None = None,
) -> None:
    """Insert default phase windows for a season if they do not already exist."""
    for phase, start_day, end_day, status in PHASE_WINDOWS:
        existing = db.scalar(
            select(SeasonCalendar).where(
                and_(SeasonCalendar.season == season, SeasonCalendar.phase == phase)
            )
        )
        if existing is not None:
            continue
        phase_status = league_status if phase == "league" and league_status is not None else status
        db.add(
            SeasonCalendar(
                season=season,
                phase=phase,
                status=phase_status,
                start_day=start_day,
                end_day=end_day,
                start_date=None,
                end_date=None,
            )
        )


def prepare_new_season(db: Session, season: int, rng: random.Random | None = None) -> None:
    """Create calendar rows, league schedules, and recurring tournaments for a new season year."""
    rng = rng or random.Random()
    start_date = date(season, 1, 1)

    _add_season_calendar_rows(db, season)

    for league in db.scalars(select(League)).all():
        team_count = db.scalar(select(func.count(Team.id)).where(Team.league_id == league.id))
        if team_count and team_count >= 2:
            generate_league_schedule(db, league.id, season, start_date, rng)

    sync_league_phase_end_day(db, season)
    ensure_gac_tournament(db, start_season=season)
    from backend.wbl import sync_wbl_ladder

    # SIM-318: no Big XII conferences while the world flag is off.
    sync_wbl_ladder(db, start_season=season)


def create_tournaments(db: Session, lookup: dict[str, dict]) -> None:
    """Create international and postseason tournaments from seed specs."""
    create_tournaments_from_specs(db, lookup, start_season=CURRENT_SEASON)

    db.add(
        SimulationResult(
            season=CURRENT_SEASON,
            result_type="offseason",
            headline="Seeded start-of-season world state",
            payload={
                "phase": "offseason",
                "phase_day": 1,
                "display_day": "Day 1, 2000",
                "day": 1,
                "year": CURRENT_SEASON,
                "message": (
                    "WWF commissioner start: nations only (World Cup recreation deferred). "
                    "Create leagues, teams, and tournaments as the world earns them."
                    if not LEAGUE_SPECS
                    else "The seeded universe begins at offseason day 1."
                ),
            },
        )
    )


# --- Section: Seed locking ---

def _seed_lock_path() -> str:
    """Filesystem path for the seed lock file beside the database."""
    active_path = database.get_active_db_path()
    if active_path is not None:
        return str(active_path.with_suffix(active_path.suffix + ".seed.lock"))
    settings = get_settings()
    url = database.get_active_database_url()
    if url.startswith("sqlite:///"):
        db_path = url.removeprefix("sqlite:///")
        if db_path and db_path != ":memory:":
            return str(Path(db_path).with_suffix(".seed.lock"))
    return str(settings.data_dir / ".seed.lock")


def _is_seeded() -> bool:
    """Return True when current season state exists (database was seeded)."""
    with SessionLocal() as db:
        return db.get(CurrentSeasonState, 1) is not None


def _wait_for_seed_lock_release(timeout_seconds: float = 60.0) -> None:
    """Block until another process finishes seeding or the lock is removed."""
    deadline = time.monotonic() + timeout_seconds
    lock_path = _seed_lock_path()
    while time.monotonic() < deadline:
        if not os.path.exists(lock_path):
            return
        if _is_seeded():
            return
        time.sleep(0.5)
    raise RuntimeError("Timed out waiting for database seed to finish.")


def _acquire_seed_lock(timeout_seconds: float = 60.0) -> bool:
    """Try to create the seed lock; return False if another process already seeded."""
    deadline = time.monotonic() + timeout_seconds
    lock_path = _seed_lock_path()
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    while time.monotonic() < deadline:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            return True
        except FileExistsError:
            _wait_for_seed_lock_release(deadline - time.monotonic())
            if _is_seeded():
                return False
    raise RuntimeError("Timed out acquiring database seed lock.")


def _release_seed_lock() -> None:
    """Remove the seed lock file when seeding completes."""
    try:
        os.remove(_seed_lock_path())
    except FileNotFoundError:
        pass


def repair_team_divisions_from_seed(db: Session) -> bool:
    """Re-attach division assignments for seeded teams that lost division_id."""
    changed = False
    specs_by_abbr = {spec["abbreviation"]: spec for spec in LEAGUE_SPECS}

    for league in db.scalars(select(League)).all():
        spec = specs_by_abbr.get(league.abbreviation)
        if spec is None:
            continue

        division_lookup: dict[tuple[str, str], LeagueDivision] = {}
        for subleague in db.scalars(select(LeagueSubLeague).where(LeagueSubLeague.league_id == league.id)):
            for division in db.scalars(
                select(LeagueDivision).where(LeagueDivision.subleague_id == subleague.id)
            ):
                division_lookup[(subleague.name, division.name)] = division

        teams_by_key = {
            (team.name, team.nick_name): team
            for team in db.scalars(select(Team).where(Team.league_id == league.id))
        }

        for team_spec in spec["teams"]:
            team = teams_by_key.get((team_spec["name"], team_spec["nick_name"]))
            if team is None:
                continue
            division = division_lookup.get((team_spec["subleague"], team_spec["division"]))
            if division is None:
                continue
            if team.division_id != division.id or team.subleague_id != division.subleague_id:
                team.division_id = division.id
                team.subleague_id = division.subleague_id
                changed = True
            seed_city = team_spec.get("city") or team_spec["name"]
            if team.city != seed_city:
                team.city = seed_city
                changed = True

    return changed


def repair_placeholder_player_names(db: Session) -> bool:
    """Rename players stuck with placeholder names like 'Alex USA'.

    The name generator used to emit 'Alex <Nation>' when it could not resolve an
    ethnicity (notably USA, whose ethnicity id is 0 and was treated as missing).
    Regenerate a real name for any player still carrying that placeholder.
    """
    generator = get_name_generator()
    generator.ensure_loaded()
    placeholder_to_nation = {
        f"Alex {profile.name.replace(' ', '')}": profile for profile in generator.nations.values()
    }
    changed = False
    for player in db.scalars(select(Player).where(Player.name.like("Alex %"))):
        profile = placeholder_to_nation.get(player.name)
        if profile is None:
            continue
        rng = random.Random(player.id)
        player.name, _ = generator.generate_name_for_nation(profile, rng=rng)
        changed = True
    if changed:
        db.commit()
    return changed


CLUB_REGION_NATIONALITY_REGEN_FLAG = "sim16_club_region_nationality_regen"


def _ensure_schema_flags_table(db: Session) -> None:
    db.execute(text("CREATE TABLE IF NOT EXISTS schema_flags (name VARCHAR(120) PRIMARY KEY)"))


def _schema_flag_set(db: Session, name: str) -> bool:
    _ensure_schema_flags_table(db)
    return (
        db.execute(text("SELECT 1 FROM schema_flags WHERE name = :name"), {"name": name}).first()
        is not None
    )


def _mark_schema_flag(db: Session, name: str) -> None:
    _ensure_schema_flags_table(db)
    db.execute(text("INSERT OR IGNORE INTO schema_flags (name) VALUES (:name)"), {"name": name})


def mark_club_region_nationality_regen_done(db: Session) -> None:
    """Skip one-shot regen on worlds that already used region-pool club seeding."""
    _mark_schema_flag(db, CLUB_REGION_NATIONALITY_REGEN_FLAG)


def regen_club_player_nationalities_from_league_region(db: Session) -> bool:
    """One-shot: re-roll club players' nationality + name from the league region pool.

    National-team players (no club team / no league) are left untouched. Runs at most
    once per world via ``schema_flags``. Fresh seeds should call
    ``mark_club_region_nationality_regen_done`` instead so they are not rewritten.
    """
    from backend.nation_quality import (
        club_team_rows_for_proximity,
        neighbor_qualities_by_region,
        nation_rows_for_proximity,
    )
    from backend.region_data import league_region_for_nation_name

    if _schema_flag_set(db, CLUB_REGION_NATIONALITY_REGEN_FLAG):
        return False

    generator = get_name_generator()
    generator.ensure_loaded()
    nations_by_name = {row.name: row for row in db.scalars(select(Nation)).all()}
    nation_rows = nation_rows_for_proximity(
        nations_by_name.values(),
        league_region_for_name=league_region_for_nation_name,
    )
    club_team_rows = db.scalars(select(Team).where(Team.league_id.is_not(None))).all()
    club_teams = {team.id: team for team in club_team_rows}
    neighbors_by_id = neighbor_qualities_by_region(
        nation_rows,
        teams=club_team_rows_for_proximity(club_team_rows),
    )
    leagues = {league.id: league for league in db.scalars(select(League)).all()}
    if not club_teams:
        mark_club_region_nationality_regen_done(db)
        return False

    updated = 0
    for player in db.scalars(select(Player).where(Player.team_id.in_(list(club_teams.keys())))):
        team = club_teams.get(player.team_id)
        if team is None or team.league_id is None:
            continue
        league = leagues.get(team.league_id)
        region = league.region if league is not None else "WORLD"
        rng = random.Random(player.id * 997 + (team.league_id or 0))
        nation_profile = generator.choose_nation_for_league_region(region, rng=rng)
        nation_id, secondary_nation_id, name_profile, secondary_profile = assign_nationalities(
            nation_profile, generator, nations_by_name, rng=rng
        )
        name, _ = generator.generate_name_for_nation(name_profile, rng=rng)
        nation = nations_by_name.get(nation_profile.name)
        player.name = name
        player.nation_id = nation_id
        player.secondary_nation_id = secondary_nation_id
        player.nt_locked_nation_id = None
        player.nt_lock_season = None
        player.nt_duty_nation_id = None
        player.nt_duty_tournament_id = None
        player.nt_duty_status = None
        player.nt_appearances.clear()
        assign_player_birthplace(
            player,
            birth_source_id=nation_profile.source_id,
            heritage_source_id=secondary_profile.source_id if secondary_profile else None,
            rng=rng,
        )
        assign_birth_city_secondary_nation(
            player,
            primary_source_id=nation_profile.source_id,
            generator=generator,
            nations_by_name=nations_by_name,
            rng=rng,
        )
        player.max_pot = max_pot_for_nation(
            stored_quality=nation.baseball_quality if nation else 0,
            population=nation.population if nation else nation_profile.population,
            gdp_per_capita=getattr(nation, "gdp_per_capita", 0) if nation else 0,
            neighbor_stored_qualities=neighbors_by_id.get(nation.id, []) if nation else [],
        )
        updated += 1

    mark_club_region_nationality_regen_done(db)
    return updated > 0


class RepairCancelled(Exception):
    """Raised when an on-demand repair stops between steps (SIM-459)."""


# Approximate step count for UI progress (checkpoints below).
_REPAIR_PROGRESS_TOTAL = 28


def repair_database(
    db: Session | None = None,
    *,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> bool:
    """Apply one-time migrations/repairs for existing databases (legacy rows, missing schedules).

    Optional ``on_progress`` / ``should_cancel`` support intentional operator repair
    (Settings / CLI). API bootstrap must not call this with the heavy default —
    use ``ensure_seeded(run_repair=False)`` on boot instead.
    """
    own_session = db is None
    if own_session:
        db = SessionLocal()
    step_index = 0

    def _checkpoint(label: str) -> None:
        nonlocal step_index
        if should_cancel is not None and should_cancel():
            raise RepairCancelled(label)
        step_index += 1
        if on_progress is not None:
            total = _REPAIR_PROGRESS_TOTAL
            pct = min(99, int(100 * step_index / total))
            on_progress(
                {
                    "step": label,
                    "index": step_index,
                    "total": total,
                    "pct": pct,
                }
            )

    try:
        changed = False
        _checkpoint("Nation geography")
        if migrate_nations_to_geography(db):
            changed = True
        _checkpoint("Team divisions")
        if repair_team_divisions_from_seed(db):
            changed = True
        from backend.sim.schedule import repair_unscheduled_league_teams

        _checkpoint("League schedules")
        if repair_unscheduled_league_teams(db):
            changed = True
        from backend.national_branding import refresh_all_national_team_branding

        _checkpoint("National branding")
        if refresh_all_national_team_branding(db):
            changed = True
        _checkpoint("Season history cleanup")
        if cleanup_orphan_team_season_history(db):
            changed = True
        _checkpoint("Team records")
        if recalculate_team_records_from_games(db):
            changed = True
        _checkpoint("League playoff tournaments")
        if repair_league_playoff_tournaments(db):
            changed = True
        from backend.tournament_recurrence import repair_postseason_i_yearly_recurrence

        _checkpoint("Postseason recurrence")
        if repair_postseason_i_yearly_recurrence(db):
            changed = True
        from backend.sim.postseason_entries import repair_unstarted_league_playoff_entries

        _checkpoint("Playoff entries")
        if repair_unstarted_league_playoff_entries(db):
            changed = True
        from backend.sim.tournament_engine import repair_club_postseason_series_configs

        _checkpoint("Club postseason series")
        if repair_club_postseason_series_configs(db):
            changed = True
        _checkpoint("Placeholder player names")
        if repair_placeholder_player_names(db):
            changed = True
        _checkpoint("Player nationalities")
        if regen_club_player_nationalities_from_league_region(db):
            changed = True
        from backend.birthplaces import backfill_missing_birthplaces

        _checkpoint("Birthplaces")
        if not _schema_flag_set(db, "sim297_birthplaces"):
            if backfill_missing_birthplaces(db):
                changed = True
            _mark_schema_flag(db, "sim297_birthplaces")
            changed = True
        _checkpoint("Youth amateur pools")
        if not _schema_flag_set(db, "sim229_youth_pool"):
            # Existing saves: ages 15–20 so draft and U18/U21 have a pool.
            # Tests set OOTP_SKIP_YOUTH_POOL and only mark the flag.
            from backend.sim.youth_players import backfill_amateur_pools, youth_pool_enabled

            if youth_pool_enabled():
                state = db.get(CurrentSeasonState, 1)
                pool_season = int(state.season) if state is not None else None
                if pool_season is not None:
                    backfill_amateur_pools(db, pool_season, random.Random(229))
                    changed = True
            _mark_schema_flag(db, "sim229_youth_pool")
            changed = True
        from backend.sim.tournament_engine import repair_league_at_large_qualifier_spots

        _checkpoint("At-large qualifier spots")
        if repair_league_at_large_qualifier_spots(db):
            changed = True
            db.commit()
        from backend.sim.berth_backfill import repair_chronological_berth_assignments

        _checkpoint("Chronological berths")
        if repair_chronological_berth_assignments(db):
            changed = True
            db.commit()
        # SIM-391: Super Test GAC recipe matrix (idempotent; no-op on other worlds).
        from backend.super_test_gac import ensure_super_test_gac_matrix

        _checkpoint("Super Test GAC matrix")
        if ensure_super_test_gac_matrix(db):
            changed = True
            db.commit()
        from backend.postseason_seed import repair_duplicate_qualifier_spots

        _checkpoint("Duplicate qualifier spots")
        if repair_duplicate_qualifier_spots(db):
            changed = True
            db.commit()
        from backend.postseason_seed import (
            repair_big_ten_final_config,
            repair_euro_bracket_config,
            repair_middle_america_cup_bracket_config,
            repair_missing_group_tiebreaker_games,
            repair_multi_elim_reseed_config,
            repair_pil_wildcard_structure,
            repair_regional_cup_bracket_configs,
            repair_test_tournament_artifacts,
            repair_world_cup_bracket_config,
        )

        _checkpoint("Tournament bracket configs")
        if repair_test_tournament_artifacts(db):
            changed = True
        if repair_world_cup_bracket_config(db):
            changed = True
        if repair_regional_cup_bracket_configs(db):
            changed = True
        if repair_middle_america_cup_bracket_config(db):
            changed = True
        if repair_pil_wildcard_structure(db):
            changed = True
        if repair_big_ten_final_config(db):
            changed = True
        if repair_euro_bracket_config(db):
            changed = True
        if repair_multi_elim_reseed_config(db):
            changed = True
        if repair_missing_group_tiebreaker_games(db):
            changed = True
        _checkpoint("GAC tournament")
        if ensure_gac_tournament(db):
            changed = True
        from backend.creation import repair_u18_abbreviation_to_wwf
        from backend.wbl import repair_wbl_abbreviations_to_xii, sync_wbl_ladder

        # SIM-350: rename before ladder ensure so lookups hit XII-* / WWF.
        _checkpoint("Abbreviations and Big XII ladder")
        if repair_wbl_abbreviations_to_xii(db):
            changed = True
        if repair_u18_abbreviation_to_wwf(db):
            changed = True
        from backend.creation import repair_missing_tournament_abbreviations

        # SIM-449: fill empty cup abbrs (World Cup → WC, etc.) before directory UI.
        if repair_missing_tournament_abbreviations(db):
            changed = True
        # SIM-318: repair must not recreate the ladder while it is off and absent.
        if sync_wbl_ladder(db):
            changed = True
        from backend.sim.season_schedule import repair_wwf_league_playoff_gac_order

        _checkpoint("WWF playoff GAC order")
        if repair_wwf_league_playoff_gac_order(db):
            changed = True
        from backend.sim.league_calendar import sync_league_phase_end_days

        _checkpoint("League phase end days")
        if sync_league_phase_end_days(db):
            changed = True
        from backend.models import ClubPowerRating, NationRating
        from backend.nation_ratings import ensure_all_nation_ratings, rebuild_all_nation_ratings
        from backend.club_power_ratings import (
            ensure_all_club_power_ratings,
            rebuild_all_club_power_ratings,
        )

        _checkpoint("Nation and club ratings")
        ensure_all_nation_ratings(db)
        ensure_all_club_power_ratings(db)
        has_played = db.scalar(
            select(NationRating.nation_id).where(NationRating.games_played > 0).limit(1)
        )
        if has_played is None:
            rebuild_all_nation_ratings(db)
            changed = True
        club_played = db.scalar(
            select(ClubPowerRating.team_id).where(ClubPowerRating.games_played > 0).limit(1)
        )
        if club_played is None:
            rebuild_all_club_power_ratings(db)
            changed = True
        from backend.sim.tournament_engine import repair_pending_tournament_pool_games
        from backend.creation import repair_gac_abbreviation

        _checkpoint("Pending pools and GAC abbr")
        if repair_pending_tournament_pool_games(db):
            changed = True
        if repair_gac_abbreviation(db):
            changed = True
        # Re-run after GAC abbr repair in case a non-GAC U18 row was added mid-pass.
        if repair_u18_abbreviation_to_wwf(db):
            changed = True
        from backend.sim.tournament_engine import (
            repair_best_of_series_group_advancement,
            repair_stuck_bracket_stages,
        )

        _checkpoint("Bracket stage repairs")
        if repair_best_of_series_group_advancement(db):
            changed = True
        if repair_stuck_bracket_stages(db):
            changed = True
        from backend.sim.calendar import repair_tournament_phase_day
        from backend.creation import delete_tournament

        _checkpoint("Legacy World Club Cup cleanup")
        for tournament in db.scalars(
            select(Tournament).where(
                or_(Tournament.name == "World Club Cup", Tournament.abbreviation == "WCC")
            )
        ).all():
            delete_tournament(db, tournament.id)
            changed = True
        _checkpoint("Tournament phase day")
        if repair_tournament_phase_day(db):
            changed = True
        _checkpoint("Ballparks and hosts")
        seed_ballparks(db)
        from backend.team_ballpark import bind_club_team_ballparks

        if bind_club_team_ballparks(db):
            changed = True
        from backend.tournament_hosts import HOME_BALLPARK_TOURNAMENT_ABBRS, TOURNAMENT_HOST_CONFIG

        for abbr, host_config in TOURNAMENT_HOST_CONFIG.items():
            tournament = db.scalar(select(Tournament).where(Tournament.abbreviation == abbr))
            if tournament is None:
                continue
            if tournament.host_cities != host_config.get("host_cities"):
                tournament.host_cities = host_config.get("host_cities")
                changed = True
            if tournament.host_city_rotation != host_config.get("host_city_rotation"):
                tournament.host_city_rotation = host_config.get("host_city_rotation")
                changed = True
            if abbr in {"WC", "WBC"} and tournament.host_recurrence is None:
                tournament.host_recurrence = "advance"
                changed = True

        for tournament in db.scalars(select(Tournament)).all():
            if tournament.abbreviation in HOME_BALLPARK_TOURNAMENT_ABBRS and tournament.host_cities:
                tournament.host_cities = None
                tournament.host_city_rotation = None
                changed = True
        if changed and own_session:
            db.commit()
        elif changed:
            db.flush()
        if on_progress is not None:
            on_progress(
                {
                    "step": "Done",
                    "index": _REPAIR_PROGRESS_TOTAL,
                    "total": _REPAIR_PROGRESS_TOTAL,
                    "pct": 100,
                }
            )
        return changed
    finally:
        if own_session:
            db.close()


# --- Section: Public seed API ---


def _repair_team_ballpark_on_load() -> None:
    """Ensure teams.ballpark_id schema + park seed/bind on every world load.

    Mid-session activate skips heavy repair_database(); this keeps SIM-242
    columns/bindings current without that full pass. Unbound clubs keep
    NULL ballpark_id and the engine uses neutral 100 factors.
    """
    try:
        from sqlalchemy import inspect

        from backend.database import _migrate_team_ballpark_binding, engine

        table_names = set(inspect(engine).get_table_names())
        _migrate_team_ballpark_binding(table_names)
    except Exception:
        pass
    try:
        with SessionLocal() as db:
            seed_ballparks(db)
            from backend.team_ballpark import bind_club_team_ballparks

            bind_club_team_ballparks(db)
            db.commit()
    except Exception:
        pass


def ensure_seeded(*, run_repair: bool = True) -> None:
    """Seed on first startup; optionally run repair migrations on existing saves.

    ``activate_sim`` / API bootstrap pass ``run_repair=False`` by default so large
    saves do not hang uvicorn startup. Callers that need full ``repair_database``
    must opt in (or set ``OOTP_BOOT_REPAIR=1`` for bootstrap only).
    """
    already_seeded = False
    for attempt in range(10):
        try:
            already_seeded = _is_seeded()
            break
        except OperationalError:
            time.sleep(0.25 * (attempt + 1))
    else:
        raise RuntimeError("Database is unavailable during startup seed check.")

    if not already_seeded:
        seed_database()
        if not _is_seeded():
            raise RuntimeError("Database seed did not initialize current season state.")
        return

    # Nation geography sync runs even when mid-session activate skips heavy repair.
    migrate_nations_to_geography()
    # Plain: SIM-242 — always ensure park rows + club bindings on world load
    # (schema column is added in init_db; this backfills when parks exist).
    _repair_team_ballpark_on_load()
    # SIM-408: STPC Final Four repair must run on mid-session activate too —
    # waiting_for_entries soft-locks when ghost-complete cups stay unrepaired.
    try:
        from backend.super_test_gac import ensure_super_test_gac_matrix

        with SessionLocal() as _db:
            if ensure_super_test_gac_matrix(_db):
                _db.commit()
    except Exception:
        pass
    if run_repair:
        repair_database()


def seed_database(*, force: bool = False) -> None:
    """Build a fresh game world (or repair if already seeded and force is False)."""
    if _is_seeded() and not force:
        repair_database()
        return

    if not _acquire_seed_lock(timeout_seconds=120.0 if force else 60.0):
        if force:
            raise RuntimeError("Timed out acquiring database seed lock for reset.")
        return

    rng = random.Random(112358)
    generator = get_name_generator()

    try:
        if _is_seeded() and not force:
            return

        close_all_sessions()
        database.engine.dispose()
        # Reset schema in place to avoid file delete failures on Windows when another
        # process has a read handle open to the SQLite file.
        try:
            if database.get_active_database_url().startswith("sqlite"):
                # FK pragma is per-connection; disable on the same connection used for DROP.
                with database.engine.begin() as conn:
                    conn.execute(text("PRAGMA foreign_keys=OFF"))
                    Base.metadata.drop_all(bind=conn)
                    conn.execute(text("PRAGMA foreign_keys=ON"))
            else:
                Base.metadata.drop_all(bind=database.engine)
        except OperationalError:
            Base.metadata.drop_all(bind=database.engine)
        Base.metadata.create_all(bind=database.engine)
        from backend.database import _ensure_schema_upgrades

        _ensure_schema_upgrades()

        with SessionLocal() as db:
            nations = create_nations(db, generator)
            lookup = create_league_world(db)
            seed_ballparks(db)
            from backend.team_ballpark import bind_club_team_ballparks

            bind_club_team_ballparks(db)
            create_relegation_rules(db, lookup)
            _, team_strengths = create_rosters(db, generator, lookup, nations, rng)
            # Seed already uses the region pool; mark one-shot regen complete.
            mark_club_region_nationality_regen_done(db)
            from backend.sim.youth_players import backfill_amateur_pools, youth_pool_enabled

            if youth_pool_enabled():
                backfill_amateur_pools(db, CURRENT_SEASON, rng)
            _mark_schema_flag(db, "sim229_youth_pool")
            create_schedule_and_results(db, lookup, rng)
            create_calendar(db)
            sync_league_phase_end_day(db, CURRENT_SEASON)
            create_tournaments(db, lookup)
            db.commit()
    finally:
        _release_seed_lock()
        database.engine.dispose()


def reset_database(*, seed_profile: str | None = None) -> None:
    """Drop and re-seed the world from scratch (season 2000, offseason day 1)."""
    if seed_profile:
        from backend.seed_data import temporary_seed_profile

        with temporary_seed_profile(seed_profile):
            seed_database(force=True)
    else:
        seed_database(force=True)


if __name__ == "__main__":
    import sys

    if "--repair" in sys.argv:
        repair_database()
        print("Database repairs applied.")
    else:
        seed_database()
        print("Database seeded.")

