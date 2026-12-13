"""SIM-556: offseason Confirm starts a simulation job with step progress."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import CurrentSeasonState, SimulationJob
from backend.seed import reset_database
from backend.sim.jobs import (
    create_simulation_job,
    job_payload,
    run_simulation_job,
    write_job_progress_sidecar,
)
from backend.yearly_report import write_yearly_report


client = TestClient(app)


def setup_module() -> None:
    reset_database()


def _open_offseason() -> None:
    reset_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        assert state.current_phase == "offseason"
    finally:
        db.close()


def test_confirm_enqueues_job_when_sync_disabled(monkeypatch) -> None:
    _open_offseason()
    monkeypatch.delenv("OOTP_SIM_SYNC", raising=False)
    monkeypatch.delenv("FULL_COUNT_SIM_SYNC", raising=False)

    created: dict[str, SimulationJob] = {}

    def fake_enqueue(db, job_type, request_payload=None):
        job = create_simulation_job(db, job_type, request_payload)
        created["job"] = job
        return job

    monkeypatch.setattr("backend.routers.sim.enqueue_simulation_job", fake_enqueue)

    response = client.post("/api/sim/offseason-confirm", json={"division_assignments": []})
    assert response.status_code == 200, response.text[:500]
    body = response.json()
    assert body.get("async") is True
    job = body.get("job") or {}
    assert job.get("job_type") == "offseason_confirm"
    assert job.get("status") in {"queued", "running"}
    assert created["job"].job_type == "offseason_confirm"

    state = client.get("/api/season/state").json()
    assert state["current_phase"] == "offseason"

    nxt = client.post("/api/sim/next-event")
    assert nxt.status_code == 409

    active = client.get("/api/sim/jobs/active").json()
    assert active["sim_busy"] is True
    assert active["job"]["id"] == job["id"]

    db = SessionLocal()
    try:
        row = db.get(SimulationJob, job["id"])
        assert row is not None
        row.status = "cancelled"
        db.commit()
    finally:
        db.close()


def test_confirm_job_applies_same_steps_and_keeps_yearly_report_bq() -> None:
    _open_offseason()
    db = SessionLocal()
    try:
        write_yearly_report(db, 2000)
        db.commit()
        job = create_simulation_job(db, "offseason_confirm", {"division_assignments": []})
        job_id = job.id
    finally:
        db.close()

    run_simulation_job(job_id)

    db = SessionLocal()
    try:
        job = db.get(SimulationJob, job_id)
        assert job is not None
        assert job.status == "completed"
        result = job.result_payload or {}
        assert result.get("needs_confirm") is False
        assert "movement" in result
        assert "bq_auto_adjust" in result
        assert "development" in result
        assert "hall_of_fame" in result
        assert "trades" in result
        assert "free_agency" in result
        timing = result.get("timing_ms") or {}
        assert "bq" in timing
        assert "season_end" in timing
        assert "development" in timing
        assert "hall_of_fame" in timing
        assert "trades_fa" in timing
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        assert state.current_phase != "offseason"
        assert state.offseason_applied_season == state.season
    finally:
        db.close()

    report = client.get("/api/yearly-report/season/2000")
    assert report.status_code == 200, report.text[:500]
    payload = report.json()
    assert payload.get("kind") == "yearly_report"
    nations_csv = client.get("/api/yearly-report/season/2000/csv/nations")
    assert nations_csv.status_code == 200, nations_csv.text[:500]
    assert "BQ" in nations_csv.text
    clubs_csv = client.get("/api/yearly-report/season/2000/csv/clubs")
    assert clubs_csv.status_code == 200, clubs_csv.text[:500]
    assert "Club" in clubs_csv.text
    clubs_block = payload.get("clubs") if isinstance(payload.get("clubs"), dict) else {}
    club_rows = clubs_block.get("csv_rows") or clubs_block.get("clubs") or []
    assert club_rows or clubs_block.get("sections"), "yearly report should still include club movement rows"
    blob = str(payload.get("league_chapters") or "") + str(clubs_block)
    assert "promot" in blob.lower() or "relegat" in blob.lower() or "movement" in blob.lower() or club_rows


def test_failed_confirm_job_does_not_advance_season(monkeypatch) -> None:
    _open_offseason()

    def boom(db, rng=None, *, division_assignments=None, on_step=None):  # noqa: ARG001
        if on_step is not None:
            on_step("bq", "Confirm: baseball quality", 1, 7)
        raise RuntimeError("confirm exploded")

    monkeypatch.setattr("backend.sim.jobs.confirm_offseason", boom)

    db = SessionLocal()
    try:
        job = create_simulation_job(db, "offseason_confirm", {})
        job_id = job.id
    finally:
        db.close()

    run_simulation_job(job_id)

    db = SessionLocal()
    try:
        job = db.get(SimulationJob, job_id)
        assert job is not None
        assert job.status == "failed"
        assert "confirm exploded" in (job.error_message or "")
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        assert state.current_phase == "offseason"
        assert state.offseason_applied_season is None
    finally:
        db.close()

    nxt = client.post("/api/sim/next-event")
    assert nxt.status_code == 200
    body = nxt.json()
    assert body.get("needs_confirm") is True or body.get("checkpoint") == "offseason_confirm"


def test_confirm_job_progress_sidecar_overlays_active_payload() -> None:
    _open_offseason()
    db = SessionLocal()
    try:
        job = create_simulation_job(db, "offseason_confirm", {})
        job.status = "running"
        job.progress_message = "Starting..."
        db.commit()
        job_id = job.id
        write_job_progress_sidecar(
            job_id=job_id,
            message="Confirm: player development",
            current=3,
            total=7,
        )
        payload = job_payload(job)
        assert payload["progress_message"] == "Confirm: player development"
        assert payload["progress_current"] == 3
        assert payload["progress_total"] == 7
        job.status = "cancelled"
        db.commit()
    finally:
        db.close()

    active = client.get("/api/sim/jobs/active")
    assert active.status_code == 200
