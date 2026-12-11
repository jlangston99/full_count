"""FILE GUIDE
This file checks that the game recognizes triple-elimination brackets as a
valid tournament format and that helper builders create the right stage shape
(team count, game length, and format name).
"""

from __future__ import annotations

from backend.seed_data import TOURNAMENT_STAGE_FORMATS, triple_elim_stage


# ---------------------------------------------------------------------------
# Triple-elimination format registration
# ---------------------------------------------------------------------------

def test_triple_elim_is_a_valid_stage_format() -> None:
    """Triple elimination is listed among the tournament formats the game accepts."""
    # Plain: the format name should appear in the master list of allowed stage types
    assert "triple_elim" in TOURNAMENT_STAGE_FORMATS


def test_triple_elim_stage_helper() -> None:
    """The triple-elim builder sets format, team count, and default series length correctly."""
    # Plain: build a 4-team triple-elim stage with 7-game series as the default
    stage = triple_elim_stage(stage_number=1, name="Main Bracket", team_count=4, games=7)
    # Plain: the returned stage should carry the right format and sizing fields
    assert stage["format"] == "triple_elim"
    assert stage["config"]["team_count"] == 4
    assert stage["config"]["default_games"] == 7
