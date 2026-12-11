"""FILE GUIDE
This file checks that double- and triple-elimination bracket blueprints are
built correctly: the right number of winners and losers bracket games, grand
final slots, and paths for losers to drop into the losers bracket.
"""

from __future__ import annotations

import math

from backend.sim.multi_elim_bracket import (
    bracket_round_label,
    build_double_elim_blueprint,
    build_triple_elim_blueprint,
    max_rounds_by_tree,
)


# ---------------------------------------------------------------------------
# Double-elimination blueprint shape
# ---------------------------------------------------------------------------

def test_double_elim_64_team_round_one_has_32_winners_matches() -> None:
    """A 64-team double-elim bracket starts with 32 games on the winners side."""
    blueprint = build_double_elim_blueprint(64)
    round_one = [slot for slot in blueprint.slots.values() if slot.tree == "W" and slot.round == 1]
    # Plain: half the field plays in round one on the winners bracket
    assert len(round_one) == 32


def test_double_elim_8_team_blueprint_has_winners_losers_and_grand_final() -> None:
    """An 8-team double-elim layout includes winners, losers, and a grand final slot."""
    blueprint = build_double_elim_blueprint(8)
    trees = {slot.tree for slot in blueprint.slots.values()}
    # Plain: all three bracket trees should exist
    assert trees == {"W", "L", "GF"}
    assert len([slot for slot in blueprint.slots.values() if slot.tree == "W"]) == 7
    assert len([slot for slot in blueprint.slots.values() if slot.tree == "L"]) == 6
    assert "GF-M1" in blueprint.slots
    assert len(blueprint.waves) >= 5


def test_winner_loser_feeds_exist_for_4_team_double_elim() -> None:
    """Losers from winners-bracket games should feed into named losers-bracket slots."""
    blueprint = build_double_elim_blueprint(4)
    w_r1_m1 = blueprint.slots["W-R1-M1"]
    # Plain: the loser of winners round 1 match 1 drops to losers round 1 match 1
    assert w_r1_m1.loser_to == "L-R1-M1"
    l_r1 = blueprint.slots["L-R1-M1"]
    assert l_r1.source_a.kind == "loser"
    assert l_r1.source_b.kind == "loser"


# ---------------------------------------------------------------------------
# Triple-elimination blueprint shape
# ---------------------------------------------------------------------------

def test_triple_elim_8_team_has_three_brackets() -> None:
    """An 8-team triple-elim layout has winners, two losers tiers, and a grand final."""
    blueprint = build_triple_elim_blueprint(8)
    trees = {slot.tree for slot in blueprint.slots.values()}
    assert "W" in trees
    assert "L1" in trees
    assert "L2" in trees
    assert "GF" in trees
    # Plain: L1 produces 6 two-loss teams → L2 has 5 live matches (not a cloned W-sized L tree).
    assert len([slot for slot in blueprint.slots.values() if slot.tree == "L1"]) == 6
    assert len([slot for slot in blueprint.slots.values() if slot.tree == "L2"]) == 5
    assert blueprint.slots["L1-R4-M1"].loser_to == "L2-R5-M1"


def test_triple_elim_4_team_l2_r1_is_bye_not_phantom() -> None:
    """4-team L2-R1 is fed by the single L1-R1 loser; the missing L1-R1-M2 is none."""
    blueprint = build_triple_elim_blueprint(4)
    slot = blueprint.slots["L2-R1-M1"]
    assert slot.source_a.kind == "loser" and slot.source_a.slot == "L1-R1-M1"
    assert slot.source_b.kind == "none"
    assert all(
        source.slot in blueprint.slots
        for source in (slot.source_a, slot.source_b)
        if source.kind in {"winner", "loser"} and source.slot
    )


# ---------------------------------------------------------------------------
# Round display names
# ---------------------------------------------------------------------------

def test_winners_round_labels_for_eight_team_bracket() -> None:
    """8-team winners: QF → SF → Winner Finals (multi-elim default)."""
    max_round = 3
    assert bracket_round_label("W", 1, max_round) == "Quarterfinals"
    assert bracket_round_label("W", 2, max_round) == "Semifinals"
    assert bracket_round_label("W", 3, max_round) == "Winner Finals"
    assert (
        bracket_round_label("W", 3, max_round, winners_finals_label="Finals") == "Finals"
    )


def test_losers_round_labels_for_sixteen_team_double_elim() -> None:
    """16-team losers has early numbered rounds then QF/SF/Finals."""
    blueprint = build_double_elim_blueprint(16)
    max_by_tree = max_rounds_by_tree(blueprint.slots)
    assert max_by_tree["L"] == 6
    assert bracket_round_label("L", 1, max_by_tree["L"]) == "Losers Round 1"
    assert bracket_round_label("L", 2, max_by_tree["L"]) == "Losers Round 2"
    assert bracket_round_label("L", 3, max_by_tree["L"]) == "Losers Round 3"
    assert bracket_round_label("L", 4, max_by_tree["L"]) == "Losers Quarterfinals"
    assert bracket_round_label("L", 5, max_by_tree["L"]) == "Losers Semifinals"
    assert bracket_round_label("L", 6, max_by_tree["L"]) == "Losers Finals"


def test_middle_and_losers_labels_for_triple_elim() -> None:
    """Triple-elim L1 uses Middle names; L2 uses Losers names; GF is Grand Finals."""
    blueprint = build_triple_elim_blueprint(8)
    max_by_tree = max_rounds_by_tree(blueprint.slots)
    assert bracket_round_label("L1", 1, max_by_tree["L1"]) == "Middle Round 1"
    assert bracket_round_label("L1", 2, max_by_tree["L1"]) == "Middle Bracket Quarterfinals"
    assert bracket_round_label("L1", 3, max_by_tree["L1"]) == "Middle Bracket Semifinals"
    assert bracket_round_label("L1", 4, max_by_tree["L1"]) == "Middle Bracket Finals"
    assert max_by_tree["L2"] == 5
    assert bracket_round_label("L2", 5, max_by_tree["L2"]) == "Losers Finals"
    assert bracket_round_label("GF", 1, max_by_tree["GF"]) == "Grand Finals"
    assert bracket_round_label("GF", 2, max_by_tree["GF"]) == "Grand Finals · Game 2"
