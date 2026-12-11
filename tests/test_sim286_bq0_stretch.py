"""SIM-286: random-start (BQ=0) stretch, continuous max_pot, skill means."""

from __future__ import annotations

import random
import statistics

from backend.nation_quality import (
    continuous_blend_for_nation,
    continuous_max_pot_from_blend,
    max_pot_for_nation,
)
from backend.seed import random_hitter_skills
from backend.skill_draw import scaled_skill_draw


def test_bq0_stretch_below_or_equal_bq1_peer() -> None:
    """BQ=0 max_pot must not exceed the same socio at stored BQ=1."""
    cases = [
        {"population": 330_000_000, "gdp_per_capita": 70_000},  # USA-ish
        {"population": 125_000_000, "gdp_per_capita": 35_000},  # Japan-ish
        {"population": 500_000, "gdp_per_capita": 10_000},  # Maldives-ish
        {"population": 50_000, "gdp_per_capita": 5_000},  # micro-island
        {"population": 40_000_000, "gdp_per_capita": 2_000},  # mid/poor
    ]
    for socio in cases:
        pot0 = max_pot_for_nation(stored_quality=0, proximity_qualities=[0], **socio)
        pot1 = max_pot_for_nation(stored_quality=1, proximity_qualities=[0], **socio)
        assert pot0 <= pot1, f"BQ=0 pot {pot0} > BQ=1 pot {pot1} for {socio}"


def test_bq0_continuous_pot_separates_powers_from_islands() -> None:
    """Japan/USA-scale nations get higher continuous pot than Maldives/Samoa-scale."""
    usa = max_pot_for_nation(
        stored_quality=0,
        population=330_000_000,
        gdp_per_capita=70_000,
        proximity_qualities=[0],
    )
    japan = max_pot_for_nation(
        stored_quality=0,
        population=125_000_000,
        gdp_per_capita=35_000,
        proximity_qualities=[0],
    )
    maldives = max_pot_for_nation(
        stored_quality=0,
        population=500_000,
        gdp_per_capita=12_000,
        proximity_qualities=[0],
    )
    samoa = max_pot_for_nation(
        stored_quality=0,
        population=200_000,
        gdp_per_capita=4_000,
        proximity_qualities=[0],
    )
    assert usa > maldives
    assert japan > maldives
    assert usa > samoa
    assert japan != maldives
    # Continuous: not collapsed into the old 20/30/40 buckets only.
    pots = {usa, japan, maldives, samoa}
    assert len(pots) >= 3


def test_bq_ge_1_keeps_sim266_weights_continuous() -> None:
    """Stored BQ≥1 uses 60/10/10/10/10 continuous blend (no BQ=0 stretch)."""
    blend = continuous_blend_for_nation(
        stored_quality=3,
        population=10_000_000,
        gdp_per_capita=20_000,
        proximity_qualities=[3],
    )
    # With stored=3 dominating, blend should sit near 3 plus small socio.
    assert 2.5 <= blend <= 4.0
    assert max_pot_for_nation(
        stored_quality=3,
        population=10_000_000,
        gdp_per_capita=20_000,
        proximity_qualities=[3],
    ) == continuous_max_pot_from_blend(blend)


def test_skill_means_track_max_pot() -> None:
    """Scaled draws sit below the cap on average; full-cap means stay near legacy."""
    rng = random.Random(42)
    low_draws = [scaled_skill_draw(rng, 52, 12, max_pot=30) for _ in range(400)]
    high_draws = [scaled_skill_draw(rng, 52, 12, max_pot=80) for _ in range(400)]
    assert statistics.mean(low_draws) < 28
    assert statistics.mean(high_draws) > 45
    # Low-cap players are not almost-all pinned at the ceiling.
    pinned = sum(1 for v in low_draws if v >= 30) / len(low_draws)
    assert pinned < 0.55


def test_bq0_micro_population_ceiling() -> None:
    """Pop < 1M at BQ=0 cannot ride GDP/capita up to large-nation pots."""
    lux = max_pot_for_nation(
        stored_quality=0,
        population=600_000,
        gdp_per_capita=120_000,
        proximity_qualities=[0],
    )
    usa = max_pot_for_nation(
        stored_quality=0,
        population=330_000_000,
        gdp_per_capita=70_000,
        proximity_qualities=[0],
    )
    niue = max_pot_for_nation(
        stored_quality=0,
        population=1_400,
        gdp_per_capita=8_000,
        proximity_qualities=[0],
    )
    assert lux < usa
    assert lux <= 26
    assert niue <= 24
    assert niue < lux


def test_hitter_skills_not_roster_identical_across_pots() -> None:
    """Different continuous pots produce different typical overall strength."""
    rng_a = random.Random(7)
    rng_b = random.Random(7)
    strong = [random_hitter_skills(rng_a, max_pot=44)["overall"] for _ in range(80)]
    weak = [random_hitter_skills(rng_b, max_pot=24)["overall"] for _ in range(80)]
    assert statistics.mean(strong) > statistics.mean(weak) + 5
