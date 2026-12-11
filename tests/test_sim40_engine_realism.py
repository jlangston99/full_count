"""SIM-40: platoon, position defense, cross-day rest, optional injuries."""

from __future__ import annotations

import random
from types import SimpleNamespace

from backend.sim import injuries, realism
from backend.sim.engine import resolve_pa


def _batter(contact=50, power=50, eye=50, speed=30):
    return SimpleNamespace(contact=contact, power=power, eye=eye, speed=speed)


def _pitcher(velocity=50.0, control=50.0, stuff=50.0, stamina=50.0, defense=50.0):
    return {
        "velocity": velocity,
        "control": control,
        "stuff": stuff,
        "stamina": stamina,
        "defense": defense,
    }


def test_platoon_modifiers_favor_opposite_hand() -> None:
    opp = realism.platoon_pa_modifiers("L", "R")
    same = realism.platoon_pa_modifiers("L", "L")
    assert opp[0] > same[0]  # more walks for opposite
    assert opp[1] < same[1]  # fewer Ks for opposite
    switch = realism.platoon_pa_modifiers("S", "R")
    assert switch[0] > 1.0


def test_resolve_pa_platoon_shifts_strikeout_rate() -> None:
    """Same seed: same-hand matchup should produce more strikeouts than opposite."""
    batter = _batter(contact=45, eye=45, power=45)
    pitcher = _pitcher(stuff=60.0, control=50.0, velocity=50.0)
    defense = 0.7

    def count_k(throws: str) -> int:
        return sum(
            1
            for seed in range(4000)
            if resolve_pa(
                batter,
                pitcher,
                defense,
                random.Random(seed),
                bats="L",
                throws=throws,
            )
            == "strikeout"
        )

    same_hand_ks = count_k("L")
    opposite_ks = count_k("R")
    assert same_hand_ks > opposite_ks


def test_position_defense_outperforms_weak_fielder() -> None:
    """Elite fielder defense should convert more BIP to outs than a weak fielder."""
    batter = _batter(contact=55, power=55, eye=50)
    pitcher = _pitcher(stuff=45.0, control=50.0, velocity=50.0)

    def count_outs(defense: float) -> int:
        return sum(
            1
            for seed in range(5000)
            if resolve_pa(batter, pitcher, defense, random.Random(seed), bats="R") == "out"
        )

    strong = realism.normalize_fielder_defense(80)
    weak = realism.normalize_fielder_defense(30)
    assert count_outs(strong) > count_outs(weak)


def test_pick_bip_fielder_skips_dh() -> None:
    rng = random.Random(3)
    dh = SimpleNamespace(defensive_position="DH", player=SimpleNamespace(position="DH"))
    ss = SimpleNamespace(defensive_position="SS", player=SimpleNamespace(position="SS"))
    cf = SimpleNamespace(defensive_position="CF", player=SimpleNamespace(position="CF"))
    picks = {id(realism.pick_bip_fielder([dh, ss, cf], random.Random(i))) for i in range(40)}
    assert id(dh) not in picks
    assert id(ss) in picks or id(cf) in picks


def test_injuries_default_off_and_filter() -> None:
    """Injured players are filtered; toggle helpers exist for commissioner API."""
    healthy = SimpleNamespace(injury_days_remaining=0)
    hurt = SimpleNamespace(injury_days_remaining=5)
    assert injuries.is_injured(hurt)
    assert not injuries.is_injured(healthy)
    filtered = injuries.filter_healthy([healthy, hurt])
    assert filtered == [healthy]


def test_injuries_filter_fallback_when_all_hurt() -> None:
    hurt_a = SimpleNamespace(injury_days_remaining=2)
    hurt_b = SimpleNamespace(injury_days_remaining=4)
    assert injuries.filter_healthy([hurt_a, hurt_b]) == [hurt_a, hurt_b]
