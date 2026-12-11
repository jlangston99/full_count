"""SIM-27: Edit League structure & team placement (offseason-only PATCH)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import CurrentSeasonState, LeagueDivision, LeagueSubLeague, Team
from backend.seed import reset_database


client = TestClient(app)


def _base_league_payload(**overrides):
    payload = {
        "name": "Structure Edit League",
        "abbreviation": "SEL",
        "region": "Europe",
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": 20},
        "subleagues": [
            {
                "name": "Main",
                "divisions": [{"name": "East"}, {"name": "West"}],
            }
        ],
        "teams": [
            {
                "name": "Paris",
                "nick_name": "Lights",
                "abbreviation": "PAR",
                "country": "France",
                "subleague": "Main",
                "division": "East",
            },
            {
                "name": "Berlin",
                "nick_name": "Bears",
                "abbreviation": "BER",
                "country": "Germany",
                "subleague": "Main",
                "division": "West",
            },
            {
                "name": "Rome",
                "nick_name": "Wolves",
                "abbreviation": "ROM",
                "country": "Italy",
                "subleague": "Main",
                "division": "East",
            },
            {
                "name": "Madrid",
                "nick_name": "Suns",
                "abbreviation": "MAD",
                "country": "Spain",
                "subleague": "Main",
                "division": "West",
            },
        ],
    }
    payload.update(overrides)
    return payload


def _set_phase(phase: str) -> None:
    with SessionLocal() as db:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = phase
        db.commit()


def test_structure_placement_patch_offseason_happy_path() -> None:
    reset_database()
    _set_phase("offseason")
    created = client.post("/api/leagues", json=_base_league_payload())
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]

    divisions = client.get(f"/api/leagues/{league_id}/divisions")
    assert divisions.status_code == 200
    div_body = divisions.json()
    sub = div_body["subleagues"][0]
    east = next(d for d in div_body["divisions"] if d["name"] == "East")
    west = next(d for d in div_body["divisions"] if d["name"] == "West")

    league = client.get(f"/api/leagues/{league_id}")
    teams = league.json()["teams"]
    by_abbr = {t["abbreviation"]: t for t in teams}

    response = client.patch(
        f"/api/leagues/{league_id}",
        json={
            "subleagues": [
                {
                    "id": sub["id"],
                    "name": "Premier",
                    "divisions": [
                        {"id": east["id"], "name": "North"},
                        {"id": west["id"], "name": "South"},
                        {"name": "Central"},
                    ],
                }
            ],
            "teams": [
                {
                    "id": by_abbr["PAR"]["id"],
                    "subleague": "Premier",
                    "division": "North",
                },
                {
                    "id": by_abbr["BER"]["id"],
                    "subleague": "Premier",
                    "division": "South",
                },
                {
                    "id": by_abbr["ROM"]["id"],
                    "subleague": "Premier",
                    "division": "Central",
                },
                {
                    "id": by_abbr["MAD"]["id"],
                    "subleague": "Premier",
                    "division": "Central",
                },
            ],
        },
    )
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        subs = db.scalars(select(LeagueSubLeague).where(LeagueSubLeague.league_id == league_id)).all()
        assert len(subs) == 1
        assert subs[0].name == "Premier"
        divs = {
            d.name: d
            for d in db.scalars(select(LeagueDivision).where(LeagueDivision.league_id == league_id)).all()
        }
        assert set(divs) == {"North", "South", "Central"}
        rome = db.get(Team, by_abbr["ROM"]["id"])
        madrid = db.get(Team, by_abbr["MAD"]["id"])
        assert rome is not None and madrid is not None
        assert rome.division_id == divs["Central"].id
        assert madrid.division_id == divs["Central"].id


def test_structure_patch_blocked_outside_offseason() -> None:
    reset_database()
    _set_phase("offseason")
    created = client.post("/api/leagues", json=_base_league_payload(name="Locked Structure League", abbreviation="LSL"))
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]
    _set_phase("league")

    response = client.patch(
        f"/api/leagues/{league_id}",
        json={
            "subleagues": [{"name": "Main", "divisions": [{"name": "Only"}]}],
            "teams": [],
        },
    )
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "offseason" in detail.lower()
    assert "structure" in detail.lower()


def test_metadata_patch_still_works_outside_offseason() -> None:
    reset_database()
    _set_phase("offseason")
    created = client.post("/api/leagues", json=_base_league_payload(name="Meta League", abbreviation="MTL"))
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]
    _set_phase("league")

    response = client.patch(
        f"/api/leagues/{league_id}",
        json={"name": "Meta League Renamed", "prestige": 7},
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Meta League Renamed"
