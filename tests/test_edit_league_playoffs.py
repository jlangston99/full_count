"""FILE GUIDE
Tests for PATCH /api/leagues playoff config (SIM-29): offseason edit + non-offseason block.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import CurrentSeasonState, QualifierSpot, Tournament, TournamentStage
from backend.seed import reset_database


client = TestClient(app)


def _base_league_payload(**overrides):
    payload = {
        "name": "Playoff Edit League",
        "abbreviation": "PEL",
        "region": "Europe",
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": 162},
        "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
        "teams": [
            {
                "name": "Paris",
                "nick_name": "Lights",
                "abbreviation": "PAR",
                "country": "France",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Berlin",
                "nick_name": "Bears",
                "abbreviation": "BER",
                "country": "Germany",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Rome",
                "nick_name": "Wolves",
                "abbreviation": "ROM",
                "country": "Italy",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Madrid",
                "nick_name": "Suns",
                "abbreviation": "MAD",
                "country": "Spain",
                "subleague": "Main",
                "division": "Main",
            },
        ],
    }
    payload.update(overrides)
    return payload


def _set_phase(phase: str) -> None:
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = phase
        db.commit()
    finally:
        db.close()


def test_patch_playoff_config_in_offseason() -> None:
    reset_database()
    create = client.post("/api/leagues", json=_base_league_payload())
    assert create.status_code == 200, create.text
    league_id = create.json()["id"]

    _set_phase("offseason")
    response = client.patch(
        f"/api/leagues/{league_id}",
        json={
            "playoff": {
                "enabled": True,
                "mode": "top_n",
                "top_n": 4,
                "series_length": 5,
                "avoid_divisional_matchups": False,
            }
        },
    )
    assert response.status_code == 200, response.text

    detail = client.get(f"/api/leagues/{league_id}")
    assert detail.status_code == 200
    playoff = detail.json()["playoff"]
    assert playoff["enabled"] is True
    assert playoff["mode"] == "top_n"
    assert playoff["top_n"] == 4
    assert playoff["series_length"] == 5

    db = SessionLocal()
    try:
        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league_id,
                Tournament.type == "postseason_i",
                Tournament.is_recurring.is_(True),
            )
        )
        assert tournament is not None
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        assert stage.config.get("rounds")[0]["games"] == 5
    finally:
        db.close()


def test_patch_playoff_blocked_outside_offseason() -> None:
    reset_database()
    create = client.post(
        "/api/leagues",
        json=_base_league_payload(
            playoff={"enabled": True, "mode": "top_n", "top_n": 4, "series_length": 7}
        ),
    )
    assert create.status_code == 200, create.text
    league_id = create.json()["id"]

    _set_phase("league")
    response = client.patch(
        f"/api/leagues/{league_id}",
        json={
            "playoff": {
                "enabled": True,
                "mode": "top_n",
                "top_n": 8,
                "series_length": 3,
            }
        },
    )
    assert response.status_code == 400, response.text
    assert "offseason" in response.json()["detail"].lower()

    detail = client.get(f"/api/leagues/{league_id}")
    assert detail.json()["playoff"]["top_n"] == 4
    assert detail.json()["playoff"]["series_length"] == 7


def test_patch_disable_playoffs_in_offseason() -> None:
    reset_database()
    create = client.post(
        "/api/leagues",
        json=_base_league_payload(
            playoff={"enabled": True, "mode": "top_n", "top_n": 4, "series_length": 7}
        ),
    )
    assert create.status_code == 200, create.text
    league_id = create.json()["id"]

    _set_phase("offseason")
    response = client.patch(f"/api/leagues/{league_id}", json={"playoff": {"enabled": False}})
    assert response.status_code == 200, response.text

    detail = client.get(f"/api/leagues/{league_id}")
    assert detail.json()["playoff"]["enabled"] is False

    db = SessionLocal()
    try:
        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league_id,
                Tournament.type == "postseason_i",
            )
        )
        assert tournament is not None
        assert tournament.is_recurring is False
    finally:
        db.close()


def test_patch_gac_table_berth_without_playoffs() -> None:
    reset_database()
    create = client.post("/api/leagues", json=_base_league_payload())
    assert create.status_code == 200, create.text
    league_id = create.json()["id"]

    detail = client.get(f"/api/leagues/{league_id}")
    assert detail.json()["playoff"]["enabled"] is False
    assert detail.json()["playoff"]["gac_berth"]["enabled"] is False

    _set_phase("offseason")
    response = client.patch(
        f"/api/leagues/{league_id}",
        json={"playoff": {"enabled": False, "gac_berth": {"enabled": True, "spots": 1}}},
    )
    assert response.status_code == 200, response.text

    playoff = client.get(f"/api/leagues/{league_id}").json()["playoff"]
    assert playoff["enabled"] is False
    assert playoff["gac_berth"]["enabled"] is True
    assert playoff["gac_berth"]["spots"] == 1

    db = SessionLocal()
    try:
        spot = db.scalar(
            select(QualifierSpot).where(
                QualifierSpot.source_league_id == league_id,
                QualifierSpot.source_tournament_id.is_(None),
            )
        )
        assert spot is not None
        assert spot.qualifier_type == "league_champion"
        gac = db.get(Tournament, spot.target_tournament_id)
        assert gac is not None
        assert gac.type == "gac"
        playoff_tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league_id,
                Tournament.type == "postseason_i",
            )
        )
        assert playoff_tournament is None
    finally:
        db.close()


def test_create_league_gac_table_berth_without_playoffs() -> None:
    reset_database()
    create = client.post(
        "/api/leagues",
        json=_base_league_payload(
            playoff={"enabled": False, "gac_berth": {"enabled": True, "spots": 2}}
        ),
    )
    assert create.status_code == 200, create.text
    league_id = create.json()["id"]

    playoff = client.get(f"/api/leagues/{league_id}").json()["playoff"]
    assert playoff["enabled"] is False
    assert playoff["gac_berth"]["enabled"] is True
    assert playoff["gac_berth"]["spots"] == 2

    db = SessionLocal()
    try:
        spot = db.scalar(
            select(QualifierSpot).where(
                QualifierSpot.source_league_id == league_id,
                QualifierSpot.source_tournament_id.is_(None),
            )
        )
        assert spot is not None
        assert spot.qualifier_type == "league_top_n"
        assert spot.spots == 2
    finally:
        db.close()
