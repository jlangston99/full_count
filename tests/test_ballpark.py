"""FILE GUIDE
This file checks ballparks and how they affect the game. Stadiums should seed
for club cities, hitter-friendly parks should produce more homers, big
tournaments should list host cities, and missing parks should use neutral
factors. It also checks special cases like the Haudenosaunee home park.
"""

from __future__ import annotations

import random

from backend.ballpark import NEUTRAL_PARK, ParkFactors, get_park_factors
from backend.ballpark_seed_data import BALLPARK_SEEDS, seed_ballparks
from backend.database import SessionLocal
from backend.models import Ballpark, Game, Tournament
from backend.seed import seed_database
from backend.sim.engine import resolve_pa
from backend.models import PlayerSkills
from sqlalchemy import func, select


# ---------------------------------------------------------------------------
# Mock players for park factor simulations
# ---------------------------------------------------------------------------

def _mock_batter() -> PlayerSkills:
    """Return a typical batter skill profile for plate-appearance tests."""
    return PlayerSkills(
        player_id=1,
        season=2000,
        contact=55,
        power=60,
        eye=50,
        speed=50,
        defense=50,
        overall=55,
    )


def _mock_pitcher_effective() -> dict[str, float]:
    """Return average pitcher effectiveness numbers for plate-appearance tests."""
    return {"velocity": 48.0, "control": 48.0, "stuff": 48.0, "stamina": 50.0, "defense": 50.0}


# ---------------------------------------------------------------------------
# Ballpark seed data
# ---------------------------------------------------------------------------

def test_ballparks_seeded_for_club_cities() -> None:
    """Every seeded ballpark entry should load into the database with correct details."""
    seed_database(force=True)
    db = SessionLocal()
    try:
        seed_ballparks(db)
        count = db.scalar(select(func.count(Ballpark.id)))
        # Plain: every TSV park plus the deliberately seeded Maltby Park.
        assert count == len(BALLPARK_SEEDS) + 1
        maltby = db.scalar(
            select(Ballpark).where(
                Ballpark.name == "Maltby Park",
                Ballpark.city == "Monroe",
                Ballpark.country == "USA",
            )
        )
        assert maltby is not None
        quito = db.scalar(
            select(Ballpark).where(Ballpark.city == "Quito", Ballpark.country == "Ecuador")
        )
        assert quito is not None
        assert quito.name == "Estadio Olímpico Atahualpa"
        assert quito.hr_factor == 142
        assert quito.rf_pole_ft == 325
        austin = db.scalar(
            select(Ballpark).where(Ballpark.city == "Austin", Ballpark.country == "USA")
        )
        assert austin is not None
        assert austin.name == "Texas Capitol Field"
        assert austin.hr_factor_lhb == 112
        hau_park = db.scalar(
            select(Ballpark).where(Ballpark.city == "Syracuse", Ballpark.country == "First Nations")
        )
        assert hau_park is not None
        assert hau_park.name == "NBT Bank Stadium"
        usa_park = db.scalar(
            select(Ballpark).where(Ballpark.city == "Syracuse", Ballpark.country == "USA")
        )
        assert usa_park is not None
        assert usa_park.name == "NBT Bank Stadium"
        # Plain: same stadium name but different country rows for First Nations vs USA
        assert usa_park.id != hau_park.id
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Park factors in simulation
# ---------------------------------------------------------------------------

def test_hitter_park_increases_extra_base_hits() -> None:
    """A park with higher home-run factors should produce more homers than a neutral park."""
    rng = random.Random(42)
    batter = _mock_batter()
    pitcher = _mock_pitcher_effective()
    defense = 0.55

    hr_only = ParkFactors(hr=100, hr_lhb=130, hr_rhb=100)
    hr_count = sum(
        1
        for i in range(8000)
        if resolve_pa(batter, pitcher, defense, random.Random(i + 1000), park=hr_only, bats="L") == "hr"
    )
    neutral_hr = sum(
        1
        for i in range(8000)
        if resolve_pa(batter, pitcher, defense, random.Random(i), park=NEUTRAL_PARK, bats="R") == "hr"
    )
    # Plain: hitter-friendly park should beat neutral over many plate appearances
    assert hr_count > neutral_hr


