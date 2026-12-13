# =============================================================================
# FILE GUIDE — backend/sim/youth_players.py
# =============================================================================
# What this file does:
#   Creates and lists amateur players (SIM-229). Each offseason adds an age-15
#   class per nation. Existing saves get a one-time ages 15–20 backfill.
#
# In plain English:
#   Young players exist before they join a pro club. They are 15 at intake,
#   unsigned, and not on a roster. Ages 15–18 barely develop. There is no U15
#   tournament — the youngest international youth event is U18.
# =============================================================================

from __future__ import annotations

import os
import random

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models import Nation, Player, PlayerSkills
from backend.names_parser import get_name_generator
from backend.nation_quality import max_pot_for_nation
from backend.birthplaces import assign_player_birthplace, format_birthplace
from backend.second_nations import assign_birth_city_secondary_nation, assign_nationalities
from backend.sim.career_curve import (
    MAX_PLAYER_AGE,
    MIN_PLAYER_AGE,
    PRE_DRAFT_MAX_AGE,
    amateur_backfill_skill_bonus,
    amateurs_per_age_year,
    age_as_of_offseason,
    birth_date_for_season_age,
    youth_event_max_age,
    youth_events_for_age,
)
from backend.sim.development import (
    TARGET_ROSTER_SHAPE,
    assign_development_profile,
    clamp,
    compute_overall,
)
from backend.sim.free_agent_preferences import fork_rng, generate_preferences
from backend.skill_draw import scaled_skill_draw

# Lower than a pro debut (mean 40, hard cap 65). Age-15 ratings sit in the
# slow window, so they should not already look like big-league rookies.
AMATEUR_SKILL_MEAN = 28.0
AMATEUR_SKILL_SIGMA = 6.0
AMATEUR_HARD_CAP = 45

_FLUSH_EVERY = 250


def youth_pool_enabled() -> bool:
    """False when automated tests set OOTP_SKIP_YOUTH_POOL (full nations are huge)."""
    flag = os.environ.get("OOTP_SKIP_YOUTH_POOL", "").strip().lower()
    return flag not in {"1", "true", "yes"}


def amateur_skill_row(
    position: str,
    rng: random.Random,
    *,
    max_pot: int,
    age: int,
    two_way: bool = False,
) -> dict[str, int | None]:
    """
    Starting ratings for an amateur.

    Means sit below the pro debut generator. Ages 15–18 get no progress bonus.
    A one-time 19–20 backfill gets a small bonus for the growth years already
    behind them. Nothing here is a U15 season.
    """

    def draw(mean: float, sigma: float) -> int:
        return scaled_skill_draw(
            rng,
            mean,
            sigma,
            max_pot=max_pot,
            hard_cap=AMATEUR_HARD_CAP,
        )

    bonus = amateur_backfill_skill_bonus(age)

    def bumped(value: int) -> int:
        ceiling = min(max_pot, AMATEUR_HARD_CAP)
        return clamp(value + bonus, 20, ceiling)

    if position in {"SP", "RP", "CL"}:
        skill_row: dict[str, int | None] = {
            "contact": None,
            "power": None,
            "eye": None,
            "speed": None,
            "velocity": bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "control": bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "stuff": bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "stamina": bumped(draw(32 if position == "SP" else 26, AMATEUR_SKILL_SIGMA)),
            "defense": bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
        }
    else:
        skill_row = {
            "contact": bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "power": bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "eye": bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "speed": bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "velocity": None,
            "control": None,
            "stuff": None,
            "stamina": None,
            "defense": bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
        }
    if two_way:
        from backend.two_way import merge_two_way_skills

        pitch_pos = position if position in {"SP", "RP", "CL"} else "SP"
        hitter = {
            "contact": skill_row["contact"] or bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "power": skill_row["power"] or bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "eye": skill_row["eye"] or bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "speed": skill_row["speed"] or bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "defense": skill_row["defense"],
            "velocity": None,
            "control": None,
            "stuff": None,
            "stamina": None,
        }
        pitcher = {
            "contact": None,
            "power": None,
            "eye": None,
            "speed": None,
            "velocity": skill_row["velocity"] or bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "control": skill_row["control"] or bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "stuff": skill_row["stuff"] or bumped(draw(AMATEUR_SKILL_MEAN, AMATEUR_SKILL_SIGMA)),
            "stamina": skill_row["stamina"]
            or bumped(draw(32 if pitch_pos == "SP" else 26, AMATEUR_SKILL_SIGMA)),
            "defense": skill_row["defense"],
        }
        skill_row = merge_two_way_skills(hitter, pitcher, compute_overall=compute_overall, max_pot=max_pot)
    else:
        skill_row["overall"] = compute_overall(skill_row, max_pot=max_pot)
    from backend.sim.realism import draw_fielding_subskills

    subs = draw_fielding_subskills(
        rng,
        defense=int(skill_row.get("defense") or 28),
        speed=skill_row.get("speed"),
        max_pot=max_pot,
        hard_cap=AMATEUR_HARD_CAP,
    )
    skill_row.update({key: bumped(value) for key, value in subs.items()})
    return skill_row


