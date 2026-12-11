"""Bulk sim end_stage during Euro tournament should return JSON, not crash."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import Tournament, TournamentStage
from backend.seed import reset_database


def test_bulk_end_stage_during_euro_group_returns_json() -> None:
    """Sim into Euro group play, then bulk end_stage must not 500 on tiebreaker recursion."""
    reset_database()
    client = TestClient(app)

    euro_group_active = False
    for _ in range(2000):
        state = client.get("/api/season/state").json()
        db = SessionLocal()
        try:
            euro = db.scalar(
                select(Tournament).where(
                    Tournament.abbreviation == "EURO",
                    Tournament.season == state["season"],
                )
            )
            if euro and euro.status == "in_progress":
                stage = db.scalar(
                    select(TournamentStage).where(
                        TournamentStage.tournament_id == euro.id,
                        TournamentStage.stage_number == 1,
                    )
                )
                if stage and stage.status == "in_progress":
                    euro_group_active = True
                    break
        finally:
            db.close()

        response = client.post("/api/sim/next-event")
        assert response.status_code == 200, response.text[:500]
        body = response.json()
        if body.get("needs_confirm"):
            confirm = client.post("/api/sim/offseason-confirm")
            assert confirm.status_code == 200, confirm.text[:500]

    assert euro_group_active, "Test setup failed: Euro group stage never became active"

    response = client.post("/api/sim/to-season-milestone", json={"milestone": "end_stage"})
    assert response.status_code == 200, response.text[:500]
    assert "application/json" in (response.headers.get("content-type") or "")
    payload = response.json()
    assert payload["milestone"] == "end_stage"
    assert payload["steps_advanced"] >= 0