def test_altitude_increases_home_runs_without_a_capacity_factor() -> None:
    """Altitude is an extra engine factor. Capacity is not part of plate appearances."""
    from backend.ballpark import altitude_outcome_scales

    assert altitude_outcome_scales(100) == (1.0, 1.0, 1.0)
    assert altitude_outcome_scales(140)[0] == 1.4
    assert "capacity" not in ParkFactors.__dataclass_fields__

    batter = _mock_batter()
    pitcher = _mock_pitcher_effective()
    high = ParkFactors(altitude=140)
    neutral = NEUTRAL_PARK
    high_hr = sum(
        1
        for i in range(6000)
        if resolve_pa(batter, pitcher, 0.55, random.Random(i + 7), park=high, bats="R") == "hr"
    )
    neutral_hr = sum(
        1
        for i in range(6000)
        if resolve_pa(batter, pitcher, 0.55, random.Random(i + 7), park=neutral, bats="R") == "hr"
    )
    assert high_hr > neutral_hr


# ---------------------------------------------------------------------------
# Tournament host cities
# ---------------------------------------------------------------------------

def test_tournaments_have_host_cities() -> None:
    """Major international tournaments should list host cities; the GAC should not."""
    seed_database(force=True)
    db = SessionLocal()
    try:
        # WC is intentionally gated out of the seed until its 256-nation redesign (SIM-11).
        for abbr in ("WBC", "EURO"):
            tournament = db.scalar(select(Tournament).where(Tournament.abbreviation == abbr))
            assert tournament is not None, abbr
            assert tournament.host_cities
            assert len(tournament.host_cities) >= 2
        gac = db.scalar(select(Tournament).where(Tournament.abbreviation == "GAC"))
        assert gac is not None
        assert not gac.host_cities
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Run environment and venue resolution
# ---------------------------------------------------------------------------

def test_league_game_run_environment_stays_in_bounds() -> None:
    """Simulated league games should average a reasonable number of total runs per game."""
    seed_database(force=True)
    db = SessionLocal()
    try:
        from backend.sim.engine import simulate_game

        games = db.scalars(select(Game).where(Game.status == "scheduled", Game.league_id.isnot(None)).limit(120)).all()
        assert games
        rng = random.Random(99)
        total_runs: list[int] = []
        for game in games:
            result = simulate_game(db, game.id, rng=rng, write_logs=False, flush=False)
            total_runs.append(result["home_score"] + result["away_score"])
        avg = sum(total_runs) / len(total_runs)
        # Plain: average and max runs should stay within baseball-like bounds
        assert avg >= 2.5, avg
        assert avg <= 12.5, avg
        assert max(total_runs) <= 30, max(total_runs)
    finally:
        db.close()


def test_haudenosaunee_home_games_use_first_nations_ballpark() -> None:
    """Haudenosaunee home games in Syracuse should resolve to the First Nations ballpark row."""
    seed_database(force=True)
    db = SessionLocal()
    try:
        from backend.ballpark import get_ballpark, resolve_game_venue
        from backend.models import Game, Team

        hau = db.scalar(select(Team).where(Team.abbreviation == "HAU"))
        assert hau is not None
        game = db.scalar(
            select(Game).where(Game.home_team_id == hau.id, Game.league_id == hau.league_id).limit(1)
        )
        assert game is not None
        city, country = resolve_game_venue(db, game, hau)
        assert city == "Syracuse"
        assert country == "First Nations"
        park = get_ballpark(db, city, country)
        assert park is not None
        assert park.name == "NBT Bank Stadium"
    finally:
        db.close()


def test_missing_ballpark_uses_neutral_factors() -> None:
    """An unknown city should fall back to neutral park factors instead of crashing."""
    db = SessionLocal()
    try:
        factors = get_park_factors(db, "Nowhere", "Atlantis")
        assert factors == NEUTRAL_PARK
    finally:
        db.close()
