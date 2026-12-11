"""Tests for nation quality, prestige, and legacy ranking helpers."""

from __future__ import annotations

from backend.legacy_ranking import split_placement_pot
from backend.nation_quality import (
    GDP_PC_WEIGHT,
    POP_WEIGHT,
    PROXIMITY_WEIGHT,
    STORED_WEIGHT,
    TOTAL_GDP_WEIGHT,
    club_league_qualities_by_nation,
    effective_quality,
    gdp_quality_factor,
    max_pot_for_quality,
    nationality_weights,
    population_quality_factor,
    proximity_quality_factor,
    tier_name_for_quality,
    total_gdp_quality_factor,
    touch_qualities_by_nation,
)
from backend.nation_ratings import k_factor_for_tournament
from backend.prestige import clamp_prestige, k_factor_for_prestige, pot_for_prestige


class _FakeTournament:
    def __init__(self, prestige: int, name: str = "Test Cup", abbreviation: str = "TC"):
        self.prestige = prestige
        self.name = name
        self.abbreviation = abbreviation
        self.type = "national"
        self.team_source = "national"


def test_quality_tier_map() -> None:
    assert max_pot_for_quality(0) == 20
    assert max_pot_for_quality(3) == 50
    assert max_pot_for_quality(6) == 80
    assert max_pot_for_quality(99) == 80
    assert max_pot_for_quality(-1) == 20
    assert tier_name_for_quality(0) == "Non-Existent"
    assert tier_name_for_quality(6) == "Elite"


def test_blend_weights_sum_to_one() -> None:
    assert STORED_WEIGHT == 0.60
    assert POP_WEIGHT == 0.10
    assert TOTAL_GDP_WEIGHT == 0.10
    assert GDP_PC_WEIGHT == 0.10
    assert PROXIMITY_WEIGHT == 0.10
    assert abs(
        STORED_WEIGHT + POP_WEIGHT + TOTAL_GDP_WEIGHT + GDP_PC_WEIGHT + PROXIMITY_WEIGHT - 1.0
    ) < 1e-9


def test_population_pull_when_quality_zero() -> None:
    """Large populations raise effective quality even when stored quality is 0."""
    tiny = effective_quality(stored_quality=0, population=50_000, proximity_qualities=[])
    huge = effective_quality(stored_quality=0, population=1_000_000_000, proximity_qualities=[])
    assert tiny <= huge
    assert population_quality_factor(1_000_000_000) > population_quality_factor(100_000)
    assert huge >= tiny


def test_gdp_pull_at_same_population() -> None:
    """Higher GDP/capita raises effective quality when population is held fixed."""
    low = effective_quality(
        stored_quality=0,
        population=10_000_000,
        gdp_per_capita=1_000,
        proximity_qualities=[],
    )
    high = effective_quality(
        stored_quality=0,
        population=10_000_000,
        gdp_per_capita=80_000,
        proximity_qualities=[],
    )
    assert gdp_quality_factor(80_000) > gdp_quality_factor(1_000)
    assert high >= low


def test_total_gdp_pull_at_same_ratio() -> None:
    """Higher total GDP raises effective quality when GDP/capita is held fixed."""
    low = effective_quality(
        stored_quality=0,
        population=1_000_000,
        gdp_per_capita=10_000,
        proximity_qualities=[],
    )
    high = effective_quality(
        stored_quality=0,
        population=100_000_000,
        gdp_per_capita=10_000,
        proximity_qualities=[],
    )
    assert total_gdp_quality_factor(100_000_000, 10_000) > total_gdp_quality_factor(1_000_000, 10_000)
    assert high >= low


def test_neighbor_boost_from_higher_quality() -> None:
    """A zero-quality nation next to an elite neighbor gets a proximity lift."""
    alone = effective_quality(stored_quality=0, population=1_000_000, proximity_qualities=[])
    near_elite = effective_quality(stored_quality=0, population=1_000_000, proximity_qualities=[6])
    assert near_elite > alone
    # 0.10 * (6 - 0) = 0.6 in the blend
    assert near_elite - alone >= 1


def test_proximity_floors_at_own_bq() -> None:
    """Isolated nations keep their own BQ in the proximity term (no island penalty)."""
    assert proximity_quality_factor(2, []) == 2.0
    assert proximity_quality_factor(2, [1, 0]) == 2.0


def test_touch_uses_continent_or_league_region() -> None:
    nations = [
        {"id": 1, "baseball_quality": 0, "league_region": "Pacific", "continent": "Oceania"},
        {"id": 2, "baseball_quality": 5, "league_region": "Europe", "continent": "Oceania"},
        {"id": 3, "baseball_quality": 6, "league_region": "Europe", "continent": "Europe"},
    ]
    touch = touch_qualities_by_nation(nations)
    assert 5 in touch[1]  # same continent as nation 2
    assert 5 in touch[3]  # same league region as nation 2


def test_club_league_proximity_from_shared_league() -> None:
    nations = [
        {"id": 1, "name": "Haiti", "baseball_quality": 0},
        {"id": 2, "name": "USA", "baseball_quality": 6},
    ]
    teams = [
        {"country": "Haiti", "league_id": 10},
        {"country": "USA", "league_id": 10},
    ]
    club = club_league_qualities_by_nation(nations, teams)
    assert club[1] == [6]


def test_nationality_weights_mix_quality_and_population() -> None:
    weights = nationality_weights([0, 0], [1_000, 100_000_000])
    assert weights[1] > weights[0]
    weights_q = nationality_weights([6, 0], [1_000, 1_000])
    assert weights_q[0] > weights_q[1]


def test_nationality_weights_factor_gdp() -> None:
    """Same pop and stored quality: higher GDP/capita gets more nationality weight."""
    weights = nationality_weights(
        [0, 0],
        [10_000_000, 10_000_000],
        gdp_per_capitas=[2_000, 60_000],
    )
    assert weights[1] > weights[0]


def test_prestige_k_and_pot() -> None:
    assert clamp_prestige(0) == 1
    assert clamp_prestige(11) == 10
    assert k_factor_for_prestige(1) == 18.4
    assert k_factor_for_prestige(10) == 40.0
    assert pot_for_prestige(1) == 40
    assert pot_for_prestige(10) == 400
    assert k_factor_for_tournament(_FakeTournament(10)) == 40.0
    assert k_factor_for_tournament(_FakeTournament(5)) == 28.0


def test_placement_pot_split_winner_half() -> None:
    # Champion, runner-up, two semis: sizes [1, 1, 2], pot 80
    awards = split_placement_pot(80, [1, 1, 2])
    assert awards[0] == [40]  # winner half
    assert awards[1] == [20]  # runner-up half of remaining
    # Last group splits remaining 20 evenly
    assert awards[2] == [10, 10]


def test_placement_pot_last_group_even() -> None:
    awards = split_placement_pot(100, [1, 1, 1, 4])
    assert awards[0] == [50]
    assert awards[1] == [25]
    assert awards[2] == [12]
    assert awards[3] == [4, 3, 3, 3]
    assert sum(sum(g) for g in awards) == 100


def test_legacy_floor_concept() -> None:
    awards = split_placement_pot(7, [1, 1, 3])
    assert all(p >= 0 for group in awards for p in group)
