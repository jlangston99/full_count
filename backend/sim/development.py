# =============================================================================
# FILE GUIDE — backend/sim/development.py
# =============================================================================
# What this file does:
#   Runs offseason player development — aging, skill changes (age + PT +
#   potential ceiling), rare position changes, and retirements.
#
# In plain English:
#   Between seasons, every active player gets one year older (never past 60).
#   Ages 15–18 barely move. After 18, each player grows on their own shape
#   until their own peak, then declines on their own slope. Playing time
#   boosts positive gains only. Very old or weak players retire. A club with
#   no DH promotes one. Team win/loss records reset. Free agency fills holes.
#
# Development 2.0 (SIM-230): age + playing time + potential ceiling.
# Development 3.0 (SIM-291): injury-modified growth, a once-per-season in-season
# bump, per-skill potential, age bands (15–18 flat / 18–peak / peak–retire),
# and a 20–80 career curve fed by stored skill snapshots. No morale sim.
# =============================================================================

from __future__ import annotations

import random
from collections import Counter
from statistics import mean

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.models import League, Nation, Player, PlayerSeasonStats, PlayerSkills, Team, WorldMeta
from backend.sql_chunks import iter_id_chunks
from backend.nation_quality import (
    club_team_rows_for_proximity,
    max_pot_for_nation,
    nation_rows_for_proximity,
    neighbor_qualities_by_region,
)
from backend.region_data import league_region_for_nation_name
from backend.birthplaces import assign_player_birthplace
from backend.second_nations import assign_birth_city_secondary_nation, assign_nationalities
from backend.skill_draw import scaled_skill_draw
from backend.sim.career_curve import (
    MAX_PLAYER_AGE,
    MIN_PLAYER_AGE,
    SLOW_GROWTH_MAX_AGE,
    advance_age,
    birth_date_for_season_age,
)
from backend.sim.development_pt import (
    PT_MULTIPLIER_MIN,
    aggregate_playing_time_by_player,
    development_multiplier,
)
from backend.sim.free_agent_preferences import fork_rng, generate_preferences
from backend.sim.retirement import apply_retirement, should_retire
from backend.transaction_log import log_transaction


# -----------------------------------------------------------------------------
# Roster shape target
# -----------------------------------------------------------------------------