def _active_amateur_count(db: Session, nation_id: int, age: int) -> int:
    total = db.scalar(
        select(func.count(Player.id)).where(
            Player.player_status == "amateur",
            Player.is_active.is_(True),
            Player.nation_id == nation_id,
            Player.age == age,
        )
    )
    return int(total or 0)


def _persist_amateur_chunk(db: Session, chunk: list[tuple[Player, dict]], season: int) -> None:
    """Insert a batch of amateurs and their skill rows in two flushes."""
    if not chunk:
        return
    for player, _skills in chunk:
        db.add(player)
    db.flush()
    for player, skills in chunk:
        assign_development_profile(player, skills)
        db.add(PlayerSkills(player_id=player.id, season=season, **skills))
    db.flush()


def _add_amateurs_for_nation(
    db: Session,
    nation: Nation,
    *,
    age: int,
    count: int,
    season: int,
    rng: random.Random,
    generator,
    nations_by_name: dict[str, Nation],
    neighbors: list[int],
) -> int:
    """Create ``count`` amateurs of one age in one nation. Never younger than 15."""
    if count <= 0:
        return 0
    if age < MIN_PLAYER_AGE or age > MAX_PLAYER_AGE:
        raise ValueError(f"Refusing to create amateurs at age {age}.")
    profile = generator.nations.get(nation.name)
    if profile is None:
        return 0
    created = 0
    roster = TARGET_ROSTER_SHAPE
    chunk: list[tuple[Player, dict]] = []
    from backend.two_way import roll_two_way

    player_max_pot = max_pot_for_nation(
        stored_quality=nation.baseball_quality or 0,
        population=nation.population or profile.population,
        gdp_per_capita=getattr(nation, "gdp_per_capita", 0) or 0,
        neighbor_stored_qualities=neighbors,
    )
    for index in range(count):
        nation_id, secondary_nation_id, name_profile, secondary_profile = assign_nationalities(
            profile, generator, nations_by_name, rng=rng
        )
        # Birth nation stays this country's row even if the name profile is heritage.
        if nation_id is None:
            nation_id = nation.id
        name, _ = generator.generate_name_for_nation(name_profile, rng=rng)
        position = roster[index % len(roster)]
        two_way = roll_two_way(rng)
        peak_age = clamp(rng.normalvariate(29, 2), 26, 35)
        bats = "S" if position == "DH" and rng.random() < 0.12 else ("L" if rng.random() < 0.28 else "R")
        throws = "L" if position in {"SP", "RP", "CL"} and rng.random() < 0.22 else "R"
        player = Player(
            name=name,
            team_id=None,
            nation_id=nation_id,
            secondary_nation_id=secondary_nation_id,
            position=position,
            age=age,
            debut_age=MIN_PLAYER_AGE,
            peak_age=peak_age,
            bats=bats,
            throws=throws,
            is_active=True,
            retired_season=None,
            is_two_way=two_way,
            max_pot=player_max_pot,
            player_status="amateur",
            birth_date=birth_date_for_season_age(age, season),
            fa_preferences=generate_preferences(fork_rng(rng)).to_dict(),
        )
        assign_player_birthplace(
            player,
            birth_source_id=profile.source_id,
            heritage_source_id=secondary_profile.source_id if secondary_profile else None,
            rng=rng,
        )
        assign_birth_city_secondary_nation(
            player,
            primary_source_id=profile.source_id,
            generator=generator,
            nations_by_name=nations_by_name,
            rng=rng,
        )
        chunk.append(
            (
                player,
                amateur_skill_row(
                    position, rng, max_pot=player_max_pot, age=age, two_way=two_way
                ),
            )
        )
        created += 1
        if len(chunk) >= _FLUSH_EVERY:
            _persist_amateur_chunk(db, chunk, season)
            chunk.clear()
    _persist_amateur_chunk(db, chunk, season)
    return created


