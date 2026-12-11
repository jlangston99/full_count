"""FILE GUIDE
This file checks how many bracket rounds a single-elimination tournament needs.
It covers brackets with play-in games (where top seeds get byes) and full
16-team brackets with no play-in round.
"""

from backend.sim.tournament_engine import _ensure_play_in_byes, _single_elim_total_rounds


# ---------------------------------------------------------------------------
# Round counts with and without play-in byes
# ---------------------------------------------------------------------------

def test_single_elim_total_rounds_with_play_in_byes() -> None:
    """A 12-team bracket with 4 byes needs a play-in round plus three main rounds (four total)."""
    # Plain: 12 teams, top 4 skip the first round — expect 4 play-in games, then an 8-team bracket
    config = {"play_in_byes": 4, "team_count": 12}
    # Plain: total scheduled rounds should be play-in plus three bracket rounds
    assert _single_elim_total_rounds(config, entry_count=12) == 4


def test_single_elim_total_rounds_without_play_in() -> None:
    """A straight 16-team single-elim bracket needs four rounds with no play-in."""
    # Plain: every team plays round one — four rounds to crown a champion from 16
    assert _single_elim_total_rounds({"team_count": 16}, entry_count=16) == 4


def test_wwf_82_bye_correction_keeps_seven_rounds() -> None:
    """SIM-525: authored byes that overshoot power-of-2 padding must not invent round 8."""
    config = {"team_count": 82, "play_in_byes": 48}
    assert _ensure_play_in_byes(config, 82) == 46
    assert _single_elim_total_rounds(config, entry_count=82) == 7
    config_ok = {"team_count": 82, "play_in_byes": 46}
    assert _ensure_play_in_byes(config_ok, 82) == 46
    assert _single_elim_total_rounds(config_ok, entry_count=82) == 7