TARGET_ROSTER_SHAPE = ["C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "DH", "SP", "SP", "SP", "SP", "SP", "RP", "RP", "RP", "CL"]

# Rare position-change events (ages 20–26, ≤2% when skills support the move).
POSITION_CHANGE_RATE = 0.02
POSITION_CHANGE_MIN_AGE = 20
POSITION_CHANGE_MAX_AGE = 26
IF_POSITIONS = frozenset({"1B", "2B", "3B", "SS"})
OF_POSITIONS = ("LF", "CF", "RF")
IF_TO_OF_MIN_SPEED = 48
RP_TO_SP_MIN_STAMINA = 52

# SIM-229 / SIM-291 E: 15–18 is near-flat. Growth starts the offseason they turn 19.
YOUTH_AGE_MAX = SLOW_GROWTH_MAX_AGE
GROWTH_SHAPES = ("early", "steady", "late")
DECLINE_SHAPES = ("steady", "mid", "steep")
PROFILE_SKILLS = (
    "contact",
    "power",
    "eye",
    "speed",
    "velocity",
    "control",
    "stuff",
    "stamina",
    "defense",
    "field_range",
    "arm",
    "glove",
)

# SIM-291 B: one +1 tool bump per player per season. Not a monthly sim of the
# whole roster. League days only check a month stamp (SIM-41 cost); the roster
# scan runs once per calendar month and once more in the offseason so a
# September call-up is not frozen until the big development pass.
IN_SEASON_BUMP_POINTS = 1
CALLUP_YEARS = 1
CALLUP_PA = 40
CALLUP_IP = 12.0
HEAVY_PA = 200
HEAVY_IP = 60.0

# SIM-291 A: IL days from the existing injury ledger shrink positive gains.
# 0 days → ×1. A 120-day IL year → ×0.55, and may add decline risk.
IL_DAYS_FOR_FULL_PENALTY = 120
INJURY_FACTOR_FLOOR = 0.55
INJURY_DECLINE_START_DAYS = 21
INJURY_EXTRA_DECLINE_CAP = 0.12


# -----------------------------------------------------------------------------
# Skill math helpers
# -----------------------------------------------------------------------------


def clamp(value: int | float, low: int, high: int) -> int:
    """Keep a number inside a min/max range (used for skill ratings)."""
    return max(low, min(high, int(round(value))))


def compute_overall(skill_row: dict[str, int | None], *, max_pot: int = 80) -> int:
    """Average non-null skill values into a single overall rating."""
    values = [value for value in skill_row.values() if value is not None]
    high = max(20, min(80, max_pot))
    return clamp(mean(values), 20, high) if values else 40


def age_band(age: int, peak_age: int) -> str:
    """SIM-291 E / SIM-229 shape: youth ≤18, growth until peak, then decline."""
    if age <= YOUTH_AGE_MAX:
        return "youth"
    if age < peak_age:
        return "growth"
    return "decline"


def growth_shape_of(player: Player) -> str:
    shape = getattr(player, "growth_shape", None) or "steady"
    return shape if shape in GROWTH_SHAPES else "steady"


def decline_shape_of(player: Player) -> str:
    shape = getattr(player, "decline_shape", None) or "mid"
    return shape if shape in DECLINE_SHAPES else "mid"


def injury_pt_factor(il_days: int) -> float:
    """
    Shrink positive development for time lost on the IL.

    0 days → 1.0. ``IL_DAYS_FOR_FULL_PENALTY`` (120) → 0.55. Applied on top of
    the playing-time multiplier so an injured season differs from a healthy
    season with the same PA/IP.
    """
    days = max(0, int(il_days or 0))
    if days <= 0:
        return 1.0
    capped = min(days, IL_DAYS_FOR_FULL_PENALTY)
    return max(
        INJURY_FACTOR_FLOOR,
        1.0 - (1.0 - INJURY_FACTOR_FLOOR) * (capped / IL_DAYS_FOR_FULL_PENALTY),
    )


def injury_extra_decline(il_days: int) -> float:
    """Extra decline chance after a meaningful IL stint. Caps at +0.12."""
    days = max(0, int(il_days or 0))
    if days < INJURY_DECLINE_START_DAYS:
        return 0.0
    return min(INJURY_EXTRA_DECLINE_CAP, (days - INJURY_DECLINE_START_DAYS) / 500.0)


def skill_ceiling(player: Player, skill_name: str, max_pot: int) -> int:
    """Per-skill potential when stored; otherwise the overall max_pot ceiling."""
    pots = getattr(player, "skill_pot", None)
    if isinstance(pots, dict) and pots.get(skill_name) is not None:
        try:
            pot = int(pots[skill_name])
        except (TypeError, ValueError):
            pot = max_pot
        return max(20, min(max_pot, pot))
    return max_pot


def _decline_chance_for(player: Player, age: int) -> float:
    """Age-band decline chance. Unset shapes match Development 2.0."""
    peak = int(player.peak_age)
    if age >= peak:
        years_past_peak = age - peak
        max_post_peak = max(1, 40 - peak)
        improve_chance = 0.25 - 0.20 * (years_past_peak / max_post_peak)
        shape = decline_shape_of(player)
        if shape == "steady":
            improve_chance = min(0.40, improve_chance + 0.12)
        elif shape == "steep":
            improve_chance = max(0.02, improve_chance - 0.15)
        return 1.0 - max(0.05, improve_chance)

    debut = int(getattr(player, "debut_age", None) or 18)
    shape = growth_shape_of(player)
    if shape == "steady":
        years_from_debut = age - debut
        total_dev_years = peak - debut
        return 0.05 + 0.20 * (years_from_debut / max(1, total_dev_years))

    progress = (age - YOUTH_AGE_MAX) / max(1, peak - YOUTH_AGE_MAX)
    progress = max(0.0, min(1.0, progress))
    if shape == "early":
        return 0.03 + 0.30 * progress
    return max(0.04, 0.28 - 0.22 * progress)


def _growth_progress(player: Player, age: int) -> float:
    peak = int(player.peak_age)
    progress = (age - YOUTH_AGE_MAX) / max(1, peak - YOUTH_AGE_MAX)
    return max(0.0, min(1.0, progress))


def _improve_span(shape: str, progress: float) -> tuple[int, int]:
    if shape == "early":
        return (2, 6) if progress < 0.45 else (1, 3)
    if shape == "late":
        return (1, 3) if progress < 0.55 else (2, 6)
    return (1, 5)


def _decline_span(shape: str) -> tuple[int, int]:
    if shape == "steady":
        return (1, 2)
    if shape == "steep":
        return (2, 6)
    return (1, 4)


def _raw_skill_delta(
    rng: random.Random,
    *,
    band: str,
    decline_chance: float,
    growth_shape: str,
    decline_shape: str,
    progress: float,
) -> int:
    if band == "youth":
        roll = rng.random()
        if roll < 0.12:
            return -1
        if roll < 0.28:
            return 1
        return 0
    roll = rng.random()
    if roll < decline_chance:
        low, high = _decline_span(decline_shape)
        return -rng.randint(low, high)
    low, high = _improve_span(growth_shape, progress)
    return rng.randint(low, high)


def relevant_skill_names(player: Player) -> list[str]:
    from backend.two_way import is_two_way

    if is_two_way(player):
        return [
            "contact",
            "power",
            "eye",
            "speed",
            "velocity",
            "control",
            "stuff",
            "stamina",
            "defense",
        ]
    if player.position in {"SP", "RP", "CL"}:
        return ["velocity", "control", "stuff", "stamina", "defense"]
    return ["contact", "power", "eye", "speed", "defense"]


def develop_player(
    player: Player,
    skills: PlayerSkills,
    current_season_age: int,
    rng: random.Random,
    *,
    pt_multiplier: float = 1.0,
    il_days: int = 0,
) -> dict[str, int | None]:
    """
    Apply one offseason of skill change (Development 2.0 + 3.0).

    Formula (documented for UAT):
      1. Age band vs peak_age:
         - 15–18: near-flat (0, +1, or −1).
         - 19 through the year before peak: improve, shape early / steady / late.
           Unset shape matches the 2.0 young curve (+1..5, small decline chance).
         - Peak through retirement: decline. Unset shape matches 2.0 (−1..4).
           Stored decline_shape is steady (smaller drops), mid (2.0), or steep.
      2. Positive deltas only are scaled by pt_multiplier ∈ [0.5, 1.5]
         from last season PA/IP, then by injury_pt_factor(il_days).
         An IL season can fall below the healthy 0.5 floor. Negative deltas
         are not softened by sitting or by health.
      3. IL days also add a small extra decline chance (capped).
      4. Each skill clamps to [20, per-skill potential], and that potential
         cannot exceed max_pot. Missing skill_pot uses max_pot for every tool.
      5. Two-way players develop both hitting and pitching sets.
      6. Rare one-way → two-way conversion when overall is already strong
         (SIM-231). Position changes are separate (maybe_change_position).
    """
    band = age_band(current_season_age, int(player.peak_age))
    decline_chance = _decline_chance_for(player, current_season_age)
    if band != "youth":
        decline_chance = min(0.97, decline_chance + injury_extra_decline(il_days))
    progress = _growth_progress(player, current_season_age)
    g_shape = growth_shape_of(player)
    d_shape = decline_shape_of(player)

    from backend.two_way import (
        TWO_WAY_CONVERSION_OVERALL,
        TWO_WAY_CONVERSION_RATE,
        complementary_skills_for_conversion,
        is_two_way,
    )

    two_way = is_two_way(player)
    skill_names = relevant_skill_names(player)

    max_pot = max(20, min(80, getattr(player, "max_pot", None) or 80))
    base_weight = max(0.5, min(1.5, float(pt_multiplier)))
    weight = min(1.5, base_weight * injury_pt_factor(il_days))
    new_skills: dict[str, int | None] = {
        name: None
        for name in ["contact", "power", "eye", "speed", "velocity", "control", "stuff", "stamina", "defense"]
    }
    for skill_name in skill_names:
        raw_delta = _raw_skill_delta(
            rng,
            band=band,
            decline_chance=decline_chance,
            growth_shape=g_shape,
            decline_shape=d_shape,
            progress=progress,
        )
        if raw_delta > 0:
            delta = int(round(raw_delta * weight))
        else:
            delta = raw_delta
        base = getattr(skills, skill_name)
        if base is None and two_way:
            base = 40
        ceiling = skill_ceiling(player, skill_name, max_pot)
        new_skills[skill_name] = clamp((base or 40) + delta, 20, ceiling)

    # Rare conversion: strong one-way player gains the other skill set (SIM-231 B1).
    if not two_way and (skills.overall or 0) >= TWO_WAY_CONVERSION_OVERALL and rng.random() < TWO_WAY_CONVERSION_RATE:
        player.is_two_way = True
        extras = complementary_skills_for_conversion(player.position, rng, max_pot=max_pot, clamp=clamp)
        for key, value in extras.items():
            new_skills[key] = value
        for skill_name in skill_names:
            if new_skills[skill_name] is None:
                existing = getattr(skills, skill_name)
                if existing is not None:
                    new_skills[skill_name] = existing

    new_skills["overall"] = compute_overall(new_skills, max_pot=max_pot)

    # SIM-296: subskills develop beside defense and stay out of the overall average.
    defense_now = new_skills.get("defense")
    if defense_now is None:
        defense_now = getattr(skills, "defense", None) or 40
    speed_now = new_skills.get("speed")
    if speed_now is None:
        speed_now = getattr(skills, "speed", None)
    for sub_name in ("field_range", "arm", "glove"):
        raw_delta = _raw_skill_delta(
            rng,
            band=band,
            decline_chance=decline_chance,
            growth_shape=g_shape,
            decline_shape=d_shape,
            progress=progress,
        )
        if raw_delta > 0:
            delta = int(round(raw_delta * weight))
        else:
            delta = raw_delta
        base = getattr(skills, sub_name, None)
        if base is None:
            if sub_name == "field_range" and speed_now is not None:
                base = int(round(0.72 * float(defense_now) + 0.28 * float(speed_now)))
            else:
                base = defense_now
        new_skills[sub_name] = clamp(int(base or 40) + delta, 20, skill_ceiling(player, sub_name, max_pot))

    return new_skills


def _skill_value(skills: PlayerSkills | dict[str, int | None], name: str) -> int | None:
    if isinstance(skills, dict):
        return skills.get(name)
    return getattr(skills, name, None)


def maybe_change_position(
    player: Player,
    skills: PlayerSkills | dict[str, int | None],
    rng: random.Random,
    *,
    age: int | None = None,
) -> dict | None:
    """
    Rare offseason position change: IF→OF or RP→SP.

    Rules (UAT):
      - Age must be in [20, 26] (use ``age`` after the offseason birthday).
      - Base rate ≤ 2% when the player is eligible and skills support the move.
      - IF (1B/2B/3B/SS) → OF if speed ≥ 48 (CF when speed ≥ 55).
      - RP → SP if stamina ≥ 52.
    """
    check_age = player.age if age is None else age
    if check_age < POSITION_CHANGE_MIN_AGE or check_age > POSITION_CHANGE_MAX_AGE:
        return None
    if rng.random() >= POSITION_CHANGE_RATE:
        return None

    old_position = player.position
    new_position: str | None = None

    if old_position in IF_POSITIONS:
        speed = _skill_value(skills, "speed") or 0
        if speed >= IF_TO_OF_MIN_SPEED:
            new_position = "CF" if speed >= 55 else rng.choice(["LF", "RF"])
    elif old_position == "RP":
        stamina = _skill_value(skills, "stamina") or 0
        if stamina >= RP_TO_SP_MIN_STAMINA:
            new_position = "SP"

    if new_position is None or new_position == old_position:
        return None

    player.position = new_position
    return {"from_position": old_position, "to_position": new_position, "age": check_age}


def assign_development_profile(player: Player, skills: PlayerSkills | dict | None = None) -> None:
    """
    Store per-skill potential and career-curve shapes once.

    Uses a generator seeded by player id so world creation and the offseason
    pass do not consume the simulation RNG. Existing ceilings are left alone.
    Each tool's potential is at least its current grade and at most max_pot.
    """
    if (
        getattr(player, "skill_pot", None)
        and getattr(player, "growth_shape", None)
        and getattr(player, "decline_shape", None)
    ):
        return
    local = random.Random((int(getattr(player, "id", 0) or 0) * 10007) + 291)
    if not getattr(player, "growth_shape", None):
        player.growth_shape = local.choice(GROWTH_SHAPES)
    if not getattr(player, "decline_shape", None):
        player.decline_shape = local.choice(DECLINE_SHAPES)
    if getattr(player, "skill_pot", None):
        return

    max_pot = max(20, min(80, int(getattr(player, "max_pot", None) or 80)))
    names = set(relevant_skill_names(player))
    names.update(("defense", "field_range", "arm", "glove"))
    pots: dict[str, int] = {}
    for name in PROFILE_SKILLS:
        if name not in names:
            continue
        current = _skill_value(skills, name) if skills is not None else None
        floor = 20 if current is None else max(20, min(max_pot, int(current)))
        if floor >= max_pot:
            pots[name] = max_pot
            continue
        rolled = int(round(local.triangular(floor, max_pot, max_pot)))
        pots[name] = max(floor, min(max_pot, rolled))
    player.skill_pot = pots


def _bump_stamp(season: int, month: int) -> str:
    return f"{int(season)}-{int(month):02d}"


def _qualifies_for_in_season_bump(player: Player, season: int, pa: int, ip: float) -> bool:
    if getattr(player, "in_season_bump_season", None) == season:
        return False
    years_pro = int(player.age) - int(player.debut_age)
    callup = years_pro <= CALLUP_YEARS and (pa >= CALLUP_PA or ip >= CALLUP_IP)
    heavy = pa >= HEAVY_PA or ip >= HEAVY_IP
    return callup or heavy


def _apply_bump_to_skills(player: Player, skills: PlayerSkills) -> str | None:
    """Add +1 to the tool furthest below its ceiling. Returns that tool name."""
    max_pot = max(20, min(80, getattr(player, "max_pot", None) or 80))
    best_name: str | None = None
    best_gap = 0
    for name in relevant_skill_names(player):
        current = getattr(skills, name, None)
        if current is None:
            continue
        ceiling = skill_ceiling(player, name, max_pot)
        gap = ceiling - int(current)
        if gap > best_gap:
            best_gap = gap
            best_name = name
    if best_name is None or best_gap < 1:
        return None
    current = int(getattr(skills, best_name))
    ceiling = skill_ceiling(player, best_name, max_pot)
    setattr(skills, best_name, min(ceiling, current + IN_SEASON_BUMP_POINTS))
    row = {
        "contact": skills.contact,
        "power": skills.power,
        "eye": skills.eye,
        "speed": skills.speed,
        "velocity": skills.velocity,
        "control": skills.control,
        "stuff": skills.stuff,
        "stamina": skills.stamina,
        "defense": skills.defense,
    }
    skills.overall = compute_overall(row, max_pot=max_pot)
    return best_name


def apply_in_season_bumps(db: Session, season: int) -> dict:
    """
    Once per player per season, bump a call-up or a heavy-PT player by +1.

    Scans only season-stat rows that already cleared the call-up PA/IP floor,
    then skips anyone bumped earlier this season. Does not walk every active
    player and does not run inside the plate-appearance loop.
    """
    from sqlalchemy import or_

    rows = list(
        db.scalars(
            select(PlayerSeasonStats).where(
                PlayerSeasonStats.season == season,
                or_(
                    PlayerSeasonStats.pa >= CALLUP_PA,
                    PlayerSeasonStats.ip >= CALLUP_IP,
                ),
            )
        ).all()
    )
    usage: dict[int, list[int | float]] = {}
    for row in rows:
        bucket = usage.setdefault(row.player_id, [0, 0.0])
        bucket[0] = int(bucket[0]) + int(row.pa or 0)
        bucket[1] = float(bucket[1]) + float(row.ip or 0.0)
    if not usage:
        return {"season": season, "candidates": 0, "bumped": 0}

    players: dict[int, Player] = {}
    skill_rows: dict[int, PlayerSkills] = {}
    for chunk in iter_id_chunks(usage):
        for player in db.scalars(select(Player).where(Player.id.in_(chunk))).all():
            players[player.id] = player
        for row in db.scalars(
            select(PlayerSkills).where(
                PlayerSkills.season == season,
                PlayerSkills.player_id.in_(chunk),
            )
        ).all():
            skill_rows[row.player_id] = row
    bumped = 0
    for player_id, (pa, ip) in usage.items():
        player = players.get(player_id)
        skills = skill_rows.get(player_id)
        if player is None or skills is None:
            continue
        if not _qualifies_for_in_season_bump(player, season, int(pa), float(ip)):
            continue
        changed = _apply_bump_to_skills(player, skills)
        player.in_season_bump_season = season
        if changed:
            bumped += 1
    if usage:
        db.flush()
    return {"season": season, "candidates": len(usage), "bumped": bumped}


def maybe_monthly_in_season_bumps(db: Session, season: int, on_date) -> dict:
    """
    Run the in-season bump at most once per calendar month.

    League-day simulation calls this every day. A matching world stamp returns
    before any player or stats query so bulk sim (SIM-41) does not pay for a
    roster scan on the other days of the month.
    """
    stamp = _bump_stamp(season, on_date.month)
    if db.info.get("dev_bump_stamp") == stamp:
        return {"applied": False, "reason": "already_this_month", "stamp": stamp}
    meta = db.get(WorldMeta, 1)
    if meta is not None and getattr(meta, "dev_bump_stamp", None) == stamp:
        db.info["dev_bump_stamp"] = stamp
        return {"applied": False, "reason": "already_this_month", "stamp": stamp}
    summary = apply_in_season_bumps(db, season)
    if meta is not None:
        meta.dev_bump_stamp = stamp
    db.info["dev_bump_stamp"] = stamp
    summary["applied"] = True
    summary["stamp"] = stamp
    return summary


# -----------------------------------------------------------------------------
# Development pass (aging + skills + rare position events)
# -----------------------------------------------------------------------------


def run_development_pass(
    db: Session,
    season: int,
    rng: random.Random,
    *,
    existing_next_skills: dict[int, PlayerSkills] | None = None,
    existing_next_stats: set[int] | None = None,
    only_player_ids: set[int] | None = None,
) -> dict:
    """
    Age active players, apply PT-weighted skill development, rare position
    changes, and retirements. Does not refill rosters (see run_offseason_development).

    ``only_player_ids`` limits the pass (tests). Production leaves it unset.
    Age never passes 60; a player already at 60 retires on this pass.
    """
    next_season = season + 1
    retired: list[str] = []
    position_changes: list[dict] = []

    # SIM-291 B: September call-ups and heavy-PT players who missed the month
    # hook still get the capped +1 before the offseason age pass.
    in_season_bumps = apply_in_season_bumps(db, season)
    from backend.sim.injuries import il_days_by_player

    il_days = il_days_by_player(db, season)

    player_query = select(Player).where(Player.is_active.is_(True)).order_by(Player.team_id, Player.id)
    if only_player_ids is not None:
        player_query = player_query.where(Player.id.in_(only_player_ids))
    players = db.scalars(player_query).all()
    current_skills = {
        row.player_id: row
        for row in db.scalars(select(PlayerSkills).where(PlayerSkills.season == season)).all()
    }
    if existing_next_skills is None:
        existing_next_skills = {
            row.player_id: row
            for row in db.scalars(select(PlayerSkills).where(PlayerSkills.season == next_season)).all()
        }
    if existing_next_stats is None:
        existing_next_stats = {
            row.player_id
            for row in db.scalars(select(PlayerSeasonStats).where(PlayerSeasonStats.season == next_season)).all()
        }

    pro_ids = [
        player.id
        for player in players
        if getattr(player, "player_status", None) != "amateur"
    ]
    playing_time = aggregate_playing_time_by_player(db, pro_ids, season)

    for player in players:
        skills = current_skills.get(player.id)
        if skills is None:
            continue
        player.age, hit_ceiling = advance_age(player.age)
        assign_development_profile(player, skills)
        # Amateurs have no pro playing time. Skip the per-player stats query
        # and use the empty-season floor (same number as 0 PA / 0 IP).
        if getattr(player, "player_status", None) == "amateur":
            pt_mult = PT_MULTIPLIER_MIN
            injury_days = 0
        else:
            pt_mult = development_multiplier(playing_time.get(player.id))
            injury_days = il_days.get(player.id, 0)
        developed = develop_player(
            player,
            skills,
            player.age,
            rng,
            pt_multiplier=pt_mult,
            il_days=injury_days,
        )

        overall = developed["overall"] or 25
        # 60 is a hard ceiling, including when a commissioner postpone would
        # otherwise skip the normal age-40 retirement rule.
        if hit_ceiling or should_retire(player, overall, retirement_season=next_season):
            retired.append(
                apply_retirement(
                    db,
                    player,
                    retirement_season=next_season,
                    overall=overall,
                    source="ai",
                    detail_suffix="Hard age ceiling 60" if hit_ceiling else None,
                )
            )
            continue

        change = maybe_change_position(player, developed, rng, age=player.age)
        if change is not None:
            position_changes.append({"player_id": player.id, "name": player.name, **change})
            log_transaction(
                db,
                season=next_season,
                event_type="position_change",
                headline=f"{player.name} moves from {change['from_position']} to {change['to_position']}",
                detail=f"Offseason development · age {change['age']}",
                team_id=player.team_id,
                player_id=player.id,
                nation_id=player.nation_id,
                payload=change,
            )

        existing_skill = existing_next_skills.get(player.id)
        if existing_skill is not None:
            for key, value in developed.items():
                setattr(existing_skill, key, value)
        else:
            db.add(PlayerSkills(player_id=player.id, season=next_season, **developed))
        # Amateurs stay off pro stat tables until they are signed.
        if getattr(player, "player_status", None) != "amateur" and player.id not in existing_next_stats:
            db.add(PlayerSeasonStats(player_id=player.id, season=next_season, team_id=player.team_id))

    return {
        "season": next_season,
        "retired_players": retired,
        "position_changes": position_changes,
        "in_season_bumps": in_season_bumps,
    }


# -----------------------------------------------------------------------------
# Main offseason entry point
# -----------------------------------------------------------------------------


def run_offseason_development(db: Session, season: int, rng: random.Random | None = None) -> dict:
    """Age, develop, and retire players. Free agency fills pro holes afterward."""
    rng = rng or random.Random()
    next_season = season + 1

    # Plain: startup/tiebreaker sim may have already copied next-season rows; update
    # those instead of inserting duplicates (UNIQUE on player_id+season).
    existing_next_skills = {
        row.player_id: row
        for row in db.scalars(select(PlayerSkills).where(PlayerSkills.season == next_season)).all()
    }
    existing_next_stats = {
        row.player_id
        for row in db.scalars(select(PlayerSeasonStats).where(PlayerSeasonStats.season == next_season)).all()
    }

    pass_result = run_development_pass(
        db,
        season,
        rng,
        existing_next_skills=existing_next_skills,
        existing_next_stats=existing_next_stats,
    )
    retired = pass_result["retired_players"]
    # SIM-229: new age-15 amateurs land after aging, before any club signing.
    # Tests set OOTP_SKIP_YOUTH_POOL so a full national cohort is not created
    # on every offseason confirm.
    from backend.sim.youth_players import run_youth_intake, youth_pool_enabled

    if youth_pool_enabled():
        youth_summary = run_youth_intake(db, next_season, rng)
    else:
        youth_summary = {"created": 0, "skipped": True, "season": next_season}
    # SIM-224: pro holes are filled by run_free_agency after this pass (pool
    # first, generator only when the pool is exhausted). DH promotion stays
    # here so the hole count free agency sees is the post-retirement roster.
    teams = db.scalars(select(Team).order_by(Team.id)).all()
    next_season_skills = {
        row.player_id: row
        for row in db.scalars(select(PlayerSkills).where(PlayerSkills.season == next_season)).all()
    }

    for team in teams:
        if team.league_id is None:
            continue
        _replace_retired_dh(db, team.id, next_season_skills)
        team.wins = 0
        team.losses = 0

    db.flush()
    return {
        "season": next_season,
        "retired_players": retired,
        "new_players": [],
        "position_changes": pass_result["position_changes"],
        "youth_intake": youth_summary,
    }


# -----------------------------------------------------------------------------
# Roster fill (retirement rules live in backend.sim.retirement)
# -----------------------------------------------------------------------------


def _replace_retired_dh(db: Session, team_id: int, next_season_skills: dict[int, PlayerSkills]) -> None:
    """Promote a weak-field position player to DH if the team has no designated hitter."""
    active_players = db.scalars(
        select(Player).where(and_(Player.team_id == team_id, Player.is_active.is_(True)))
    ).all()
    if any(player.position == "DH" for player in active_players):
        return

    position_players = [player for player in active_players if player.position not in {"SP", "RP", "CL"}]
    if not position_players:
        return
    replacement = min(position_players, key=lambda player: next_season_skills.get(player.id).defense if next_season_skills.get(player.id) else 50)
    replacement.position = "DH"


def _nation_neighbor_lookup(db: Session) -> dict[object, list[int]]:
    """Cached-per-call map of nation_id → external BQs for proximity (touch + club league)."""
    nations = db.scalars(select(Nation)).all()
    club_teams = db.scalars(select(Team).where(Team.league_id.is_not(None))).all()
    nation_rows = nation_rows_for_proximity(
        nations,
        league_region_for_name=league_region_for_nation_name,
    )
    return neighbor_qualities_by_region(
        nation_rows,
        teams=club_team_rows_for_proximity(club_teams),
    )


def _create_player_with_skills(
    db: Session,
    *,
    name: str,
    team_id: int | None,
    nation_id: int | None,
    secondary_nation_id: int | None,
    position: str,
    age: int,
    debut_age: int,
    peak_age: int,
    bats: str,
    throws: str,
    is_two_way: bool,
    max_pot: int,
    season: int,
    skills: dict[str, int | None],
    player_status: str = "pro",
    birth_source_id: int | None = None,
    heritage_source_id: int | None = None,
    rng: random.Random | None = None,
    write_season_stats: bool = True,
) -> Player:
    """
    Insert one player plus the skill row for ``season``.

    Shared by club roster fill and youth intake. Refuses ages outside 15–60.
    Amateurs pass ``write_season_stats=False`` so they stay off pro stat tables.
    """
    years = int(age)
    if years < MIN_PLAYER_AGE or years > MAX_PLAYER_AGE:
        raise ValueError(
            f"Player age {years} is outside {MIN_PLAYER_AGE}–{MAX_PLAYER_AGE}."
        )
    started = int(debut_age)
    if started < MIN_PLAYER_AGE:
        started = MIN_PLAYER_AGE
    if started > years:
        started = years
    player = Player(
        name=name,
        team_id=team_id,
        nation_id=nation_id,
        secondary_nation_id=secondary_nation_id,
        position=position,
        age=years,
        debut_age=started,
        peak_age=int(peak_age),
        bats=bats,
        throws=throws,
        is_active=True,
        retired_season=None,
        is_two_way=is_two_way,
        max_pot=max_pot,
        player_status=player_status,
        birth_date=birth_date_for_season_age(years, season),
        fa_preferences=generate_preferences(fork_rng(rng)).to_dict(),
    )
    assign_player_birthplace(
        player,
        birth_source_id=birth_source_id,
        heritage_source_id=heritage_source_id,
        rng=rng,
    )
    db.add(player)
    db.flush()
    assign_development_profile(player, skills)
    db.add(PlayerSkills(player_id=player.id, season=season, **skills))
    if write_season_stats and player_status != "amateur":
        db.add(PlayerSeasonStats(player_id=player.id, season=season, team_id=team_id))
    return player


def _fill_team_roster(
    db: Session,
    team: Team,
    league: League | None,
    next_season: int,
    generator,
    rng: random.Random,
    tally: dict | None = None,
    *,
    allow_generate: bool = True,
) -> list[str]:
    """Fill holes from the free-agent pool, then optionally generate debuts."""
    active_players = db.scalars(
        select(Player).where(and_(Player.team_id == team.id, Player.is_active.is_(True)))
    ).all()
    counts = Counter(player.position for player in active_players)
    target_counts = Counter(TARGET_ROSTER_SHAPE)
    drafted_names: list[str] = []
    neighbors_by_id = db.info.get("dev_neighbor_lookup")
    if not isinstance(neighbors_by_id, dict):
        neighbors_by_id = _nation_neighbor_lookup(db)
        db.info["dev_neighbor_lookup"] = neighbors_by_id
    nations_by_name = db.info.get("dev_nations_by_name")
    if not isinstance(nations_by_name, dict):
        nations_by_name = {row.name: row for row in db.scalars(select(Nation)).all()}
        db.info["dev_nations_by_name"] = nations_by_name

    league_region = league.region if league else "WORLD"
    # Imported inside the fill so free agency can call this without a cycle
    # at module import. Pool signings happen before any generated debut.
    from backend.sim.free_agency import take_free_agent_for_hole

    for position, target_count in target_counts.items():
        while counts[position] < target_count:
            signed_name = take_free_agent_for_hole(
                db, team, position, next_season, league=league
            )
            if signed_name:
                drafted_names.append(signed_name)
                counts[position] += 1
                if tally is not None:
                    tally["from_pool"] = int(tally.get("from_pool", 0)) + 1
                continue
            if not allow_generate:
                break
            # Club prospects draw from the league region pool, not team.country.
            nation_profile = generator.choose_nation_for_league_region(league_region, rng=rng)
            nation_id, secondary_nation_id, name_profile, secondary_profile = assign_nationalities(
                nation_profile, generator, nations_by_name, rng=rng
            )
            name, _ = generator.generate_name_for_nation(name_profile, rng=rng)
            nation = nations_by_name.get(nation_profile.name)
            debut_age = clamp(rng.normalvariate(21, 1.5), 17, 25)
            peak_age = clamp(rng.normalvariate(29, 2), 26, 35)
            bats = "S" if position == "DH" and rng.random() < 0.12 else ("L" if rng.random() < 0.28 else "R")
            throws = "L" if position in {"SP", "RP", "CL"} and rng.random() < 0.22 else "R"
            player_max_pot = max_pot_for_nation(
                stored_quality=nation.baseball_quality if nation else 0,
                population=nation.population if nation else nation_profile.population,
                gdp_per_capita=getattr(nation, "gdp_per_capita", 0) if nation else 0,
                neighbor_stored_qualities=neighbors_by_id.get(nation.id, []) if nation else [],
            )
            from backend.two_way import roll_two_way

            two_way = roll_two_way(rng)
            player = _create_player_with_skills(
                db,
                name=name,
                team_id=team.id,
                nation_id=nation_id,
                secondary_nation_id=secondary_nation_id,
                position=position,
                age=debut_age,
                debut_age=debut_age,
                peak_age=peak_age,
                bats=bats,
                throws=throws,
                is_two_way=two_way,
                max_pot=player_max_pot,
                season=next_season,
                skills=_debut_skill_row(position, rng, max_pot=player_max_pot, two_way=two_way),
                player_status="pro",
                birth_source_id=nation_profile.source_id,
                heritage_source_id=secondary_profile.source_id if secondary_profile else None,
                rng=rng,
                write_season_stats=True,
            )
            assign_birth_city_secondary_nation(
                player,
                primary_source_id=nation_profile.source_id,
                generator=generator,
                nations_by_name=nations_by_name,
                rng=rng,
            )
            team_label = f"{team.name} {team.nick_name}".strip()
            log_transaction(
                db,
                season=next_season,
                event_type="sign",
                headline=f"{name} signed by {team_label}",
                detail=f"Rookie debut at {position} · {nation_profile.name}",
                team_id=team.id,
                player_id=player.id,
                nation_id=nation_id,
                payload={
                    "position": position,
                    "nation": nation_profile.name,
                    "action": "sign",
                    "why": {"kind": "generated", "top_factor": None},
                },
            )
            drafted_names.append(f"{name} ({nation_profile.name})")
            counts[position] += 1
            if tally is not None:
                tally["generated"] = int(tally.get("generated", 0)) + 1
    return drafted_names


def _debut_skill_row(
    position: str,
    rng: random.Random,
    *,
    max_pot: int = 80,
    two_way: bool = False,
) -> dict[str, int | None]:
    """Generate starting skill ratings for a generated debut."""

    def draw(mean: float, sigma: float) -> int:
        # Debut hard-cap stays 65; means still track nation max_pot (SIM-286 D).
        return scaled_skill_draw(rng, mean, sigma, max_pot=max_pot, hard_cap=65)

    if position in {"SP", "RP", "CL"}:
        skill_row = {
            "contact": None,
            "power": None,
            "eye": None,
            "speed": None,
            "velocity": draw(40, 12),
            "control": draw(40, 12),
            "stuff": draw(40, 12),
            "stamina": draw(45 if position == "SP" else 35, 10),
            "defense": draw(40, 12),
        }
    else:
        skill_row = {
            "contact": draw(40, 12),
            "power": draw(40, 12),
            "eye": draw(40, 12),
            "speed": draw(40, 12),
            "velocity": None,
            "control": None,
            "stuff": None,
            "stamina": None,
            "defense": draw(40, 12),
        }
    if two_way:
        from backend.two_way import merge_two_way_skills

        pitch_pos = position if position in {"SP", "RP", "CL"} else "SP"
        hitter = {
            "contact": skill_row["contact"] or draw(40, 12),
            "power": skill_row["power"] or draw(40, 12),
            "eye": skill_row["eye"] or draw(40, 12),
            "speed": skill_row["speed"] or draw(40, 12),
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
            "velocity": skill_row["velocity"] or draw(40, 12),
            "control": skill_row["control"] or draw(40, 12),
            "stuff": skill_row["stuff"] or draw(40, 12),
            "stamina": skill_row["stamina"]
            or draw(45 if pitch_pos == "SP" else 35, 10),
            "defense": skill_row["defense"],
        }
        skill_row = merge_two_way_skills(hitter, pitcher, compute_overall=compute_overall, max_pot=max_pot)
    else:
        skill_row["overall"] = compute_overall(skill_row, max_pot=max_pot)
    from backend.sim.realism import draw_fielding_subskills

    skill_row.update(
        draw_fielding_subskills(
            rng,
            defense=int(skill_row.get("defense") or 40),
            speed=skill_row.get("speed"),
            max_pot=max_pot,
            hard_cap=65,
        )
    )
    return skill_row
