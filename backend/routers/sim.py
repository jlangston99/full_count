"""
FILE GUIDE — Simulation controls (advance time)
===============================================

API area: POST endpoints that run the game forward — one event, one day, bulk
milestones, full season, season-end processing, or world reset. Long bulk
operations enqueue durable background jobs.

Example URLs:
  POST /api/sim/next-event
  POST /api/sim/next-day
  POST /api/sim/advance-days        body: { "days": 7 }
  POST /api/sim/to-season-milestone body: { "milestone": "midseason" }
  POST /api/sim/to-date             body: { "target_date": "2026-07-04" }
  POST /api/sim/full-season
  POST /api/sim/process-season-end  body: { "season": 2026 }
  POST /api/sim/reset-world
  POST /api/sim/offseason-confirm     body optional; default starts a background job
  POST /api/sim/jobs                body: { "job_type": "milestone", "milestone": "midseason" }
  GET  /api/sim/jobs/active      (job + interactive lock + sim_busy)
  GET  /api/sim/jobs/{id}
  POST /api/sim/jobs/{id}/cancel
  GET  /api/sim/undo
  POST /api/sim/undo

Who calls it:
  - SimMenu.jsx (App shell) — Next Event + Bulk Sim buttons.
  - App.jsx — Reset World admin action; polls active job progress.
  - After any sim POST, frontend refreshes affected JSON caches.
"""

from __future__ import annotations

import threading
import time
from datetime import date, datetime, timezone

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.sim.commit import commit_simulation
from backend.sim.calendar import (
    advance_days,
    advance_next_event,
    advance_to_season_milestone,
    confirm_offseason,
    estimate_milestone_bulk_work,
    offseason_needs_confirm,
    preview_offseason_report,
    simulate_full_season,
    simulate_to_date,
)
from backend.sim.jobs import (
    enqueue_simulation_job,
    get_active_job,
    job_payload,
    recover_stale_simulation_jobs,
    request_job_cancel,
)
from backend.sim.relegation import process_season_end
from backend.sim.undo import SimUndoBusy, capture_sim_checkpoint, restore_last_sim_checkpoint, undo_status
from backend.models import SimulationJob


router = APIRouter(prefix="/api/sim", tags=["simulation"])

# One interactive advance at a time. A second click used to wait on SQLite for
# up to 60s, then fail with "database is locked" on paused_for_review.
_advance_lock = threading.Lock()
_advance_meta_lock = threading.Lock()
_advance_meta: dict[str, object] = {"label": None, "started_at": None}


def interactive_advance_status() -> dict:
    """Public snapshot of the in-process next-event / next-day lock for UI polling."""
    with _advance_meta_lock:
        label = _advance_meta.get("label")
        started_at = _advance_meta.get("started_at")
    busy = _advance_lock.locked()
    if not busy:
        return {"busy": False, "label": None, "started_at": None, "elapsed_ms": None}
    started = float(started_at) if isinstance(started_at, (int, float)) else None
    elapsed_ms = round((time.time() - started) * 1000) if started is not None else None
    started_iso = (
        datetime.fromtimestamp(started, tz=timezone.utc).isoformat() if started is not None else None
    )
    return {
        "busy": True,
        "label": label if isinstance(label, str) else None,
        "started_at": started_iso,
        "elapsed_ms": elapsed_ms,
    }


def _mark_interactive_advance(label: str) -> None:
    with _advance_meta_lock:
        _advance_meta["label"] = label
        _advance_meta["started_at"] = time.time()


def _clear_interactive_advance() -> None:
    with _advance_meta_lock:
        _advance_meta["label"] = None
        _advance_meta["started_at"] = None


def _raise_if_database_locked(exc: OperationalError) -> None:
    if "locked" in str(exc).lower():
        raise HTTPException(
            status_code=409,
            detail="The save file is busy. Wait a moment and press Next Event again.",
        ) from exc


