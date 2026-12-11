"""SIM-296: range, arm, glove, and official-scorer errors."""

from __future__ import annotations

import random
from types import SimpleNamespace

import pytest

from backend.sim import realism
from backend.sim.engine import (
    LineupEntry,
    PitchingStaffState,
    _advance_runners_on_single,
    _simulate_half_inning,
    attempt_steal,
    resolve_pa,
)
from backend.sim.log_writer import describe_plate_appearance


def _skills(**overrides):
    base = dict(
        contact=55,
        power=50,
        eye=50,
        speed=50,
        velocity=50,
        control=50,
        stuff=45,
        stamina=50,
        defense=50,
        field_range=50,
        arm=50,
        glove=50,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _batter():
    return _skills(contact=55, power=55, eye=50, speed=40, defense=40)


def _pitcher():
    return {
        "velocity": 50.0,
        "control": 50.0,
        "stuff": 45.0,
        "stamina": 50.0,
        "defense": 50.0,
    }


def _count_outs(defense: float, trials: int = 4000) -> int:
    batter = _batter()
    pitcher = _pitcher()
    return sum(
        1
        for seed in range(trials)
        if resolve_pa(batter, pitcher, defense, random.Random(seed), bats="R") == "out"
    )


def test_plus_ss_converts_more_bip_to_outs_than_minus_ss() -> None:
    """Same batter and pitcher. A plus-range SS makes more outs than a minus SS."""
    plus = _skills(defense=50, field_range=90, glove=85, speed=72, arm=60)
    minus = _skills(defense=50, field_range=22, glove=28, speed=32, arm=40)
    plus_rate = realism.normalize_fielder_defense(realism.bip_defense_rating(plus, "SS"))
    minus_rate = realism.normalize_fielder_defense(realism.bip_defense_rating(minus, "SS"))
    assert plus_rate > minus_rate
    assert _count_outs(plus_rate) > _count_outs(minus_rate)


def test_range_matters_more_at_short_than_at_first() -> None:
    skills = _skills(defense=50, field_range=88, glove=35, speed=50)
    assert realism.bip_defense_rating(skills, "SS") > realism.bip_defense_rating(skills, "1B")
    assert realism.bip_defense_rating(skills, "CF") > realism.bip_defense_rating(skills, "1B")


def test_speed_lifts_range_for_shortstops_not_catchers() -> None:
    slow = _skills(field_range=50, speed=25, defense=50, glove=50)
    fast = _skills(field_range=50, speed=80, defense=50, glove=50)
    assert realism.effective_range_rating(fast, "SS") > realism.effective_range_rating(slow, "SS")
    assert realism.effective_range_rating(fast, "C") == realism.effective_range_rating(slow, "C")


def test_missing_subskills_fall_back_to_defense() -> None:
    skills = SimpleNamespace(defense=62, field_range=None, arm=None, glove=None, speed=80)
    assert realism.bip_defense_rating(skills, "SS") == 62
    assert realism.skill_or_defense(skills, "arm") == 62


def test_arm_changes_extra_bases_and_kills() -> None:
    cannon = _skills(arm=90, defense=50)
    noodle = _skills(arm=20, defense=50)
    assert realism.arm_extra_base_delta(cannon, "RF") > realism.arm_extra_base_delta(noodle, "RF")
    assert realism.arm_kill_probability(cannon, "RF") > realism.arm_kill_probability(noodle, "RF")
    assert realism.arm_extra_base_delta(cannon, "RF") > realism.arm_extra_base_delta(cannon, "1B")
    assert realism.arm_extra_base_delta(cannon, "3B") > realism.arm_extra_base_delta(cannon, "LF")

    def tally(arm: int) -> tuple[int, int]:
        scored = 0
        thrown = 0
        fielder = _entry(50, "RF", arm=arm, field_range=50, glove=50)
        runner = _entry(2, "CF", speed=50)
        for seed in range(2500):
            bases = {2: runner}
            batter = _entry(9, "DH", speed=40)
            safe, outs = _advance_runners_on_single(
                bases, batter, random.Random(seed), fielder=fielder, outs_left=3
            )
            scored += len(safe)
            thrown += outs
        return scored, thrown

    strong_scores, strong_kills = tally(90)
    weak_scores, weak_kills = tally(20)
    assert strong_scores < weak_scores
    assert strong_kills > weak_kills


def test_catcher_arm_throws_out_more_stealers() -> None:
    runner = _skills(speed=55)
    pitcher = _skills(control=40, speed=30)

    def caught(arm: float) -> int:
        total = 0
        for seed in range(6000):
            result = attempt_steal(runner, pitcher, 0, random.Random(seed), catcher_arm=arm)
            if result is False:
                total += 1
        return total

    assert caught(90) > caught(20)


def test_error_rate_rises_when_glove_and_range_are_poor() -> None:
    plus = _skills(glove=82, field_range=78, defense=70, speed=50)
    minus = _skills(glove=22, field_range=24, defense=30, speed=40)
    plus_p = realism.error_probability(plus, "SS")
    minus_p = realism.error_probability(minus, "SS")
    assert 0.005 <= plus_p < 0.02
    assert minus_p > plus_p
    assert minus_p <= 0.065
    average = realism.error_probability(_skills(), "2B")
    assert 0.02 <= average <= 0.04


def test_error_is_charged_on_the_play_and_the_season_line(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def first_chance_only(skills, position) -> float:
        calls["n"] += 1
        return 1.0 if calls["n"] == 1 else 0.0

    monkeypatch.setattr(realism, "error_probability", first_chance_only)
    monkeypatch.setattr(
        "backend.sim.engine.resolve_pa",
        lambda *args, **kwargs: "out",
    )

    batters = [_entry(index, "CF", contact=40) for index in range(1, 10)]
    fielders = [
        _entry(100 + index, pos, defense=40, field_range=30, glove=25)
        for index, pos in enumerate(["P", "C", "1B", "2B", "3B", "SS", "LF", "CF", "RF"], start=1)
    ]
    batting_team = SimpleNamespace(id=1, nick_name="Away")
    fielding_team = SimpleNamespace(id=2, nick_name="Home")
    staff = PitchingStaffState(team=fielding_team, current=fielders[0], bullpen=[])
    box: dict = {}
    logs: list = []
    compact: list = []
    _simulate_half_inning(
        batting_team,
        fielding_team,
        batters,
        fielders,
        0,
        staff,
        1,
        "top",
        3,
        box,
        {},
        logs,
        {},
        random.Random(4),
        compact_events=compact,
    )

    charged = [entry for entry in fielders if entry.stats.errors == 1]
    assert len(charged) == 1
    assert all(batter.stats.errors == 0 for batter in batters)
    assert batters[0].stats.ab == 0
    assert sum(line.get("errors", 0) for line in box.values()) == 1
    assert any("error" in (row.event_text or "").lower() for row in logs)
    error_events = [event for event in compact if event[0] == "pa" and event[5] == "error"]
    assert len(error_events) == 1
    assert error_events[0][8] == charged[0].player.id
    assert "error by" in describe_plate_appearance(
        "error", "Batter", "Pitcher", fielder_name=charged[0].player.name
    )


def _entry(player_id: int, position: str, **skills) -> LineupEntry:
    player = SimpleNamespace(
        id=player_id,
        name=f"{position} {player_id}",
        team_id=1,
        position=position,
        bats="R",
        throws="R",
    )
    rating = _skills(**skills)
    stats = SimpleNamespace(
        games=0,
        pa=0,
        ab=0,
        hits=0,
        doubles=0,
        triples=0,
        hr=0,
        rbi=0,
        runs=0,
        bb=0,
        so=0,
        sb=0,
        cs=0,
        hbp=0,
        sf=0,
        gdp=0,
        errors=0,
        ph=0,
        pr=0,
    )
    return LineupEntry(player=player, skills=rating, stats=stats, defensive_position=position)
