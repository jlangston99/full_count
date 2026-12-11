"""
SIM-250 — AI manager helpers for daily lineups and pitching changes.

Picks who starts (platoon + day-to-day variety), assigns defensive positions,
and decides when to hook the starter / which reliever role to use.
"""

from __future__ import annotations

import random
from statistics import mean
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.models import Player, PlayerSkills

PITCHER_POSITIONS = frozenset({"SP", "RP", "CL"})
FIELD_SLOTS = ("C", "1B", "2B", "3B", "SS", "LF", "CF", "RF")
# SIM-301 alternate defensive maps (commissioner-chosen; not hardcoded as the only shape).
FIELD_SLOTS_BY_SHAPE = {
    "standard": FIELD_SLOTS,
    "four_outfield": ("C", "1B", "2B", "SS", "LF", "LCF", "RCF", "RF"),
    "five_infield": ("C", "1B", "2B", "3B", "SS", "4B", "LF", "RF"),
}


def _hand(value: str | None) -> str:
    raw = (value or "R").strip().upper()[:1]
    return raw if raw in {"L", "R", "S"} else "R"


def platoon_bonus(bats: str | None, pitcher_throws: str | None) -> float:
    """Favor hitters with the platoon edge vs the opposing starter."""
    if not pitcher_throws:
        return 0.0
    batter = _hand(bats)
    throws = _hand(pitcher_throws)
    if throws not in {"L", "R"}:
        return 0.0
    if batter == "S":
        return 3.0
    if batter != throws:
        return 6.0
    return -4.0


def day_rng(team_id: int, game_date) -> random.Random:
    """Stable per-team, per-date RNG so lineups vary day to day."""
    date_key = getattr(game_date, "isoformat", lambda: str(game_date))()
    seed = hash((int(team_id), date_key)) & 0xFFFFFFFF
    return random.Random(seed)


def hitter_value(player, skills, stats, *, opponent_throws: str | None, rng: random.Random) -> float:
    ops = float(getattr(stats, "ops", 0) or 0)
    overall = float(getattr(skills, "overall", 0) or 0)
    contact = float(getattr(skills, "contact", 0) or overall)
    power = float(getattr(skills, "power", 0) or 0)
    eye = float(getattr(skills, "eye", 0) or 0)
    noise = rng.uniform(-4.0, 4.0)
    return (
        ops * 100.0
        + overall * 0.55
        + contact * 0.2
        + power * 0.15
        + eye * 0.1
        + platoon_bonus(getattr(player, "bats", None), opponent_throws)
        + noise
    )


def select_position_players(
    hitters: list,
    skills_map: dict,
    stats_map: dict,
    *,
    uses_dh: bool,
    opponent_throws: str | None,
    rng: random.Random,
    pitchers_hit: bool = False,
) -> list:
    """Pick 8 fielders (+ DH when used) with platoon and daily variation.

    DH plus a hitting pitcher still needs nine hitters; the pitcher is added later.
    """
    need = 9 if uses_dh else 8
    del pitchers_hit  # lineup size is decided when the pitcher is appended
    scored = sorted(
        hitters,
        key=lambda player: -hitter_value(
            player,
            skills_map[player.id],
            stats_map[player.id],
            opponent_throws=opponent_throws,
            rng=rng,
        ),
    )
    if not uses_dh:
        return scored[:need]

    dh = next((p for p in scored if p.position == "DH"), None)
    fielders = [p for p in scored if dh is None or p.id != dh.id]
    chosen = fielders[:8]
    if dh is not None:
        chosen.append(dh)
    elif len(fielders) > 8:
        chosen.append(fielders[8])
    return chosen[:9]


