"""Tests for hiding dev/test tournaments from player-facing API responses."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.database import SessionLocal
from backend.main import app
from backend.models import Tournament
from backend.postseason_seed import repair_test_tournament_artifacts
from backend.seed import seed_database
from backend.test_artifacts import is_test_tournament


def test_is_test_tournament_detects_debug_and_sort_test_names() -> None:
    assert is_test_tournament(Tournament(name="Euro Debug", season=2000, phase="intl_phase_i", type="international"))
    assert is_test_tournament(Tournament(name="Sort Test GAC", season=2026, phase="gac", type="gac"))
    assert is_test_tournament(Tournament(name="Bracket Test", season=2000, phase="postseason", type="international"))
    assert is_test_tournament(Tournament(name="Delete Bulk A", season=2000, phase="postseason", type="international"))
    assert is_test_tournament(Tournament(name="t", season=2000, phase="postseason", type="international"))
    assert is_test_tournament(Tournament(name="Future Test Cup", season=2090, phase="postseason", type="international"))
    assert is_test_tournament(Tournament(name="SIM322 Disposable Reorder", season=2010, phase="intl_phase_i", type="international"))
    assert not is_test_tournament(Tournament(name="The Euro", season=2000, phase="intl_phase_ii", type="international"))
    assert not is_test_tournament(Tournament(name="World Baseball Classic", season=2000, phase="intl_phase_iii", type="international"))


def test_list_tournaments_excludes_test_artifacts() -> None:
    seed_database()
    db = SessionLocal()
    try:
        db.add(
            Tournament(
                name="Euro Debug",
                type="international",
                season=2000,
                phase="intl_phase_i",
                status="active",
                stage_count=1,
                is_recurring=False,
            )
        )
        db.commit()
    finally:
        db.close()

    client = TestClient(app)
    response = client.get("/api/tournaments")
    assert response.status_code == 200
    names = {row["name"] for row in response.json()}
    assert "Euro Debug" not in names
    assert "The Euro" in names


def test_repair_test_tournament_artifacts_removes_debug_tournaments() -> None:
    seed_database()
    db = SessionLocal()
    try:
        db.add(
            Tournament(
                name="Euro Debug",
                type="international",
                season=2000,
                phase="intl_phase_i",
                status="active",
                stage_count=1,
                is_recurring=False,
            )
        )
        db.commit()
        assert repair_test_tournament_artifacts(db) is True
        db.commit()
        remaining = db.query(Tournament).filter(Tournament.name == "Euro Debug").count()
        assert remaining == 0
    finally:
        db.close()