def _neighbor_lookup(db: Session) -> dict[int, list[int]]:
    from backend.models import Team
    from backend.nation_quality import (
        club_team_rows_for_proximity,
        nation_rows_for_proximity,
        neighbor_qualities_by_region,
    )
    from backend.region_data import league_region_for_nation_name

    nations = db.scalars(select(Nation)).all()
    club_teams = db.scalars(select(Team).where(Team.league_id.is_not(None))).all()
    rows = nation_rows_for_proximity(nations, league_region_for_name=league_region_for_nation_name)
    raw = neighbor_qualities_by_region(rows, teams=club_team_rows_for_proximity(club_teams))
    return {int(key): value for key, value in raw.items()}


def run_youth_intake(db: Session, season: int, rng: random.Random | None = None) -> dict:
    """
    Add this year's age-15 amateur class for every nation.

    Called in the offseason after players age and before club roster fill.
    Safe to call twice: a nation that already has its age-15 target is skipped.
    Does not create anyone younger than 15, and does not create a U15 event.
    """
    rng = rng or random.Random()
    generator = get_name_generator()
    generator.ensure_loaded()
    nations_by_name = {row.name: row for row in db.scalars(select(Nation).order_by(Nation.id)).all()}
    neighbors = _neighbor_lookup(db)
    created = 0
    for nation in nations_by_name.values():
        target = amateurs_per_age_year(
            population=nation.population or 0,
            baseball_quality=nation.baseball_quality or 0,
        )
        have = _active_amateur_count(db, nation.id, MIN_PLAYER_AGE)
        created += _add_amateurs_for_nation(
            db,
            nation,
            age=MIN_PLAYER_AGE,
            count=max(0, target - have),
            season=season,
            rng=rng,
            generator=generator,
            nations_by_name=nations_by_name,
            neighbors=neighbors.get(nation.id, []),
        )
    db.flush()
    return {
        "season": int(season),
        "created": created,
        "age": MIN_PLAYER_AGE,
        "skipped": False,
    }


def backfill_amateur_pools(db: Session, season: int, rng: random.Random | None = None) -> dict:
    """
    One-time pool for ages 15 through 20. There is no draft.

    Fills only the missing count at each age, so a second call is a no-op
    once every nation is at its target. Age-15 players are in the directory;
    they are not a U15 national-team event.
    """
    rng = rng or random.Random()
    generator = get_name_generator()
    generator.ensure_loaded()
    nations_by_name = {row.name: row for row in db.scalars(select(Nation).order_by(Nation.id)).all()}
    neighbors = _neighbor_lookup(db)
    created = 0
    for nation in nations_by_name.values():
        target = amateurs_per_age_year(
            population=nation.population or 0,
            baseball_quality=nation.baseball_quality or 0,
        )
        for age in range(MIN_PLAYER_AGE, PRE_DRAFT_MAX_AGE + 1):
            have = _active_amateur_count(db, nation.id, age)
            created += _add_amateurs_for_nation(
                db,
                nation,
                age=age,
                count=max(0, target - have),
                season=season,
                rng=rng,
                generator=generator,
                nations_by_name=nations_by_name,
                neighbors=neighbors.get(nation.id, []),
            )
    db.flush()
    return {"season": int(season), "created": created, "ages": [MIN_PLAYER_AGE, PRE_DRAFT_MAX_AGE]}


