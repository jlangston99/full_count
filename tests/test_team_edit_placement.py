"""SIM-30: Team Entity Edit division/subleague placement (offseason-only PATCH)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.main import app
from backend.models import CurrentSeasonState, LeagueDivision, Team
from backend.seed import reset_database


client = TestClient(app)


def _league_payload(name: str, abbreviation: str, teams: list[dict], **overrides):
    payload = {
        "name": name,
        "abbreviation": abbreviation,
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
        "teams": teams,
    }
    payload.update(overrides)
    return payload


def _alpha_payload():
    return _league_payload(
        "Placement Alpha",
        "PAL",
        [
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
        ],
    )


def _bravo_payload():
    return _league_payload(
        "Placement Bravo",
        "PBR",
        [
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
    )


def _set_phase(phase: str) -> None:
    with SessionLocal() as db:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = phase
        db.commit()


def _create_alpha() -> tuple[int, dict[str, dict], dict[str, dict]]:
    created = client.post("/api/leagues", json=_alpha_payload())
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]
    divisions = client.get(f"/api/leagues/{league_id}/divisions")
    assert divisions.status_code == 200
    divs = {d["name"]: d for d in divisions.json()["divisions"]}
    league = client.get(f"/api/leagues/{league_id}")
    by_abbr = {t["abbreviation"]: t for t in league.json()["teams"]}
    return league_id, by_abbr, divs


def test_team_placement_patch_offseason_happy_path() -> None:
    reset_database()
    _set_phase("offseason")
    _league_id, by_abbr, divs = _create_alpha()
    paris = by_abbr["PAR"]
    west = divs["West"]

    response = client.patch(
        f"/api/teams/{paris['id']}",
        json={"division_id": west["id"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["division_id"] == west["id"]
    assert body["subleague_id"] == west["subleague_id"]

    with SessionLocal() as db:
        team = db.get(Team, paris["id"])
        assert team is not None
        assert team.division_id == west["id"]
        assert team.subleague_id == west["subleague_id"]
        division = db.get(LeagueDivision, west["id"])
        assert division is not None
        assert division.league_id == team.league_id


def test_team_placement_rejects_cross_league_division() -> None:
    reset_database()
    _set_phase("offseason")
    _alpha_id, by_abbr, _alpha_divs = _create_alpha()
    bravo = client.post("/api/leagues", json=_bravo_payload())
    assert bravo.status_code == 200, bravo.text
    bravo_id = bravo.json()["id"]
    bravo_divs = client.get(f"/api/leagues/{bravo_id}/divisions")
    assert bravo_divs.status_code == 200
    foreign_east = next(d for d in bravo_divs.json()["divisions"] if d["name"] == "East")

    response = client.patch(
        f"/api/teams/{by_abbr['PAR']['id']}",
        json={"division_id": foreign_east["id"]},
    )
    assert response.status_code == 400
    assert "league" in response.json()["detail"].lower()

    with SessionLocal() as db:
        team = db.get(Team, by_abbr["PAR"]["id"])
        assert team is not None
        assert team.division_id != foreign_east["id"]


def test_team_placement_blocked_outside_offseason() -> None:
    reset_database()
    _set_phase("offseason")
    _league_id, by_abbr, divs = _create_alpha()
    _set_phase("league")

    response = client.patch(
        f"/api/teams/{by_abbr['PAR']['id']}",
        json={"division_id": divs["West"]["id"]},
    )
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "offseason" in detail.lower()


def test_team_branding_patch_still_works_outside_offseason() -> None:
    reset_database()
    _set_phase("offseason")
    _league_id, by_abbr, _divs = _create_alpha()
    original_division_id = by_abbr["PAR"]["division_id"]
    _set_phase("league")

    response = client.patch(
        f"/api/teams/{by_abbr['PAR']['id']}",
        json={"name": "Paris City", "abbreviation": "PAR"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Paris City"
    assert response.json()["division_id"] == original_division_id


def test_team_same_division_patch_ok_outside_offseason() -> None:
    reset_database()
    _set_phase("offseason")
    _league_id, by_abbr, _divs = _create_alpha()
    paris = by_abbr["PAR"]
    _set_phase("league")

    response = client.patch(
        f"/api/teams/{paris['id']}",
        json={"division_id": paris["division_id"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["division_id"] == paris["division_id"]
