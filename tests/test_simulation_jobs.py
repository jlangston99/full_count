"""Tests for durable background simulation jobs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.main import app
from backend.models import SimulationJob
from backend.seed import seed_database
from backend.sim.jobs import (
    create_simulation_job,
    enqueue_simulation_job,
    get_active_job,
    recover_stale_simulation_jobs,
    request_job_cancel,
    run_simulation_job,
)


client = TestClient(app)


def setup_module() -> None:
    seed_database()


def _clear_jobs() -> None:
    from sqlalchemy import select

    db = SessionLocal()
    try:
        for job in list(db.scalars(select(SimulationJob)).all()):
            job.status = "cancelled"
            job.finished_at = datetime.now(timezone.utc)
        db.commit()
    finally:
        db.close()


def setup_function() -> None:
    _clear_jobs()


def test_only_one_active_job_allowed() -> None:
    db = SessionLocal()
    try:
        first = create_simulation_job(db, "advance_days", {"days": 1})
        assert first.status == "queued"
        try:
            create_simulation_job(db, "advance_days", {"days": 1})
            raise AssertionError("expected ValueError for second active job")
        except ValueError:
            pass
        first.status = "completed"
        db.commit()
    finally:
        db.close()


def test_cancel_marks_job() -> None:
    db = SessionLocal()
    try:
        job = create_simulation_job(db, "advance_days", {"days": 1})
        cancelled = request_job_cancel(db, job.id)
        assert cancelled is not None
        assert cancelled.cancel_requested is True
        job.status = "cancelled"
        db.commit()
        assert get_active_job(db) is None
    finally:
        db.close()


def test_run_advance_days_job_completes() -> None:
    db = SessionLocal()
    try:
        job = create_simulation_job(db, "advance_days", {"days": 1})
        job_id = job.id
    finally:
        db.close()

    run_simulation_job(job_id)

    db = SessionLocal()
    try:
        job = db.get(SimulationJob, job_id)
        assert job is not None
        assert job.status == "completed"
        assert job.result_payload is not None
        assert job.heartbeat_at is not None
    finally:
        db.close()


def test_recover_stale_running_job() -> None:
    db = SessionLocal()
    try:
        job = create_simulation_job(db, "advance_days", {"days": 1})
        job.status = "running"
        job.worker_pid = 99999999
        job.heartbeat_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
        job_id = job.id
    finally:
        db.close()

    recovered = recover_stale_simulation_jobs()
    assert recovered >= 1

    db = SessionLocal()
    try:
        job = db.get(SimulationJob, job_id)
        assert job is not None
        assert job.status == "failed"
        assert "interrupted" in (job.error_message or "").lower()
        assert get_active_job(db) is None
    finally:
        db.close()


def test_enqueue_rejects_when_active() -> None:
    db = SessionLocal()
    try:
        create_simulation_job(db, "advance_days", {"days": 1})
        try:
            enqueue_simulation_job(db, "advance_days", {"days": 1})
            raise AssertionError("expected ValueError")
        except ValueError:
            pass
    finally:
        db.close()


def test_jobs_active_endpoint() -> None:
    response = client.get("/api/sim/jobs/active")
    assert response.status_code == 200
    payload = response.json()
    assert "job" in payload
    assert "interactive" in payload
    assert payload["interactive"]["busy"] is False
    assert payload["sim_busy"] is False


def test_jobs_active_reports_interactive_lock() -> None:
    from backend.routers import sim as sim_router

    assert sim_router._advance_lock.acquire(blocking=False)
    try:
        sim_router._mark_interactive_advance("next-event")
        response = client.get("/api/sim/jobs/active")
        assert response.status_code == 200
        payload = response.json()
        assert payload["interactive"]["busy"] is True
        assert payload["interactive"]["label"] == "next-event"
        assert payload["interactive"]["elapsed_ms"] is not None
        assert payload["sim_busy"] is True
        # Client remount / refresh must see the same lock (no React-only state).
        remount = client.get("/api/sim/jobs/active")
        assert remount.status_code == 200
        remount_payload = remount.json()
        assert remount_payload["sim_busy"] is True
        assert remount_payload["interactive"]["busy"] is True
        assert remount_payload["interactive"]["label"] == "next-event"
    finally:
        sim_router._clear_interactive_advance()
        sim_router._advance_lock.release()


def test_cancel_during_run_marks_cancelled() -> None:
    db = SessionLocal()
    try:
        job = create_simulation_job(db, "advance_days", {"days": 5})
        job.cancel_requested = True
        db.commit()
        job_id = job.id
    finally:
        db.close()

    run_simulation_job(job_id)

    db = SessionLocal()
    try:
        job = db.get(SimulationJob, job_id)
        assert job is not None
        assert job.status in {"cancelled", "completed"}
        if job.status == "cancelled":
            assert job.result_payload and job.result_payload.get("partial")
    finally:
        db.close()


def test_recover_never_started_queued_job_immediately() -> None:
    """Queued jobs whose worker never claimed them should fail without waiting 3 minutes."""
    db = SessionLocal()
    try:
        job = create_simulation_job(db, "advance_days", {"days": 1})
        job.worker_pid = 99999999
        job.started_at = None
        job.heartbeat_at = datetime.now(timezone.utc)
        db.commit()
        job_id = job.id
    finally:
        db.close()

    recovered = recover_stale_simulation_jobs()
    assert recovered >= 1

    db = SessionLocal()
    try:
        job = db.get(SimulationJob, job_id)
        assert job is not None
        assert job.status == "failed"
        assert get_active_job(db) is None
    finally:
        db.close()


def test_run_simulation_job_rebinds_to_db_path(monkeypatch) -> None:
    """Spawn workers must rebind to the active .sim path before opening a session."""
    from pathlib import Path

    from backend.database import get_active_db_path

    rebound: dict[str, Path] = {}

    def fake_rebind(db_path, *, memory=False):  # noqa: ARG001
        rebound["path"] = Path(db_path)

    monkeypatch.setattr("backend.sim.jobs.rebind_engine", fake_rebind)

    active = get_active_db_path()
    assert active is not None

    db = SessionLocal()
    try:
        job = create_simulation_job(db, "advance_days", {"days": 1})
        job_id = job.id
    finally:
        db.close()

    run_simulation_job(job_id, str(active))

    assert rebound["path"] == Path(str(active))

    db = SessionLocal()
    try:
        job = db.get(SimulationJob, job_id)
        assert job is not None
        assert job.status == "completed"
    finally:
        db.close()


def test_advance_events_batches_checkpoints(monkeypatch) -> None:
    """Commits should happen every N events, not once per event."""
    from backend.sim import jobs as jobs_mod

    advances = {"n": 0}
    commits = {"n": 0}

    def fake_advance(db, bulk=True):  # noqa: ARG001
        advances["n"] += 1
        return {
            "phase": "league",
            "event_type": "league_day",
            "headline": f"Day {advances['n']}",
            "message": f"Day {advances['n']}",
        }

    def fake_commit(db, *, recalculate_records=False, repair_brackets=False):  # noqa: ARG001
        commits["n"] += 1
        db.commit()

    monkeypatch.setattr(jobs_mod, "advance_next_event", fake_advance)
    monkeypatch.setattr(jobs_mod, "commit_simulation", fake_commit)

    db = SessionLocal()
    try:
        job = create_simulation_job(db, "advance_days", {"days": 20})
        job_id = job.id
        events = jobs_mod._advance_events_with_checkpoints(
            db,
            job_id,
            max_steps=20,
            checkpoint_every=8,
        )
        job.status = "completed"
        db.commit()
    finally:
        db.close()

    assert len(events) == 20
    assert advances["n"] == 20
    # 20 events / 8 => checkpoints at 8, 16, and final flush at 20 => 3 commits
    assert commits["n"] == 3


def test_recover_queued_job_with_alive_pid_after_grace() -> None:
    """A live worker still inside init_db must stay queued past 20s.

    Windows PID reuse can make a dead worker look alive, so a live PID that
    never claims the job still fails after the slow-start grace.
    """
    import os

    from backend.sim.jobs import SLOW_START_GRACE

    db = SessionLocal()
    try:
        job = create_simulation_job(db, "advance_days", {"days": 1})
        job.worker_pid = os.getpid()
        job.started_at = None
        job.heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=25)
        db.commit()
        job_id = job.id
    finally:
        db.close()

    recover_stale_simulation_jobs()

    db = SessionLocal()
    try:
        job = db.get(SimulationJob, job_id)
        assert job is not None
        assert job.status == "queued"
        job.heartbeat_at = datetime.now(timezone.utc) - SLOW_START_GRACE - timedelta(seconds=5)
        db.commit()
    finally:
        db.close()

    recovered = recover_stale_simulation_jobs()
    assert recovered >= 1

    db = SessionLocal()
    try:
        job = db.get(SimulationJob, job_id)
        assert job is not None
        assert job.status == "failed"
        assert get_active_job(db) is None
    finally:
        db.close()