def _run_single_advance(db: Session) -> dict:
    if not _advance_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="Simulation is already running. Wait for it to finish, then try again.",
        )
    _mark_interactive_advance("next-event")
    connection = db.connection()
    connection.exec_driver_sql("PRAGMA busy_timeout=8000")
    try:
        recover_stale_simulation_jobs(db)
        if get_active_job(db) is not None:
            raise HTTPException(status_code=409, detail="A background simulation job is already running.")
        db.rollback()
        from time import perf_counter

        # SIM-353: surface end-to-end timing so single-game regressions are obvious in UAT.
        t0 = perf_counter()
        t_checkpoint = perf_counter()
        capture_sim_checkpoint(label="next-event")
        checkpoint_ms = round((perf_counter() - t_checkpoint) * 1000, 1)
        try:
            t_advance = perf_counter()
            payload = advance_next_event(db)
            advance_ms = round((perf_counter() - t_advance) * 1000, 1)
        except OperationalError as exc:
            db.rollback()
            _raise_if_database_locked(exc)
            raise
        # SIM-353: interactive next-event skips world-wide bracket repair. The active
        # stage already advances in-engine; full repair stays on bulk milestones / seed.
        try:
            t_commit = perf_counter()
            commit_simulation(db, repair_brackets=False)
            commit_ms = round((perf_counter() - t_commit) * 1000, 1)
        except OperationalError as exc:
            db.rollback()
            _raise_if_database_locked(exc)
            raise
        if isinstance(payload, dict):
            payload = {
                **payload,
                "timing_ms": {
                    "total": round((perf_counter() - t0) * 1000, 1),
                    "checkpoint": checkpoint_ms,
                    "advance": advance_ms,
                    "commit": commit_ms,
                },
            }
        return payload
    finally:
        try:
            connection.exec_driver_sql("PRAGMA busy_timeout=60000")
        except Exception:
            pass
        _clear_interactive_advance()
        _advance_lock.release()


def _want_sync(payload: dict | None) -> bool:
    """True when caller requests in-process simulation (tests / debugging)."""
    import os

    if os.environ.get("OOTP_SIM_SYNC", "").strip() in {"1", "true", "yes"}:
        return True
    if not payload:
        return False
    return bool(payload.get("sync"))


# =============================================================================
# Single-step simulation (synchronous)
# =============================================================================


@router.post("/next-event")
def post_next_event(db: Session = Depends(get_db)) -> dict:
    """
    Advance to the next scheduled simulation event (game, round, phase tick).

    The user clicks "Next Event" and sees updated scores, standings, and a fresh
    headline on Home/News. Response describes what ran (games simmed, phase change).
    """
    return _run_single_advance(db)


@router.post("/next-day")
def post_next_day(db: Session = Depends(get_db)) -> dict:
    """
    Advance one calendar day (same engine path as next-event in current build).

    Bulk Sim "Sim day" uses this; the calendar date and any games that day update
    across the UI after refetch.
    """
    return _run_single_advance(db)


# =============================================================================
# Bulk simulation (background jobs)
# =============================================================================


@router.post("/advance-days")
def post_advance_days(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """Fast-forward N calendar events (async job by default; sync=true for tests)."""
    if get_active_job(db) is not None:
        raise HTTPException(status_code=409, detail="A background simulation job is already running.")
    days = int(payload["days"])
    if _want_sync(payload):
        db.rollback()
        capture_sim_checkpoint(label="advance_days")
        output = advance_days(db, days)
        commit_simulation(db, repair_brackets=True)
        return output
    try:
        job = enqueue_simulation_job(db, "advance_days", {"days": days})
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"job": job_payload(job), "async": True}


