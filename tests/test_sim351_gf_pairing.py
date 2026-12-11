"""SIM-351: grand finals loss-based pairing for 3+ teams."""

from __future__ import annotations

from backend.sim.multi_elim_sim import pick_grand_finals_pairing


def test_gf_opener_picks_two_teams_with_most_losses() -> None:
    """Game 1: two highest-loss finalists (classic W=0, M=1, L=2 → M vs L)."""
    losses = {"10": 0, "20": 1, "30": 2}
    pair = pick_grand_finals_pairing([10, 20, 30], losses)
    assert pair is not None
    assert set(pair) == {20, 30}
    assert 10 not in pair


def test_gf_opener_four_teams_picks_top_two_losses() -> None:
    losses = {"1": 0, "2": 1, "3": 2, "4": 2}
    pair = pick_grand_finals_pairing([1, 2, 3, 4], losses)
    assert pair is not None
    assert set(pair) == {3, 4}


def test_gf_after_opener_loser_faces_next_most_losses_not_winner() -> None:
    """Game 2: loser of game 1 + most losses among teams that are not the winner.

    AMRC-style: L(2) beat M(1) → M now at 2; next is M vs W(0), not an M/L rematch.
    """
    losses = {"10": 0, "20": 2, "30": 2}
    pair = pick_grand_finals_pairing(
        [10, 20, 30],
        losses,
        prior_winner_id=30,
        prior_loser_id=20,
    )
    assert pair == (20, 10)


def test_gf_when_prior_loser_eliminated_two_left_they_play() -> None:
    """After L is eliminated, only W and M remain → they play each other."""
    losses = {"10": 0, "20": 1, "30": 3}
    pair = pick_grand_finals_pairing(
        [10, 20],
        losses,
        prior_winner_id=20,
        prior_loser_id=30,
    )
    assert pair is not None
    assert set(pair) == {10, 20}


def test_gf_three_plus_alive_after_elimination_reseeds_by_losses() -> None:
    """If prior loser is out but 3+ remain, pick the two with most losses again."""
    losses = {"1": 0, "2": 1, "3": 2, "4": 3}
    pair = pick_grand_finals_pairing(
        [1, 2, 3],
        losses,
        prior_winner_id=3,
        prior_loser_id=4,
    )
    assert pair is not None
    assert set(pair) == {2, 3}


def test_gf_n_game_loser_plus_sitting_highest_loss() -> None:
    """N game with 4 alive: loser faces highest-loss team that is not the winner."""
    losses = {"1": 0, "2": 1, "3": 2, "4": 1}
    # Prior: 3 beat 4. Alive all four. Next: loser 4 + most losses among {1,2} → 2.
    pair = pick_grand_finals_pairing(
        [1, 2, 3, 4],
        losses,
        prior_winner_id=3,
        prior_loser_id=4,
    )
    assert pair == (4, 2)


def test_gf_two_alive_ignore_prior_and_pair_them() -> None:
    losses = {"7": 0, "8": 2}
    pair = pick_grand_finals_pairing(
        [7, 8],
        losses,
        prior_winner_id=8,
        prior_loser_id=9,
    )
    assert pair is not None
    assert set(pair) == {7, 8}


def test_gf_pairing_stable_tiebreak_by_team_id() -> None:
    """Equal losses: lower team id sorts after higher-loss peers, stable among ties."""
    losses = {"5": 2, "8": 2, "1": 0}
    pair = pick_grand_finals_pairing([5, 8, 1], losses)
    assert pair == (5, 8)
