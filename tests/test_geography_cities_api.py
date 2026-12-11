"""SIM-12: geography city catalog endpoint for searchable authoring selects."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.main import app
from backend.seed import seed_database
from backend.team_location import list_geography_cities


client = TestClient(app)


def setup_module() -> None:
    seed_database()


def test_list_geography_cities_filters_by_country_and_query() -> None:
    mexico = list_geography_cities(country="Mexico", country_abbreviations={"Mexico": "MEX"})
    assert mexico
    assert all(row["country"] == "Mexico" for row in mexico)
    assert any(row["city"] == "Mexico City" for row in mexico)
    assert mexico[0]["label"].endswith("MEX")

    matches = list_geography_cities(query="sydney", limit=20, country_abbreviations={"Australia": "AUS"})
    assert any(row["city"] == "Sydney" and row["country"] == "Australia" for row in matches)


def test_geography_cities_api_requires_scope() -> None:
    empty = client.get("/api/geography/cities")
    assert empty.status_code == 200
    assert empty.json() == []

    short = client.get("/api/geography/cities", params={"q": "a"})
    assert short.status_code == 200
    assert short.json() == []

    scoped = client.get("/api/geography/cities", params={"country": "Japan"})
    assert scoped.status_code == 200
    payload = scoped.json()
    assert payload
    assert all(row["country"] == "Japan" for row in payload)
    assert "label" in payload[0]

    searched = client.get("/api/geography/cities", params={"q": "tokyo", "limit": 20})
    assert searched.status_code == 200
    assert any(row["city"].lower().startswith("tokyo") for row in searched.json())
