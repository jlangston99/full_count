"""SIM-257: PATCH /api/players/{id}/skills saves ratings and rejects invalid ranges."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import Player, PlayerSkills
from backend.seed import reset_database

client = TestClient(app)


def setup_module() -> None:
    reset_database()


def _player_with_skills(*, max_pot: int = 80, position: str = "CF") -> tuple[int, int]:
    db = SessionLocal()
    try:
        player = Player(
            name="Skills Patch Tester",
            position=position,
            age=25,
            debut_age=20,
            peak_age=28,
            bats="R",
            throws="R",
            is_active=True,
            max_pot=max_pot,
        )
        db.add(player)
        db.flush()
        skills = PlayerSkills(
            player_id=player.id,
            season=2026,
            contact=50,
            power=50,
            eye=50,
            speed=50,
            defense=50,
            overall=50,
        )
        db.add(skills)
        db.commit()
        return player.id, skills.season
    finally:
        db.close()


def test_patch_skills_saves_and_reloads() -> None:
    player_id, season = _player_with_skills(max_pot=80)
    response = client.patch(
        f"/api/players/{player_id}/skills",
        json={
            "season": season,
            "contact": 72,
            "power": 61,
            "eye": 55,
            "speed": 48,
            "defense": 44,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["contact"] == 72
    assert body["power"] == 61
    assert body["defense"] == 44
    assert body["overall"] is not None

    detail = client.get(f"/api/players/{player_id}")
    assert detail.status_code == 200
    latest = detail.json()["skills_history"][0]
    assert latest["contact"] == 72
    assert latest["power"] == 61


def test_patch_skills_rejects_out_of_range_without_clamp() -> None:
    player_id, season = _player_with_skills(max_pot=60)
    response = client.patch(
        f"/api/players/{player_id}/skills",
        json={"season": season, "contact": 75},
    )
    assert response.status_code == 400
    assert "between 1 and 60" in response.json()["detail"]

    db = SessionLocal()
    try:
        row = db.scalar(
            select(PlayerSkills).where(
                PlayerSkills.player_id == player_id,
                PlayerSkills.season == season,
            )
        )
        assert row is not None
        assert row.contact == 50  # unchanged — no silent clamp
    finally:
        db.close()


def test_patch_skills_rejects_non_integer() -> None:
    player_id, season = _player_with_skills()
    response = client.patch(
        f"/api/players/{player_id}/skills",
        json={"season": season, "power": "not-a-number"},
    )
    assert response.status_code == 400
    assert "integer" in response.json()["detail"]
