"""FILE GUIDE
SIM-382 nested region taxonomy + confirm-location API.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.enums import LeagueRegion
from backend.main import app
from backend.region_data import league_region_by_nation_name, list_league_regions
from backend.region_taxonomy import (
    LEAF_CARIBBEAN,
    LEAF_CENTRAL_AMERICA,
    LEAF_LABELS,
    LEAF_MIDDLE_EAST,
    LEAF_NORTH_AMERICA,
    LEAF_PACIFIC,
    LEAF_SE_ASIA,
    LEAF_SOUTH_AMERICA,
    default_leaf_for_nation,
    reset_taxonomy_to_defaults,
)
from backend.seed import seed_database


def setup_function():
    reset_taxonomy_to_defaults()


def test_taxonomy_tree_and_default_placements():
    seed_database()
    client = TestClient(app)
    reset_taxonomy_to_defaults()

    response = client.get("/api/regions/taxonomy")
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["tree"]["id"] == "world"
    assert body["tree"]["label"] == "World"
    assert body["confirmed"] is False
    assert body["league_region_unchanged"] is True

    leaf_ids = {leaf["id"] for leaf in body["leaves"]}
    assert leaf_ids == set(LEAF_LABELS)
    assert all(label in {leaf["label"] for leaf in body["leaves"]} for label in LEAF_LABELS.values())

    by_id = {leaf["id"]: leaf for leaf in body["leaves"]}
    assert "USA" in by_id[LEAF_NORTH_AMERICA]["nation_names"]
    assert "Mexico" in by_id[LEAF_CENTRAL_AMERICA]["nation_names"]
    assert "Cuba" in by_id[LEAF_CARIBBEAN]["nation_names"]
    assert "Brazil" in by_id[LEAF_SOUTH_AMERICA]["nation_names"]
    assert "Guyana" in by_id[LEAF_SOUTH_AMERICA]["nation_names"]
    assert "Japan" in by_id["asia"]["nation_names"]
    assert "Saudi Arabia" in by_id[LEAF_MIDDLE_EAST]["nation_names"]
    assert "Thailand" in by_id[LEAF_SE_ASIA]["nation_names"]
    assert "Australia" in by_id[LEAF_PACIFIC]["nation_names"]
    assert "France" in by_id["europe"]["nation_names"]
    assert "Nigeria" in by_id["africa"]["nation_names"]

    # Every mapped CSV nation lands in exactly one leaf.
    assigned = [name for leaf in body["leaves"] for name in leaf["nation_names"]]
    assert len(assigned) == len(set(assigned))
    mapped = set(league_region_by_nation_name())
    assert mapped.issubset(set(assigned) | set(body["unassigned"]))


def test_move_and_confirm_does_not_change_league_regions():
    seed_database()
    client = TestClient(app)
    reset_taxonomy_to_defaults()

    before_builtins = list_league_regions()
    before_usa_league = league_region_by_nation_name().get("USA")

    moved = client.post(
        "/api/regions/taxonomy/move",
        json={"nation_name": "USA", "leaf_id": LEAF_CARIBBEAN},
    )
    assert moved.status_code == 200, moved.text
    body = moved.json()
    assert body["confirmed"] is False
    caribbean = next(leaf for leaf in body["leaves"] if leaf["id"] == LEAF_CARIBBEAN)
    north = next(leaf for leaf in body["leaves"] if leaf["id"] == LEAF_NORTH_AMERICA)
    assert "USA" in caribbean["nation_names"]
    assert "USA" not in north["nation_names"]

    confirmed = client.post("/api/regions/taxonomy/confirm", json={"confirmed": True})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["confirmed"] is True
    assert confirmed.json()["confirmed_at"]

    # Coarse LeagueRegion catalog / nation mapping unchanged.
    assert list_league_regions() == before_builtins
    assert league_region_by_nation_name().get("USA") == before_usa_league
    assert before_usa_league == LeagueRegion.ANGLO_AMERICA.value

    catalog = client.get("/api/regions")
    assert catalog.status_code == 200
    names = {row["name"] for row in catalog.json() if row.get("kind") == "region"}
    for member in LeagueRegion:
        if member is LeagueRegion.WORLD:
            continue
        assert member.value in names

    reset = client.post("/api/regions/taxonomy/reset")
    assert reset.status_code == 200
    assert reset.json()["confirmed"] is False
    north_after = next(leaf for leaf in reset.json()["leaves"] if leaf["id"] == LEAF_NORTH_AMERICA)
    assert "USA" in north_after["nation_names"]


def test_default_leaf_splits():
    assert default_leaf_for_nation("Mexico") == LEAF_CENTRAL_AMERICA
    assert default_leaf_for_nation("Cuba") == LEAF_CARIBBEAN
    assert default_leaf_for_nation("Thailand") == LEAF_SE_ASIA
    assert default_leaf_for_nation("Australia") == LEAF_PACIFIC
    assert default_leaf_for_nation("India") == "asia"
    assert default_leaf_for_nation("Israel") == LEAF_MIDDLE_EAST