def amateurs_for_youth_event(db: Session, event: str) -> list[Player]:
    """
    Active amateurs eligible for U18 or U21.

    U15 raises. Age-15 players are included in U18; they do not have their own event.
    """
    limit = youth_event_max_age(event)
    return list(
        db.scalars(
            select(Player)
            .where(
                Player.player_status == "amateur",
                Player.is_active.is_(True),
                Player.age >= MIN_PLAYER_AGE,
                Player.age <= limit,
            )
            .order_by(Player.nation_id, Player.age, Player.id)
        ).all()
    )


def amateur_directory_rows(
    db: Session,
    *,
    nation_id: int | None = None,
    age: int | None = None,
    position: str | None = None,
    season: int | None = None,
    limit: int = 500,
    offset: int = 0,
) -> list[dict]:
    """Amateur directory rows (skills + nation). Pro stat lines are omitted."""
    query = select(Player).where(
        Player.player_status == "amateur",
        Player.is_active.is_(True),
    )
    if nation_id is not None:
        query = query.where(Player.nation_id == nation_id)
    if age is not None:
        query = query.where(Player.age == age)
    if position:
        query = query.where(Player.position == position.upper())
    query = query.order_by(Player.nation_id, Player.age, Player.name, Player.id)
    players = list(db.scalars(query.offset(offset).limit(limit)).all())
    if not players:
        return []
    nation_ids = {player.nation_id for player in players if player.nation_id is not None}
    nation_ids.update(
        player.secondary_nation_id for player in players if player.secondary_nation_id is not None
    )
    nations = {
        row.id: row
        for row in db.scalars(select(Nation).where(Nation.id.in_(nation_ids))).all()
    } if nation_ids else {}
    player_ids = [player.id for player in players]
    skill_query = select(PlayerSkills).where(PlayerSkills.player_id.in_(player_ids))
    if season is not None:
        skill_query = skill_query.where(PlayerSkills.season == season)
    skills_by_player: dict[int, PlayerSkills] = {}
    for row in db.scalars(skill_query.order_by(PlayerSkills.season.desc())).all():
        skills_by_player.setdefault(row.player_id, row)
    rows: list[dict] = []
    for player in players:
        nation = nations.get(player.nation_id) if player.nation_id else None
        secondary = nations.get(player.secondary_nation_id) if player.secondary_nation_id else None
        skills = skills_by_player.get(player.id)
        rows.append(
            {
                "id": player.id,
                "name": player.name,
                "age": player.age,
                "birth_date": player.birth_date.isoformat() if player.birth_date else None,
                "draft_stock_modifier": float(player.draft_stock_modifier or 0.0),
                "position": player.position,
                "bats": player.bats,
                "throws": player.throws,
                "player_status": player.player_status,
                "team_id": None,
                "nation_id": player.nation_id,
                "nation_name": nation.name if nation else None,
                "nationality_abbreviation": nation.abbreviation if nation else None,
                "secondary_nation_id": player.secondary_nation_id,
                "secondary_nationality": secondary.name if secondary else None,
                "birth_city": getattr(player, "birth_city", None),
                "birth_state": getattr(player, "birth_state", None),
                "birthplace": format_birthplace(
                    getattr(player, "birth_city", None),
                    getattr(player, "birth_state", None),
                ),
                "overall": skills.overall if skills is not None else None,
                "potential": player.max_pot,
                "peak_age": player.peak_age,
                "growth_shape": player.growth_shape,
                "decline_shape": player.decline_shape,
                "is_two_way": bool(player.is_two_way),
                "youth_events": youth_events_for_age(
                    age_as_of_offseason(player.birth_date, season)
                    if player.birth_date is not None and season is not None
                    else player.age
                ),
            }
        )
    return rows