def order_batting_lineup(
    chosen: list,
    skills_map: dict,
    stats_map: dict,
    *,
    opponent_throws: str | None,
    rng: random.Random,
    pitcher,
    uses_dh: bool,
    pitchers_hit: bool = False,
) -> list:
    """Sort the chosen nine into a batting order; pitcher bats 9th with no DH.

    When the DH is on and pitchers also hit, the pitcher bats 10th.
    """
    hitters = [p for p in chosen if pitcher is None or p.id != pitcher.id]
    ranked = sorted(
        hitters,
        key=lambda player: -hitter_value(
            player,
            skills_map[player.id],
            stats_map[player.id],
            opponent_throws=opponent_throws,
            rng=rng,
        ),
    )
    if len(ranked) >= 2:
        top = ranked[: max(3, len(ranked) // 2)]
        lead = max(
            top,
            key=lambda player: float(getattr(skills_map[player.id], "speed", 0) or 0)
            + rng.uniform(-2, 2),
        )
        ranked = [lead] + [p for p in ranked if p.id != lead.id]

    if uses_dh:
        dh = next((p for p in ranked if p.position == "DH"), None)
        if dh is not None and len(ranked) >= 4:
            without = [p for p in ranked if p.id != dh.id]
            ranked = without[:3] + [dh] + without[3:]
        ranked = ranked[:9]
        if pitchers_hit and pitcher is not None:
            ranked.append(pitcher)
        return ranked

    body = ranked[:8]
    if pitcher is not None:
        body.append(pitcher)
    return body[:9]


def assign_defensive_positions(
    players: list,
    *,
    uses_dh: bool,
    pitcher,
    defense_shape: str = "standard",
) -> dict[int, str]:
    """Map player id -> defensive position for the starting nine (or ten)."""
    shape = str(defense_shape or "standard").strip().lower()
    field_slots = FIELD_SLOTS_BY_SHAPE.get(shape, FIELD_SLOTS)
    assigned: dict[int, str] = {}
    used_slots: set[str] = set()
    pitcher_id = getattr(pitcher, "id", None)
    field_players = [player for player in players if pitcher_id is None or player.id != pitcher_id]

    if uses_dh:
        dh = next((p for p in field_players if p.position == "DH"), None)
        if dh is None and field_players:
            dh = field_players[-1]
        if dh is not None:
            assigned[dh.id] = "DH"
            used_slots.add("DH")

    for player in field_players:
        if player.id in assigned:
            continue
        pos = (player.position or "").upper()
        if pos in field_slots and pos not in used_slots:
            assigned[player.id] = pos
            used_slots.add(pos)

    remaining_slots = [slot for slot in field_slots if slot not in used_slots]
    for player in field_players:
        if player.id in assigned:
            continue
        if not remaining_slots:
            break
        slot = remaining_slots.pop(0)
        assigned[player.id] = slot
        used_slots.add(slot)

    if pitcher is not None and (not uses_dh or any(player.id == pitcher.id for player in players)):
        assigned[pitcher.id] = "P"

    return assigned


def estimated_pitch_count(staff, pitcher_id: int) -> float:
    outs = float(staff.outs_recorded.get(pitcher_id, 0))
    hits = float(staff.hits_allowed.get(pitcher_id, 0))
    walks = float(staff.walks_allowed.get(pitcher_id, 0))
    return outs * 3.2 + (hits + walks) * 3.8


def pick_reliever(bullpen: list, *, inning: int, score_diff: int, early_hook: bool):
    """Role-based bullpen choice: closer, setup, or long man."""
    if not bullpen:
        return None
    closer = next((p for p in bullpen if p.player.position == "CL"), None)
    late_save = inning >= 9 and abs(score_diff) <= 3
    setup_spot = inning == 8 and 0 < score_diff <= 3

    if late_save and closer is not None:
        return closer
    if setup_spot:
        non_closers = [p for p in bullpen if p.player.position != "CL"]
        pool = non_closers or bullpen
        return max(pool, key=lambda entry: float(entry.skills.overall or 0))
    if early_hook:
        return max(
            bullpen,
            key=lambda entry: (
                float(entry.skills.stamina or 0),
                float(entry.skills.overall or 0),
            ),
        )
    if inning < 8:
        non_closers = [p for p in bullpen if p.player.position != "CL"]
        pool = non_closers or bullpen
        return max(pool, key=lambda entry: float(entry.skills.overall or 0))
    return closer or max(bullpen, key=lambda entry: float(entry.skills.overall or 0))


def should_hook_pitcher(staff, inning: int, score_diff: int) -> tuple[bool, bool]:
    """Return (should_change, early_hook)."""
    if not staff.bullpen:
        return False, False

    pitcher_id = staff.current.player.id
    innings = staff.current_innings()
    stamina = float(staff.current.skills.stamina or 40)
    fatigue = min(1.0, innings / (3 + stamina * 0.06))
    pitches = estimated_pitch_count(staff, pitcher_id)
    runs = int(staff.runs_allowed.get(pitcher_id, 0))
    pitch_limit = 85 + stamina * 0.35
    is_starter = staff.current.player.position == "SP" or len(staff.used_pitchers) == 1

    late_closer = inning >= 9 and abs(score_diff) <= 3
    early_hook = is_starter and (
        pitches >= pitch_limit
        or (runs >= 5 and innings >= 3)
        or (runs >= 4 and innings >= 5 and fatigue >= 0.5)
        or (inning >= 6 and fatigue >= 0.68)
    )
    late_fatigue = fatigue >= 0.72 or (inning >= 8 and fatigue >= 0.55)
    close_game_bullpen = (
        is_starter
        and inning >= 7
        and abs(score_diff) <= 3
        and (fatigue >= 0.45 or pitches >= 75 or runs >= 3)
    )
    should = late_closer or early_hook or late_fatigue or close_game_bullpen
    return should, bool(early_hook and not late_closer)


def starter_stuff_score(skills) -> float:
    return mean(
        [
            float(skills.stuff or 45),
            float(skills.velocity or 45),
            float(skills.control or 45),
        ]
    )


# Aliases so engine patches can use either naming style.
starter_stuff_score = starter_stuff_score
day_rng = day_rng
select_position_players = select_position_players
order_batting_lineup = order_batting_lineup
assign_defensive_positions = assign_defensive_positions
should_hook_pitcher = should_hook_pitcher
pick_reliever = pick_reliever
PITCHER_POSITIONS = PITCHER_POSITIONS
