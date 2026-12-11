"""Independent multi-bracket double-elim used by World Cup stage 3."""

from __future__ import annotations

from backend.sim.multi_elim_bracket import (
    blueprint_for_format,
    build_independent_double_elim_blueprint,
)


def test_independent_double_elim_blueprint_stripes_seeds() -> None:
    blueprint = build_independent_double_elim_blueprint(bracket_count=6, teams_per_bracket=4)
    assert blueprint.team_count == 24
    assert blueprint.format == "double_elim"
    assert len(blueprint.grand_final_slots) == 12  # GF-M1 + GF-M2 per bracket

    opening_seeds: set[int] = set()
    for slot in blueprint.slots.values():
        for source in (slot.source_a, slot.source_b):
            if source.kind == "seed" and source.seed is not None:
                opening_seeds.add(source.seed)
    assert opening_seeds == set(range(1, 25))

    # Bracket 0 owns global seeds 1,7,13,19 under striped (legacy) allocation
    b0_seeds = {
        source.seed
        for key, slot in blueprint.slots.items()
        if key.startswith("B0-")
        for source in (slot.source_a, slot.source_b)
        if source.kind == "seed" and source.seed is not None
    }
    assert b0_seeds == {1, 7, 13, 19}


def test_blueprint_for_format_honors_independent_bracket_count() -> None:
    blueprint = blueprint_for_format(
        "double_elim",
        24,
        independent_bracket_count=6,
        teams_per_bracket=4,
    )
    assert blueprint.team_count == 24
    assert any(key.startswith("B3-") for key in blueprint.slots)
    assert len(blueprint.grand_final_slots) == 12


def test_contiguous_opening_seed_allocation() -> None:
    blueprint = build_independent_double_elim_blueprint(
        bracket_count=2,
        teams_per_bracket=4,
        opening_seed_allocation="contiguous",
    )
    b0_seeds = {
        source.seed
        for key, slot in blueprint.slots.items()
        if key.startswith("B0-")
        for source in (slot.source_a, slot.source_b)
        if source.kind == "seed" and source.seed is not None
    }
    b1_seeds = {
        source.seed
        for key, slot in blueprint.slots.items()
        if key.startswith("B1-")
        for source in (slot.source_a, slot.source_b)
        if source.kind == "seed" and source.seed is not None
    }
    assert b0_seeds == {1, 2, 3, 4}
    assert b1_seeds == {5, 6, 7, 8}
