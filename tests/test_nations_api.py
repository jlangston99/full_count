"""FILE GUIDE
This file checks how nations are grouped into league regions for the UI and
API. It verifies CSV mappings (Australia → Pacific, USA → Anglo America),
region list order, and that nation records include a league_region field.
"""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import Game, Nation, Team
from backend.region_data import league_region_for_nation_name, list_league_regions
from backend.seed import seed_database


# ---------------------------------------------------------------------------
# Region mapping from nation names
# ---------------------------------------------------------------------------

def test_league_region_for_nation_name_uses_csv_mapping():
    """Each sample nation should map to the league region defined in the CSV data."""
    # Plain: spot-check several countries against their expected regions
    assert league_region_for_nation_name("Australia") == "Pacific"
    assert league_region_for_nation_name("USA") == "Anglo America"
    assert league_region_for_nation_name("Japan") == "Eastern Asia"
    assert league_region_for_nation_name("Netherlands") == "Europe"
    assert league_region_for_nation_name("Holland") == "Europe"


def test_list_league_regions_matches_csv_order():
    """The region list API should return regions in the same order as the CSV file."""
    regions = list_league_regions()
    # Plain: first three regions should match the CSV ordering
    assert [region["name"] for region in regions][:3] == ["Pacific", "Eastern Asia", "Europe"]


# ---------------------------------------------------------------------------
# Nations and regions HTTP endpoints
# ---------------------------------------------------------------------------

def test_nations_api_omits_effective_quality_fields():
    """The nations API should hide effective quality; stored cap only."""
    seed_database()
    client = TestClient(app)

    response = client.get("/api/nations")
    assert response.status_code == 200
    nations = response.json()
    assert nations

    mexico = next(nation for nation in nations if nation["name"] == "Mexico")
    assert "effective_quality" not in mexico
    assert "effective_tier" not in mexico
    assert "effective_max_pot" not in mexico
    assert isinstance(mexico["baseball_quality"], int)
    assert 0 <= mexico["baseball_quality"] <= 6
    assert mexico["max_pot"] == 20 + 10 * mexico["baseball_quality"]

    detail = client.get(f"/api/nations/{mexico['id']}")
    assert detail.status_code == 200
    body = detail.json()
    assert "effective_quality" not in body
    assert "effective_max_pot" not in body
    assert body["max_pot"] == mexico["max_pot"]


def test_nations_api_includes_league_region():
    """The nations API should attach league_region separately from geographic region."""
    seed_database()
    client = TestClient(app)

    response = client.get("/api/nations")
    assert response.status_code == 200
    nations = response.json()
    assert nations

    australia = next(nation for nation in nations if nation["name"] == "Australia")
    # Plain: Australia should show Pacific as its league region, distinct from geographic region
    assert australia["league_region"] == "Pacific"
    assert australia["region"] != australia["league_region"]
    assert "wins" in australia
    assert "losses" in australia
    assert isinstance(australia["wins"], int)
    assert isinstance(australia["losses"], int)

    regions_response = client.get("/api/regions")
    assert regions_response.status_code == 200
    regions = regions_response.json()
    region_names = [region["name"] for region in regions]
    assert "Pacific" in region_names
    assert "Anglo America" in region_names
    assert "World" in region_names
    assert "Japan" in region_names
    kinds = {row.get("kind") for row in regions}
    assert "region" in kinds
    assert "country" in kinds


def test_nations_api_includes_career_intl_record_from_tournament_games():
    """Finalized national tournament games should populate wins/losses on /api/nations."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.postseason_seed import create_tournament_from_payload
        from backend.sim.tournament_entries import assemble_tournament_entries

        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        assert len(nations) >= 2
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Nations Record Cup",
                "type": "international",
                "team_source": "national",
                "season": 2098,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [nations[0].id, nations[1].id]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final",
                        "format": "single_elim",
                        "config": {"rounds": [{"round": 1, "games": 1}]},
                    }
                ],
            },
        )
        assemble_tournament_entries(db, tournament)
        home = db.scalar(select(Team).where(Team.country == nations[0].name, Team.league_id.is_(None)))
        away = db.scalar(select(Team).where(Team.country == nations[1].name, Team.league_id.is_(None)))
        assert home is not None and away is not None
        # Leave persisted Team.wins at 0 so the API must recompute from games.
        home.wins = 0
        home.losses = 0
        away.wins = 0
        away.losses = 0
        db.add(
            Game(
                league_id=None,
                tournament_id=tournament.id,
                home_team_id=home.id,
                away_team_id=away.id,
                date=date.today(),
                season=tournament.season,
                home_score=4,
                away_score=1,
                status="final",
                game_type="tournament",
            )
        )
        db.commit()
        home_name = nations[0].name
        away_name = nations[1].name
    finally:
        db.close()

    client = TestClient(app)
    response = client.get("/api/nations")
    assert response.status_code == 200
    by_name = {row["name"]: row for row in response.json()}
    assert by_name[home_name]["wins"] >= 1
    assert by_name[away_name]["losses"] >= 1
