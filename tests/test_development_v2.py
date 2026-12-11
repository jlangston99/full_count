"""SIM-230 Development 2.0 — age + PT + potential ceiling + rare position changes."""

from __future__ import annotations

import random

from backend.models import Player, PlayerSkills
from backend.sim.development import (
    POSITION_CHANGE_RATE,
    develop_player,
    maybe_change_position,
)
from backend.sim.development_pt import (
    PlayingTimeTotals,
    development_multiplier,
    playing_time_summary,
)


def _hitter(*, age: int = 22, peak_age: int = 29, max_pot: int = 80, position: str = "SS") -> Player:
    return Player(
        name="Dev Test",
        team_id=None,
        nation_id=None,
        position=position,
        age=age,
        debut_age=18,
        peak_age=peak_age,
        bats="R",
        throws="R",
        is_active=True,
        is_two_way=False,
        max_pot=max_pot,
    )


def _hitter_skills(**overrides) -> PlayerSkills:
    base = dict(
        player_id=0,
        season=2000,
        contact=40,
        power=40,
        eye=40,
        speed=50,
        velocity=None,
        control=None,
        stuff=None,
        stamina=None,
        defense=40,
        overall=42,
    )
    base.update(overrides)
    return PlayerSkills(**base)


def test_young_player_tends_to_improve() -> None:
    player = _hitter(age=21, peak_age=29)
    skills = _hitter_skills()
    improved = 0
    for seed in range(40):
        developed = develop_player(player, skills, 22, random.Random(seed), pt_multiplier=1.0)
        if (developed["overall"] or 0) > (skills.overall or 0):
            improved += 1
    assert improved >= 25


def test_old_player_tends_to_decline() -> None:
    player = _hitter(age=36, peak_age=29)
    skills = _hitter_skills(contact=55, power=55, eye=55, speed=45, defense=50, overall=52)
    declined = 0
    for seed in range(40):
        developed = develop_player(player, skills, 37, random.Random(seed), pt_multiplier=1.0)
        if (developed["overall"] or 0) < (skills.overall or 0):
            declined += 1
    assert declined >= 25


def test_pt_multiplier_bounds_and_curve() -> None:
    assert development_multiplier(None) == 1.0
    zero = PlayingTimeTotals(season=2000)
    assert development_multiplier(zero) == 0.5
    half = PlayingTimeTotals(season=2000, major_pa=250)
    assert abs(development_multiplier(half) - 1.0) < 0.01
    full = PlayingTimeTotals(season=2000, major_pa=500)
    assert development_multiplier(full) == 1.5
    overload = PlayingTimeTotals(season=2000, major_pa=800, major_ip=200)
    assert development_multiplier(overload) == 1.5
    with_minors = PlayingTimeTotals(season=2000, minor_pa=500)
    # 0.5 + 0.7 * 1.0 = 1.2
    assert abs(development_multiplier(with_minors) - 1.2) < 0.01


def test_pt_boosts_positive_deltas_only() -> None:
    player = _hitter(age=21, peak_age=29)
    skills = _hitter_skills(contact=40, power=40, eye=40, speed=40, defense=40, overall=40)

    # Fixed RNG path: force improves by using a seed known to improve, compare 0.5 vs 1.5.
    low_sums = []
    high_sums = []
    for seed in range(80):
        low = develop_player(player, skills, 22, random.Random(seed), pt_multiplier=0.5)
        high = develop_player(player, skills, 22, random.Random(seed), pt_multiplier=1.5)
        low_sum = sum(v for k, v in low.items() if k != "overall" and v is not None)
        high_sum = sum(v for k, v in high.items() if k != "overall" and v is not None)
        # Same seed → same improve/decline rolls; high PT should never be below low on net
        # when positives are scaled up (declines identical).
        assert high_sum >= low_sum
        low_sums.append(low_sum)
        high_sums.append(high_sum)
    assert sum(high_sums) > sum(low_sums)


def test_skills_capped_at_max_pot() -> None:
    player = _hitter(age=21, peak_age=29, max_pot=45)
    skills = _hitter_skills(contact=44, power=44, eye=44, speed=44, defense=44, overall=44)
    for seed in range(30):
        developed = develop_player(player, skills, 22, random.Random(seed), pt_multiplier=1.5)
        for key, value in developed.items():
            if value is not None:
                assert value <= 45, f"{key}={value} exceeded max_pot"


def test_position_change_rate_and_rules() -> None:
    # Age gate
    old = _hitter(age=30, position="SS")
    assert maybe_change_position(old, {"speed": 60}, random.Random(0), age=30) is None

    young_slow = _hitter(age=22, position="SS")
    # Force roll under rate but skills too weak
    rng = random.Random(1)

    class LowRate:
        def __init__(self, inner):
            self._inner = inner
            self._first = True

        def random(self):
            if self._first:
                self._first = False
                return 0.001  # under 2%
            return self._inner.random()

        def choice(self, seq):
            return self._inner.choice(seq)

        def randint(self, a, b):
            return self._inner.randint(a, b)

    assert maybe_change_position(young_slow, {"speed": 30}, LowRate(rng), age=22) is None

    young_fast = _hitter(age=22, position="SS")
    change = maybe_change_position(young_fast, {"speed": 60}, LowRate(random.Random(2)), age=22)
    assert change is not None
    assert change["from_position"] == "SS"
    assert change["to_position"] in {"LF", "CF", "RF"}
    assert young_fast.position == change["to_position"]

    rp = _hitter(age=23, position="RP")
    rp_change = maybe_change_position(rp, {"stamina": 60}, LowRate(random.Random(3)), age=23)
    assert rp_change is not None
    assert rp_change["to_position"] == "SP"

    # Empirical rate near 2% among eligible skill-supported attempts
    hits = 0
    trials = 4000
    for seed in range(trials):
        p = _hitter(age=22, position="SS")
        if maybe_change_position(p, {"speed": 60}, random.Random(seed), age=22):
            hits += 1
    rate = hits / trials
    assert abs(rate - POSITION_CHANGE_RATE) < 0.01


def test_playing_time_summary_payload() -> None:
    pt = PlayingTimeTotals(season=2001, major_pa=400, major_ip=12.3, minor_pa=50)
    summary = playing_time_summary(pt)
    assert summary["season"] == 2001
    assert summary["pa"] == 450
    assert summary["major_pa"] == 400
    assert summary["minor_pa"] == 50
    assert "development_multiplier" in summary
    assert 0.5 <= summary["development_multiplier"] <= 1.5


def test_two_way_still_develops_both_sides() -> None:
    player = _hitter(age=24, position="SP")
    player.is_two_way = True
    skills = PlayerSkills(
        player_id=0,
        season=2000,
        contact=50,
        power=48,
        eye=47,
        speed=46,
        velocity=55,
        control=54,
        stuff=56,
        stamina=60,
        defense=50,
        overall=52,
    )
    developed = develop_player(player, skills, 25, random.Random(3), pt_multiplier=1.2)
    assert developed["contact"] is not None
    assert developed["velocity"] is not None
    assert developed["stuff"] is not None