@router.get("/milestone-preview")
def get_milestone_preview(milestone: str, db: Session = Depends(get_db)) -> dict:
    """Estimate remaining bulk work and optional warning before a milestone sim."""
    try:
        return estimate_milestone_bulk_work(db, milestone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/to-season-milestone")
def post_to_season_milestone(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """Run until a named milestone (async job by default; sync=true for tests)."""
    if get_active_job(db) is not None:
        raise HTTPException(status_code=409, detail="A background simulation job is already running.")
    if _want_sync(payload):
        db.rollback()
        capture_sim_checkpoint(label=f"milestone:{payload['milestone']}")
        output = advance_to_season_milestone(db, payload["milestone"])
        commit_simulation(db, repair_brackets=True)
        return output
    try:
        job = enqueue_simulation_job(db, "milestone", {"milestone": payload["milestone"]})
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    work = estimate_milestone_bulk_work(db, payload["milestone"])
    return {"job": job_payload(job), "async": True, "warning": work.get("warning")}


@router.post("/to-date")
def post_to_date(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """Simulate until a target calendar date (async by default; sync=true for tests)."""
    if get_active_job(db) is not None:
        raise HTTPException(status_code=409, detail="A background simulation job is already running.")
    target_date = date.fromisoformat(payload["target_date"])
    if _want_sync(payload):
        db.rollback()
        capture_sim_checkpoint(label="to_date")
        output = simulate_to_date(db, target_date)
        commit_simulation(db)
        return output
    try:
        job = enqueue_simulation_job(db, "to_date", {"target_date": target_date.isoformat()})
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"job": job_payload(job), "async": True}


@router.post("/full-season")
def post_full_season(payload: dict | None = Body(default=None), db: Session = Depends(get_db)) -> dict:
    """Simulate the remainder of the current season (async by default)."""
    if get_active_job(db) is not None:
        raise HTTPException(status_code=409, detail="A background simulation job is already running.")
    if _want_sync(payload or {}):
        db.rollback()
        capture_sim_checkpoint(label="full_season")
        output = simulate_full_season(db)
        commit_simulation(db)
        return {"steps": output, "async": False}
    try:
        job = enqueue_simulation_job(db, "full_season", {})
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"job": job_payload(job), "async": True}


# =============================================================================
# Job status / cancel
# =============================================================================


@router.post("/jobs")
def post_create_job(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """Create a background simulation job from an explicit job_type payload."""
    job_type = payload.get("job_type")
    if not job_type:
        raise HTTPException(status_code=400, detail="job_type is required.")
    request_payload = {key: value for key, value in payload.items() if key != "job_type"}
    try:
        job = enqueue_simulation_job(db, job_type, request_payload)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"job": job_payload(job), "async": True}


@router.get("/jobs/active")
def get_sim_job_active(db: Session = Depends(get_db)) -> dict:
    """Return active bulk job plus interactive advance lock status for UI polling."""
    # Recover dead/never-started workers so the UI does not show "Queued" forever.
    recover_stale_simulation_jobs(db)
    job = get_active_job(db)
    interactive = interactive_advance_status()
    job_running = job is not None and job.status in {"queued", "running"}
    return {
        "job": job_payload(job) if job else None,
        "interactive": interactive,
        "sim_busy": bool(interactive.get("busy") or job_running),
    }


@router.get("/jobs/{job_id}")
def get_sim_job(job_id: int, db: Session = Depends(get_db)) -> dict:
    """Return one simulation job by id."""
    job = db.get(SimulationJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Simulation job not found.")
    return {"job": job_payload(job)}


@router.post("/jobs/{job_id}/cancel")
def post_cancel_job(job_id: int, db: Session = Depends(get_db)) -> dict:
    """Request cancellation of a queued/running job."""
    job = request_job_cancel(db, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Simulation job not found.")
    return {"job": job_payload(job)}


# =============================================================================
# One-step undo (last sim job only)
# =============================================================================


@router.get("/undo")
def get_sim_undo() -> dict:
    """Whether the open save has a checkpoint from the last sim job."""
    return undo_status()


@router.post("/undo")
def post_sim_undo(db: Session = Depends(get_db)) -> dict:
    """
    Restore the open save to the moment the last sim job started.

    Commissioner edits are not an undo step. A second call is a no-op until
    another sim captures a new checkpoint.
    """
    db.info.clear()
    db.rollback()
    db.close()
    try:
        return restore_last_sim_checkpoint()
    except SimUndoBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# =============================================================================
# Season wrap-up & admin reset
# =============================================================================


@router.get("/offseason-report")
def get_offseason_report(db: Session = Depends(get_db)) -> dict:
    """Preview promo/rel and BQ changes that need confirm before offseason writes."""
    recover_stale_simulation_jobs(db)
    from backend.models import CurrentSeasonState

    state = db.get(CurrentSeasonState, 1)
    if state is None:
        raise HTTPException(status_code=404, detail="Current season state is not initialized.")
    if state.current_phase != "offseason":
        raise HTTPException(status_code=409, detail="Offseason report is only available during offseason.")
    return preview_offseason_report(db, state)


@router.post("/offseason-confirm")
def post_offseason_confirm(payload: dict | None = Body(default=None), db: Session = Depends(get_db)) -> dict:
    """Apply the offseason movement report, run player development, leave offseason.

    Optional body: division_assignments list of {team_id, division_id}
    so promo/rel clubs get a destination division during the move (not a year later).

    Default path starts a background simulation job so the browser is not held on
    one silent request. Pass `{ "sync": true }` or set `OOTP_SIM_SYNC=1` to keep
    the in-process apply used by tests.
    """
    recover_stale_simulation_jobs(db)
    if get_active_job(db) is not None:
        raise HTTPException(status_code=409, detail="A background simulation job is already running.")
    body = payload or {}
    raw_assignments = body.get("division_assignments") or []
    division_assignments: dict[int, int] = {}
    if isinstance(raw_assignments, list):
        for row in raw_assignments:
            if not isinstance(row, dict):
                continue
            try:
                team_id = int(row["team_id"])
                division_id = int(row["division_id"])
            except (KeyError, TypeError, ValueError):
                continue
            if team_id > 0 and division_id > 0:
                division_assignments[team_id] = division_id
    elif isinstance(raw_assignments, dict):
        for team_id, division_id in raw_assignments.items():
            try:
                division_assignments[int(team_id)] = int(division_id)
            except (TypeError, ValueError):
                continue
    if not _want_sync(body):
        if not _advance_lock.acquire(blocking=False):
            raise HTTPException(
                status_code=409,
                detail="Simulation is already running. Wait for it to finish, then try again.",
            )
        try:
            if get_active_job(db) is not None:
                raise HTTPException(status_code=409, detail="A background simulation job is already running.")
            job = enqueue_simulation_job(
                db,
                "offseason_confirm",
                {
                    "division_assignments": [
                        {"team_id": team_id, "division_id": division_id}
                        for team_id, division_id in division_assignments.items()
                    ]
                },
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        finally:
            _advance_lock.release()
        return {"job": job_payload(job), "async": True}
    if not _advance_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="Simulation is already running. Wait for it to finish, then try again.",
        )
    _mark_interactive_advance("offseason-confirm")
    from time import perf_counter

    t0 = perf_counter()
    try:
        db.rollback()
        t_checkpoint = perf_counter()
        capture_sim_checkpoint(label="offseason_confirm")
        checkpoint_ms = round((perf_counter() - t_checkpoint) * 1000, 1)
        try:
            t_apply = perf_counter()
            result = confirm_offseason(db, division_assignments=division_assignments or None)
            apply_ms = round((perf_counter() - t_apply) * 1000, 1)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except OperationalError as exc:
            db.rollback()
            _raise_if_database_locked(exc)
            raise
        try:
            t_commit = perf_counter()
            commit_simulation(db, repair_brackets=False)
            commit_ms = round((perf_counter() - t_commit) * 1000, 1)
        except OperationalError as exc:
            db.rollback()
            _raise_if_database_locked(exc)
            raise
        timing = dict(result.get("timing_ms") or {})
        timing.update(
            {
                "total": round((perf_counter() - t0) * 1000, 1),
                "checkpoint": checkpoint_ms,
                "apply": apply_ms,
                "commit": commit_ms,
            }
        )
        result["timing_ms"] = timing
        return result
    finally:
        _clear_interactive_advance()
        _advance_lock.release()


@router.post("/process-season-end")
def post_process_season_end(payload: dict = Body(...), db: Session = Depends(get_db)) -> dict:
    """
    Run promotion/relegation and archival logic for a finished season year.

    Body: `{ "season": <int> }`. User sees teams move leagues, history rows
    written, and qualifier berths filled for the next cycle.
    """
    if get_active_job(db) is not None:
        raise HTTPException(status_code=409, detail="A background simulation job is already running.")
    from backend.models import CurrentSeasonState

    state = db.get(CurrentSeasonState, 1)
    if state is None or state.current_phase != "offseason":
        raise HTTPException(
            status_code=409,
            detail="Season-end movement can only be applied during the offseason.",
        )
    db.rollback()
    capture_sim_checkpoint(label="process_season_end")
    output = process_season_end(payload["season"], db)
    commit_simulation(db)
    return output


@router.post("/reset-world")
def post_reset_world(
    db: Session = Depends(get_db),
    confirm_discard: bool = False,
) -> dict:
    """
    Re-seed the active save from its source template (destructive).

    Preserves world name and save path. Marks the world dirty until the user saves.
    """
    if get_active_job(db) is not None:
        raise HTTPException(status_code=409, detail="A background simulation job is already running.")
    try:
        from backend import world_io

        return {**world_io.reset_active_world(confirm_discard=confirm_discard), "success": True}
    except world_io.DirtyWorldError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "needs_save", "message": str(exc)},
        ) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
