"""World Cup Stage 3 pot allocation: 4×(1,2,2,3) + 2×(1,1,3,3)."""

from __future__ import annotations

from backend.seed_data import (
    WORLD_CUP_STAGE3_OPENING_SEED_ALLOCATION,
    world_cup_spec,
)
from backend.sim.multi_elim_bracket import (
    OPENING_SEED_WORLD_CUP_POTS,
    build_independent_double_elim_blueprint,
    opening_seeds_by_bracket,
    world_cup_pot_opening_seed_maps,
)


def _tier_of(seed: int) -> int:
    if 1 <= seed <= 8:
        return 1
    if 9 <= seed <= 16:
        return 2
    if 17 <= seed <= 24:
        return 3
    raise AssertionError(f"seed out of range: {seed}")


def test_world_cup_pot_maps_four_1223_and_two_1133() -> None:
    maps = world_cup_pot_opening_seed_maps()
    assert len(maps) == 6
    all_seeds = sorted(seed for seed_map in maps for seed in seed_map.values())
    assert all_seeds == list(range(1, 25))

    compositions = []
    for seed_map in maps:
        tiers = sorted(_tier_of(seed) for seed in seed_map.values())
        compositions.append(tuple(tiers))

    assert compositions.count((1, 2, 2, 3)) == 4
    assert compositions.count((1, 1, 3, 3)) == 2

    special = [seed_map for seed_map in maps if sorted(_tier_of(s) for s in seed_map.values()) == [1, 1, 3, 3]]
    special_ones = sorted(seed for seed_map in special for seed in seed_map.values() if _tier_of(seed) == 1)
    special_threes = sorted(seed for seed_map in special for seed in seed_map.values() if _tier_of(seed) == 3)
    # Lowest-ranked 1's and highest-ranked 3's
    assert special_ones == [5, 6, 7, 8]
    assert special_threes == [17, 18, 19, 20]


def test_world_cup_pot_blueprint_places_expected_bracket_seeds() -> None:
    blueprint = build_independent_double_elim_blueprint(
        bracket_count=6,
        teams_per_bracket=4,
        opening_seed_allocation=OPENING_SEED_WORLD_CUP_POTS,
    )
    by_bracket = opening_seeds_by_bracket(blueprint)
    assert by_bracket[0] == {1, 9, 10, 21}
    assert by_bracket[1] == {2, 11, 12, 22}
    assert by_bracket[2] == {3, 13, 14, 23}
    assert by_bracket[3] == {4, 15, 16, 24}
    assert by_bracket[4] == {5, 6, 17, 18}
    assert by_bracket[5] == {7, 8, 19, 20}


def test_world_cup_spec_stage3_uses_pot_allocation() -> None:
    stage3 = next(stage for stage in world_cup_spec()["stages"] if stage["stage_number"] == 3)
    assert stage3["config"]["opening_seed_allocation"] == WORLD_CUP_STAGE3_OPENING_SEED_ALLOCATION
    assert stage3["config"]["opening_seed_allocation"] == "world_cup_pots"
