"""SIM-326: POST /api/teams reuses expansion and refuses mid-season."""

from __future__ import annotations

import itertools

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.database import SessionLocal
from backend.main import app
from backend.models import CurrentSeasonState, FranchiseEvent, Player, Team
from backend.seed import reset_database


client = TestClient(app)
_seq = itertools.count(1)


def _league_payload(name: str, abbreviation: str, region: str) -> dict:
    return {
        "name": name,
        "abbreviation": abbreviation,
        "region": region,
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": 20},
        "subleagues": [{"name": "Main", "divisions": [{"name": "East"}, {"name": "West"}]}],
        "teams": [
            {
                "name": f"{abbreviation} Home",
                "nick_name": "Hosts",
                "abbreviation": f"H{abbreviation[:2]}",
                "country": "Japan" if region == "Japan" else "Portugal",
                "city": "Osaka" if region == "Japan" else "Lisbon",
                "subleague": "Main",
                "division": "East",
            },
            {
                "name": f"{abbreviation} Away",
                "nick_name": "Guests",
                "abbreviation": f"A{abbreviation[:2]}",
                "country": "Japan" if region == "Japan" else "Spain",
                "city": "Kobe" if region == "Japan" else "Madrid",
                "subleague": "Main",
                "division": "West",
            },
        ],
    }


def _set_phase(phase: str) -> None:
    with SessionLocal() as db:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = phase
        db.commit()


def _create_league(region: str) -> tuple[int, dict[str, dict]]:
    n = next(_seq)
    created = client.post(
        "/api/leagues",
        json=_league_payload(f"Add Team League {n}", f"AT{n}", region),
    )
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]
    divisions = client.get(f"/api/leagues/{league_id}/divisions")
    assert divisions.status_code == 200, divisions.text
    divs = {row["name"]: row for row in divisions.json()["divisions"]}
    return league_id, divs


def setup_module() -> None:
    reset_database()
    _set_phase("offseason")


def test_post_team_adds_club_roster_and_expansion_audit() -> None:
    _set_phase("offseason")
    league_id, divs = _create_league("Europe")
    west = divs["West"]

    response = client.post(
        "/api/teams",
        json={
            "name": "Coimbra",
            "nick": "Scholars",
            "abbr": "COI",
            "city": "Coimbra",
            "country": "Portugal",
            "league_id": league_id,
            "division_id": west["id"],
            "acknowledge_mid_season": True,
            "color_primary": "#010101",
            "logo_path": "should-not-stick",
            "generate_roster": False,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    team_id = body["team_id"]
    assert body["event"]["event_type"] == "expansion"
    assert body["warning"] is None
    assert len(body["roster_added"]) >= 1

    listed = client.get("/api/teams")
    assert listed.status_code == 200
    match = next(row for row in listed.json() if row["id"] == team_id)
    assert match["name"] == "Coimbra"
    assert match["abbreviation"] == "COI"
    assert match["league_id"] == league_id
    assert match["city"] == "Coimbra"
    assert match["country"] == "Portugal"
    assert match["color_primary"] != "#010101"
    assert match.get("logo_path") != "should-not-stick"

    detail = client.get(f"/api/teams/{team_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["division_id"] == west["id"]

    with SessionLocal() as db:
        players = db.scalars(select(Player).where(Player.team_id == team_id)).all()
        assert len(players) >= 9
        events = db.scalars(
            select(FranchiseEvent).where(
                FranchiseEvent.team_id == team_id,
                FranchiseEvent.event_type == "expansion",
            )
        ).all()
        assert len(events) == 1


def test_single_country_region_defaults_country() -> None:
    _set_phase("offseason")
    league_id, divs = _create_league("Japan")
    response = client.post(
        "/api/teams",
        json={
            "name": "Sapporo",
            "nick_name": "Foxes",
            "abbreviation": "SAP",
            "city": "Sapporo",
            "league_id": league_id,
            "division_id": divs["East"]["id"],
        },
    )
    assert response.status_code == 200, response.text
    team_id = response.json()["team_id"]
    with SessionLocal() as db:
        team = db.get(Team, team_id)
        assert team is not None
        assert team.country == "Japan"


def test_multi_country_region_requires_country() -> None:
    _set_phase("offseason")
    league_id, divs = _create_league("Europe")
    response = client.post(
        "/api/teams",
        json={
            "name": "Braga",
            "nick_name": "Bats",
            "abbreviation": "BRG",
            "city": "Braga",
            "league_id": league_id,
            "division_id": divs["East"]["id"],
        },
    )
    assert response.status_code == 400, response.text
    assert "country" in response.json()["detail"]


def test_custom_region_with_one_nation_defaults_country() -> None:
    _set_phase("offseason")
    created_region = client.post(
        "/api/regions/custom",
        json={"name": "Solo Island", "nation_names": ["Iceland"]},
    )
    assert created_region.status_code == 200, created_region.text
    league_id, divs = _create_league("Solo Island")
    response = client.post(
        "/api/teams",
        json={
            "name": "Reykjavik",
            "nick_name": "Rooks",
            "abbreviation": "REY",
            "city": "Reykjavik",
            "league": league_id,
            "division": divs["West"]["id"],
        },
    )
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        team = db.get(Team, response.json()["team_id"])
        assert team is not None
        assert team.country == "Iceland"


def test_refuses_outside_offseason_without_bypass() -> None:
    _set_phase("offseason")
    league_id, divs = _create_league("Europe")
    _set_phase("league")
    with SessionLocal() as db:
        before = int(db.scalar(select(func.count(Team.id))) or 0)

    response = client.post(
        "/api/teams",
        json={
            "name": "Faro",
            "nick_name": "Gulls",
            "abbreviation": "FAR",
            "city": "Faro",
            "country": "Portugal",
            "league_id": league_id,
            "division_id": divs["East"]["id"],
            "acknowledge_mid_season": True,
        },
    )
    assert response.status_code == 400, response.text
    assert "offseason" in response.json()["detail"].lower()
    with SessionLocal() as db:
        after = int(db.scalar(select(func.count(Team.id))) or 0)
        assert after == before
    _set_phase("offseason")


def test_duplicate_abbreviation_in_league_is_rejected() -> None:
    _set_phase("offseason")
    league_id, divs = _create_league("Europe")
    payload = {
        "name": "Evora",
        "nick_name": "Owls",
        "abbreviation": "EVO",
        "city": "Evora",
        "country": "Portugal",
        "league_id": league_id,
        "division_id": divs["East"]["id"],
    }
    first = client.post("/api/teams", json=payload)
    assert first.status_code == 200, first.text
    second = client.post(
        "/api/teams",
        json={**payload, "name": "Evora Two", "city": "Beja"},
    )
    assert second.status_code == 400, second.text
    assert "EVO" in second.json()["detail"]
