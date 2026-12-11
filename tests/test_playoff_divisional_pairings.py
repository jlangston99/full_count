"""FILE GUIDE
Division-aware playoff pairing: avoid / encourage, sequential lowest-seed fallback.
Plain: 4-team 3-from-one-div with #1 from that div is 1v4 / 2v3, not a 1v3 swap.
"""

from __future__ import annotations

from types import SimpleNamespace

from backend.sim.playoff_bracket import (
    division_aware_bracket_pairings,
    divisional_pairing_mode,
    standard_bracket_pairings,
)


def _team(seed: int, division_id: int) -> SimpleNamespace:
    return SimpleNamespace(id=seed, division_id=division_id, seed=seed)


def _ids(pairings: list[tuple[SimpleNamespace, SimpleNamespace]]) -> list[tuple[int, int]]:
    return [(home.id, away.id) for home, away in pairings]


def test_avoid_four_team_three_from_one_division_gives_one_the_lowest_seed() -> None:
    """1=A, 2=B, 3=A, 4=A → 1v4 2v3 (1v3 2v4 is also all-divisional for seed 1)."""
    teams = [_team(1, 1), _team(2, 2), _team(3, 1), _team(4, 1)]
    assert _ids(division_aware_bracket_pairings(teams, mode="avoid")) == [(1, 4), (2, 3)]


def test_avoid_picks_non_divisional_lowest_when_available() -> None:
    """1=A, 2=B, 3=B, 4=A → seed 1 can take 3 (not A) instead of 4."""
    teams = [_team(1, 1), _team(2, 2), _team(3, 2), _team(4, 1)]
    assert _ids(division_aware_bracket_pairings(teams, mode="avoid")) == [(1, 3), (2, 4)]


def test_off_uses_standard_one_versus_lowest() -> None:
    teams = [_team(1, 1), _team(2, 2), _team(3, 2), _team(4, 1)]
    assert _ids(division_aware_bracket_pairings(teams, mode=None)) == [(1, 4), (2, 3)]
    assert _ids(standard_bracket_pairings(teams)) == [(1, 4), (2, 3)]


def test_encourage_four_team_inverse_of_avoid() -> None:
    """1=A, 2=B, 3=A, 4=B → encourage 1v3 2v4; avoid would be 1v4 2v3."""
    teams = [_team(1, 1), _team(2, 2), _team(3, 1), _team(4, 2)]
    assert _ids(division_aware_bracket_pairings(teams, mode="encourage")) == [(1, 3), (2, 4)]
    assert _ids(division_aware_bracket_pairings(teams, mode="avoid")) == [(1, 4), (2, 3)]


def test_encourage_falls_back_to_lowest_seed_when_none_are_divisional() -> None:
    teams = [_team(1, 1), _team(2, 2), _team(3, 2), _team(4, 2)]
    assert _ids(division_aware_bracket_pairings(teams, mode="encourage")) == [(1, 4), (2, 3)]


def test_avoid_eight_team_sequential_lowest_non_divisional() -> None:
    """Seed 2 takes 6 instead of 7 because 7 is the same division after 1 took 8."""
    teams = [
        _team(1, 1),
        _team(2, 2),
        _team(3, 3),
        _team(4, 4),
        _team(5, 1),
        _team(6, 1),
        _team(7, 2),
        _team(8, 3),
    ]
    assert _ids(division_aware_bracket_pairings(teams, mode="avoid")) == [
        (1, 8),
        (2, 6),
        (3, 7),
        (4, 5),
    ]
    assert _ids(standard_bracket_pairings(teams)) == [(1, 8), (2, 7), (3, 6), (4, 5)]


def test_avoid_eight_team_all_bottom_half_same_division_uses_lowest_seed() -> None:
    teams = [
        _team(1, 1),
        _team(2, 2),
        _team(3, 2),
        _team(4, 2),
        _team(5, 1),
        _team(6, 1),
        _team(7, 1),
        _team(8, 1),
    ]
    assert _ids(division_aware_bracket_pairings(teams, mode="avoid")) == [
        (1, 8),
        (2, 7),
        (3, 6),
        (4, 5),
    ]


def test_divisional_pairing_mode_avoid_wins_if_both_flags_set() -> None:
    assert divisional_pairing_mode({"avoid_divisional_matchups": True}) == "avoid"
    assert divisional_pairing_mode({"encourage_divisional_matchups": True}) == "encourage"
    assert (
        divisional_pairing_mode(
            {"avoid_divisional_matchups": True, "encourage_divisional_matchups": True}
        )
        == "avoid"
    )
    assert divisional_pairing_mode({}) is None
