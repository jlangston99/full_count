"""SIM-508: /api/results/latest returns a bounded, save-scoped digest."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.database import SessionLocal, init_db, rebind_engine
from backend.main import app
from backend.models import SimulationJob, SimulationResult


@pytest.fixture()
def client():
    # Isolate from the shared session test DB seeded by app lifespan.
    rebind_engine(memory=True)
    init_db()
    with TestClient(app) as test_client:
        # Lifespan seeds a start-of-season row; clear for deterministic digest tests.
        with SessionLocal() as db:
            db.query(SimulationResult).delete()
            db.query(SimulationJob).delete()
            db.commit()
        yield test_client
    with SessionLocal() as db:
        db.query(SimulationResult).delete()
        db.query(SimulationJob).delete()
        db.commit()


def test_latest_digest_empty_world_returns_null(client):
    response = client.get("/api/results/latest")
    assert response.status_code == 200
    assert response.json() is None


def test_latest_digest_scopes_to_latest_completed_job(client):
    base = datetime.now(timezone.utc)
    with SessionLocal() as db:
        older_job = SimulationJob(
            job_type="advance_days",
            status="completed",
            result_payload={
                "highlights": [{"headline": "Old job headline", "game_id": 1}],
                "games": [{"game_id": 1, "headline": "Old game"}],
            },
            created_at=base - timedelta(hours=2),
            finished_at=base - timedelta(hours=2),
        )
        newer_job = SimulationJob(
            job_type="advance_days",
            status="completed",
            result_payload={
                "highlights": [
                    {"headline": "Newest champion", "tournament_id": 42},
                    {"headline": "Second note"},
                ],
                "games": [
                    {"game_id": 99, "headline": "Featured final"},
                    {"game_id": 100, "headline": "Semifinal"},
                ],
            },
            created_at=base - timedelta(hours=1),
            finished_at=base - timedelta(hours=1),
        )
        failed_job = SimulationJob(
            job_type="advance_days",
            status="failed",
            error_message="boom",
            created_at=base,
            finished_at=base,
        )
        db.add_all([older_job, newer_job, failed_job])
        db.add(
            SimulationResult(
                season=2002,
                result_type="bulk_advance",
                headline="Newest champion",
                payload={
                    "steps_advanced": 2,
                    "highlights": [
                        {"headline": "Newest champion", "tournament_id": 42},
                        {"headline": "Second note"},
                    ],
                    "games": [
                        {"game_id": 99, "headline": "Featured final"},
                        {"game_id": 100, "headline": "Semifinal"},
                    ],
                },
                created_at=base + timedelta(hours=1),
            )
        )
        db.commit()

    payload = client.get("/api/results/latest").json()
    assert payload is not None
    assert payload["headline"] == "Newest champion"
    digest = payload["digest"]
    assert digest["job"]["id"] == newer_job.id
    assert digest["job"]["status"] == "completed"
    assert digest["entries"], "digest must include entries"
    assert digest["entries"][0]["headline"] == "Newest champion"
    assert digest["entries"][0]["href"] == "/tournaments/42"
    assert digest["entries"][0]["season"] == 2002
    assert any(entry["href"] == "/games/99" for entry in digest["entries"])
    assert len(digest["entries"]) <= 8
    assert all(entry["headline"] != "Old job headline" for entry in digest["entries"])


def test_latest_digest_falls_back_to_result_when_job_missing(client):
    with SessionLocal() as db:
        db.add(
            SimulationResult(
                season=1999,
                result_type="game",
                headline="Standalone result",
                payload={"games": [{"game_id": 7, "headline": "Only game"}]},
            )
        )
        db.commit()

    payload = client.get("/api/results/latest").json()
    digest = payload["digest"]
    assert digest["job"] is None
    assert [entry["href"] for entry in digest["entries"]] == ["/games/7"]