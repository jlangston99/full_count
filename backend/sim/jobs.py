"""
FILE GUIDE — durable background simulation jobs
===============================================
What this file does:
    Creates, runs, cancels, and reports progress for long bulk simulation
    operations (milestones, full season, multi-day advances) in a separate
    process so the API stays responsive.

Who calls it:
    backend.routers.sim enqueue/status/cancel endpoints; worker entry via
    multiprocessing from enqueue_simulation_job. Startup recovery runs from
    backend.main lifespan.
"""

from __future__ import annotations

import multiprocessing
import os
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.database import SessionLocal, get_active_db_path, init_db, rebind_engine
from backend.models import CurrentSeasonState, Game, SimulationJob
from backend.sim.calendar import (
    CONFIRM_STEP_TOTAL,
    advance_next_event,
    advance_to_season_milestone,
    build_milestone_checkpoint_plan,
    confirm_offseason,
    finish_checkpointed_milestone,
    is_offseason_confirm_checkpoint,
    large_slate_batch,
    large_slate_batch_kwargs,
    simulate_to_date,
)
from backend.sim.commit import commit_simulation


ACTIVE_STATUSES = ("queued", "running")
STALE_HEARTBEAT = timedelta(minutes=3)
# Dead queued workers (PID gone) fail quickly so the UI does not sit on Queued.
QUEUED_STALE = timedelta(seconds=20)
# A live spawn worker runs init_db before it claims the job. On a large save that
# takes longer than QUEUED_STALE. Wait this long before treating a live PID as reuse.
SLOW_START_GRACE = timedelta(minutes=3)
# Persist progress/cancel heartbeats every N calendar events instead of every event.
# Coarser cancel granularity; large reduction in SQLite commit storm on long bulk jobs.
CHECKPOINT_EVERY_N_EVENTS = 8
_CTX = multiprocessing.get_context("spawn")


JOB_PROGRESS_SIDECAR_SUFFIX = ".sim-job-progress.json"


def job_progress_sidecar_path(db_path: str | None = None):
    """JSON sidecar so Confirm can publish steps while SQLite is write-locked."""
    from pathlib import Path

    resolved = _resolve_worker_db_path(db_path)
    if not resolved:
        return None
    return Path(str(resolved) + JOB_PROGRESS_SIDECAR_SUFFIX)


def write_job_progress_sidecar(
    *,
    job_id: int,
    message: str,
    current: int | None = None,
    total: int | None = None,
    db_path: str | None = None,
) -> None:
    """Write live Confirm step text without committing the open save."""
    import json
    from pathlib import Path

    path = job_progress_sidecar_path(db_path)
    if path is None:
        return
    payload = {
        "job_id": int(job_id),
        "progress_message": str(message)[:255],
        "progress_current": current,
        "progress_total": total,
        "heartbeat_at": datetime.now(timezone.utc).isoformat(),
    }
    tmp = Path(str(path) + ".tmp")
    try:
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def read_job_progress_sidecar(db_path: str | None = None) -> dict[str, Any] | None:
    import json

    path = job_progress_sidecar_path(db_path)
    if path is None or not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def clear_job_progress_sidecar(db_path: str | None = None) -> None:
    path = job_progress_sidecar_path(db_path)
    if path is None:
        return
    for candidate in (path, path.with_name(path.name + ".tmp")):
        try:
            candidate.unlink()
        except OSError:
            pass


def overlay_job_progress(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """Prefer sidecar Confirm step text while the job is still queued/running."""
    if not payload or payload.get("status") not in ACTIVE_STATUSES:
        return payload
    side = read_job_progress_sidecar()
    if not side or int(side.get("job_id") or 0) != int(payload.get("id") or 0):
        return payload
    merged = dict(payload)
    if side.get("progress_message"):
        merged["progress_message"] = side["progress_message"]
    if side.get("progress_current") is not None:
        merged["progress_current"] = side["progress_current"]
    if side.get("progress_total") is not None:
        merged["progress_total"] = side["progress_total"]
    if side.get("heartbeat_at"):
        merged["heartbeat_at"] = side["heartbeat_at"]
    return merged


def job_payload(job: SimulationJob) -> dict[str, Any]:
    """Serialize a SimulationJob for API responses."""
    payload = {
        "id": job.id,
        "job_type": job.job_type,
        "request_payload": job.request_payload or {},
        "status": job.status,
        "progress_current": job.progress_current,
        "progress_total": job.progress_total,
        "progress_message": job.progress_message,
        "result_payload": job.result_payload,
        "error_message": job.error_message,
        "cancel_requested": bool(job.cancel_requested),
        "worker_pid": job.worker_pid,
        "heartbeat_at": job.heartbeat_at.isoformat() if job.heartbeat_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }
    return overlay_job_progress(payload) or payload


def _parse_job_division_assignments(request: dict[str, Any]) -> dict[int, int]:
    raw = request.get("division_assignments") or {}
    assignments: dict[int, int] = {}
    if isinstance(raw, list):
        for row in raw:
            if not isinstance(row, dict):
                continue
            try:
                team_id = int(row["team_id"])
                division_id = int(row["division_id"])
            except (KeyError, TypeError, ValueError):
                continue
            if team_id > 0 and division_id > 0:
                assignments[team_id] = division_id
        return assignments
    if isinstance(raw, dict):
        for team_id, division_id in raw.items():
            try:
                assignments[int(team_id)] = int(division_id)
            except (TypeError, ValueError):
                continue
    return {team_id: division_id for team_id, division_id in assignments.items() if team_id > 0 and division_id > 0}


def get_active_job(db: Session) -> SimulationJob | None:
    """Return the newest queued/running job, if any."""
    return db.scalar(
        select(SimulationJob)
        .where(SimulationJob.status.in_(ACTIVE_STATUSES))
        .order_by(SimulationJob.created_at.desc(), SimulationJob.id.desc())
    )


def _pid_alive(pid: int | None) -> bool:
    """Return True when ``pid`` appears to be a live process.

    Uses a Windows-safe check when possible. On Python 3.13 + Windows,
    ``os.kill(pid, 0)`` can raise ``SystemError`` instead of ``OSError``.
    OpenProcess alone is not enough on Windows: exited PIDs can still open
    briefly, so we require GetExitCodeProcess == STILL_ACTIVE (259).
    """
    if not pid:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            # PROCESS_QUERY_LIMITED_INFORMATION
            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)) == 0:
                    return False
                # STILL_ACTIVE
                return int(exit_code.value) == 259
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            # Fall through to signal 0; still catch SystemError below.
            pass
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, SystemError):
        return False
    except Exception:
        return False
    return True


def recover_stale_simulation_jobs(db: Session | None = None) -> int:
    """
    Mark interrupted queued/running jobs as failed so they no longer block sim.

    Called on API startup. Jobs with a dead worker PID, or no heartbeat for
    STALE_HEARTBEAT, are failed with a clear message.
    """
    owns_session = db is None
    if owns_session:
        db = SessionLocal()
    recovered = 0
    try:
        now = datetime.now(timezone.utc)
        active = list(
            db.scalars(select(SimulationJob).where(SimulationJob.status.in_(ACTIVE_STATUSES))).all()
        )
        for job in active:
            heartbeat = job.heartbeat_at or job.started_at or job.created_at
            if heartbeat is not None and heartbeat.tzinfo is None:
                heartbeat = heartbeat.replace(tzinfo=timezone.utc)
            stale_by_time = heartbeat is None or (now - heartbeat) > STALE_HEARTBEAT
            try:
                worker_alive = _pid_alive(job.worker_pid)
            except Exception:
                worker_alive = False
            dead_worker = job.status == "running" and job.worker_pid and not worker_alive
            # Spawn worker exited before claim: parent set worker_pid, started_at still null.
            # Require a PID so we do not wipe jobs that are only mid-enqueue (pid not set yet).
            never_started = (
                job.status == "queued"
                and job.started_at is None
                and job.worker_pid is not None
                and not worker_alive
            )
            # Queued jobs without a live worker are orphans after a crash/restart.
            orphan_queued = job.status == "queued" and (
                job.worker_pid is None or not worker_alive
            ) and stale_by_time
            # PID reuse on Windows can make a dead worker look alive. A live worker
            # that has not claimed yet is still inside init_db — do not fail it at 20s.
            claim_grace = SLOW_START_GRACE if worker_alive else QUEUED_STALE
            queued_never_claimed = (
                job.status == "queued"
                and job.started_at is None
                and heartbeat is not None
                and (now - heartbeat) > claim_grace
            )
            # Confirm holds the SQLite write lock for the whole apply, so DB
            # heartbeats can stall. A live Confirm worker is still healthy.
            confirm_alive = (
                job.job_type == "offseason_confirm"
                and job.status == "running"
                and worker_alive
            )
            if not (
                dead_worker
                or never_started
                or orphan_queued
                or queued_never_claimed
                or (job.status == "running" and stale_by_time and not confirm_alive)
            ):
                continue
            job.status = "failed"
            job.error_message = (
                "Simulation worker was interrupted (backend restart or crashed process). "
                "Re-run the bulk sim action to continue."
            )
            job.progress_message = "Interrupted"
            job.finished_at = now
            job.worker_pid = None
            recovered += 1
        if recovered:
            db.commit()
        return recovered
    finally:
        if owns_session:
            db.close()


def create_simulation_job(db: Session, job_type: str, request_payload: dict | None = None) -> SimulationJob:
    """Insert a queued job row. Raises ValueError if another job is already active."""
    recover_stale_simulation_jobs(db)
    active = get_active_job(db)
    if active is not None:
        raise ValueError(f"Simulation job {active.id} is already {active.status}.")

    job = SimulationJob(
        job_type=job_type,
        request_payload=request_payload or {},
        status="queued",
        progress_current=0,
        progress_total=None,
        progress_message="Queued",
        cancel_requested=False,
        worker_pid=None,
        heartbeat_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def request_job_cancel(db: Session, job_id: int) -> SimulationJob | None:
    """Mark a job for cooperative cancellation.

    Queued jobs with a dead worker never reach the cancel poll, so finalize
    them immediately instead of leaving them blocking Next Event forever.
    """
    job = db.get(SimulationJob, job_id)
    if job is None:
        return None
    if job.status in ACTIVE_STATUSES:
        job.cancel_requested = True
        worker_alive = _pid_alive(job.worker_pid)
        if job.status == "queued" and not worker_alive:
            now = datetime.now(timezone.utc)
            job.status = "cancelled"
            job.progress_message = "Cancelled"
            job.error_message = "Cancelled while queued (simulation worker was not running)."
            job.finished_at = now
            job.worker_pid = None
        else:
            job.progress_message = "Cancel requested..."
        db.commit()
        db.refresh(job)
    return job


def _resolve_worker_db_path(db_path: str | None = None) -> str | None:
    """Pick the SQLite path the spawn worker must open (active save, not default URL)."""
    if db_path:
        return str(db_path)
    active = get_active_db_path()
    if active is not None:
        return str(active.resolve())
    try:
        from backend.world_io import _read_active_pointer

        pointer = _read_active_pointer().get("path")
        if pointer:
            return str(pointer)
    except Exception:  # noqa: BLE001 — best-effort fallback only
        pass
    return None


def enqueue_simulation_job(db: Session, job_type: str, request_payload: dict | None = None) -> SimulationJob:
    """Create a job and start a non-daemon spawn-context worker process for it.

    The undo checkpoint is taken before the job row is inserted, so restore
    returns to the world as it was before this job existed.
    """
    from backend.sim.undo import capture_sim_checkpoint

    recover_stale_simulation_jobs(db)
    active = get_active_job(db)
    if active is not None:
        raise ValueError(f"Simulation job {active.id} is already {active.status}.")
    capture_sim_checkpoint(label=job_type)
    job = create_simulation_job(db, job_type, request_payload)
    # Spawn workers re-import backend.database and would otherwise open the default
    # ootp_sim.sqlite3 instead of the active .sim save — pass the path explicitly.
    worker_db_path = _resolve_worker_db_path()
    process = _CTX.Process(
        target=run_simulation_job,
        args=(job.id, worker_db_path),
        daemon=False,
        name=f"sim-job-{job.id}",
    )
    process.start()
    now = datetime.now(timezone.utc)
    if not process.is_alive():
        job.status = "failed"
        job.error_message = (
            "Simulation worker exited before starting. Re-run the bulk sim action to continue."
        )
        job.progress_message = "Failed to start"
        job.finished_at = now
        job.worker_pid = None
        db.commit()
        db.refresh(job)
        return job
    job.worker_pid = process.pid
    job.progress_message = "Starting..."
    job.heartbeat_at = now
    db.commit()
    db.refresh(job)
    return job


def _is_cancelled(db: Session, job_id: int) -> bool:
    """Read cancel flag on a short-lived session so the sim identity map stays warm."""
    del db  # sim session intentionally unused
    check = SessionLocal()
    try:
        job = check.get(SimulationJob, job_id)
        return bool(job and job.cancel_requested)
    finally:
        check.close()


def _update_progress(
    db: Session,
    job_id: int,
    *,
    current: int | None = None,
    total: int | None = None,
    message: str | None = None,
) -> None:
    job = db.get(SimulationJob, job_id)
    if job is None:
        return
    if current is not None:
        job.progress_current = current
    if total is not None:
        job.progress_total = total
    if message is not None:
        job.progress_message = message[:255]
    job.heartbeat_at = datetime.now(timezone.utc)
    job.worker_pid = os.getpid()
    db.commit()


def _flush_event_checkpoint(
    db: Session,
    job_id: int,
    *,
    current: int,
    total: int,
    message: str,
    repair_brackets: bool,
) -> None:
    """Persist sim work + job progress in a single SQLite commit."""
    job = db.get(SimulationJob, job_id)
    if job is not None:
        job.progress_current = current
        job.progress_total = total
        job.progress_message = message[:255]
        job.heartbeat_at = datetime.now(timezone.utc)
        job.worker_pid = os.getpid()
    commit_simulation(db, repair_brackets=repair_brackets)


def _advance_events_with_checkpoints(
    db: Session,
    job_id: int,
    *,
    max_steps: int,
    should_stop=None,
    repair_brackets: bool = False,
    checkpoint_every: int = CHECKPOINT_EVERY_N_EVENTS,
) -> list[dict]:
    """Advance events in bulk, committing progress every ``checkpoint_every`` steps.

    Cancel is cooperative at batch boundaries (after a flush). ``should_stop`` is
    still checked before each event so milestones can exit promptly.
    """
    every = max(1, int(checkpoint_every))
    results: list[dict] = []
    pending = 0
    batch_needs_repair = False
    last_label = "Starting..."

    def flush(step: int) -> None:
        nonlocal pending, batch_needs_repair
        if pending <= 0:
            return
        _flush_event_checkpoint(
            db,
            job_id,
            current=step,
            total=max_steps,
            message=last_label,
            repair_brackets=repair_brackets or batch_needs_repair,
        )
        pending = 0
        batch_needs_repair = False

    for step in range(1, max_steps + 1):
        # Cancel poll only at batch start so expire_all does not hit uncommitted work.
        if pending == 0 and _is_cancelled(db, job_id):
            break
        if should_stop is not None and should_stop(db):
            break
        payload = advance_next_event(db, bulk=True)
        if is_offseason_confirm_checkpoint(payload):
            results.append(payload)
            pending += 1
            last_label = str(
                payload.get("message")
                or "Offseason movement report — confirm required before continuing."
            )
            flush(len(results) if results else 0)
            break
        phase = (payload or {}).get("phase") or ""
        is_tournamentish = "tournament" in str(payload.get("event_type", "")).lower() or phase not in {
            "league",
            "offseason",
            "",
        }
        if is_tournamentish:
            batch_needs_repair = True
        results.append(payload)
        pending += 1
        state = db.get(CurrentSeasonState, 1)
        label = payload.get("headline") or payload.get("message")
        if not label and state is not None:
            label = f"{state.current_phase} day {state.phase_day}"
        last_label = str(label or f"Step {step}")
        if pending >= every:
            flush(step)

    flush(len(results) if results else 0)
    from backend.sim.calendar import refresh_deferred_bulk_storylines

    refresh_deferred_bulk_storylines(db)
    return results


def run_simulation_job(job_id: int, db_path: str | None = None) -> None:
    """Worker entry point — opens its own DB session and runs the requested job.

    ``db_path`` must be the active save file when using multiprocessing spawn; the
    child process does not inherit the parent's rebound engine.
    """
    resolved = _resolve_worker_db_path(db_path)
    if resolved:
        from pathlib import Path

        rebind_engine(Path(resolved))
        # SIM-270: spawn workers do not inherit parent migrations; repair before ORM.
        init_db()

    db = SessionLocal()
    try:
        job = db.get(SimulationJob, job_id)
        if job is None:
            # Wrong DB binding used to exit silently and leave the real job queued forever.
            raise RuntimeError(
                f"Simulation job {job_id} not found after binding "
                f"db_path={resolved!r}. Worker opened the wrong database."
            )
        job.status = "running"
        job.started_at = datetime.now(timezone.utc)
        job.heartbeat_at = datetime.now(timezone.utc)
        job.worker_pid = os.getpid()
        job.progress_message = "Starting..."
        db.commit()

        job_type = job.job_type
        request = dict(job.request_payload or {})
        result: dict[str, Any]

        if job_type == "milestone":
            milestone = str(request["milestone"])
            plan = build_milestone_checkpoint_plan(db, milestone)
            progress_total = int(plan.get("progress_total") or plan["max_steps"])
            _update_progress(
                db,
                job_id,
                total=progress_total,
                message=f"Simulating to {milestone}...",
            )

            with large_slate_batch(db, **large_slate_batch_kwargs(milestone)):
                events = _advance_events_with_checkpoints(
                    db,
                    job_id,
                    max_steps=plan["max_steps"],
                    should_stop=plan["should_stop"],
                    repair_brackets=bool(plan.get("repair_brackets")),
                    checkpoint_every=int(plan.get("checkpoint_every") or CHECKPOINT_EVERY_N_EVENTS),
                )
            if not _is_cancelled(db, job_id):
                already_reached = plan.get("should_stop") is not None and plan["should_stop"](db)
                if already_reached:
                    # Do not recapture the next incomplete stage/round/tournament.
                    final = finish_checkpointed_milestone(db, milestone, events)
                else:
                    final = advance_to_season_milestone(
                        db,
                        milestone,
                        bound_stage_id=plan.get("bound_stage_id"),
                        bound_tournament_id=plan.get("bound_tournament_id"),
                        bound_bracket_round=plan.get("bound_bracket_round"),
                        bound_wave_index=plan.get("bound_wave_index"),
                        bound_phase=plan.get("bound_phase"),
                    )
                tournament_milestones = {"next_round", "end_stage", "end_tournament"}
                commit_simulation(db, repair_brackets=milestone in tournament_milestones)
                result = {
                    "steps": len(events),
                    "milestone": milestone,
                    "result": final,
                    "warning": plan.get("warning"),
                }
                _update_progress(
                    db,
                    job_id,
                    current=max(len(events), 1),
                    total=progress_total,
                    message=f"Reached {milestone}",
                )
            else:
                result = {"steps": len(events), "milestone": milestone, "partial": True}
        elif job_type == "full_season":
            _update_progress(db, job_id, message="Simulating full season...")

            def league_done(session: Session) -> bool:
                state = session.get(CurrentSeasonState, 1)
                if state is None or state.current_phase != "league":
                    return True
                remaining = session.scalar(
                    select(func.count())
                    .select_from(Game)
                    .where(
                        and_(
                            Game.season == state.season,
                            Game.status == "scheduled",
                            Game.game_type == "regular",
                        )
                    )
                )
                return int(remaining or 0) == 0

            with large_slate_batch(db, **large_slate_batch_kwargs(full_season=True)):
                events = _advance_events_with_checkpoints(
                    db,
                    job_id,
                    max_steps=5000,
                    should_stop=league_done,
                )
            result = {"steps": len(events), "last_event": events[-1] if events else None}
        elif job_type == "advance_days":
            days = int(request["days"])
            _update_progress(db, job_id, total=days, message=f"Advancing {days} day(s)...")
            # repair_brackets=False: batch loop sets repair only when a step is tournamentish.
            events = _advance_events_with_checkpoints(db, job_id, max_steps=days, repair_brackets=False)
            result = {"steps_advanced": len(events), "last_event": events[-1] if events else None}
        elif job_type == "offseason_confirm":
            assignments = _parse_job_division_assignments(request)
            write_job_progress_sidecar(
                job_id=job_id,
                message="Confirm: starting",
                current=0,
                total=CONFIRM_STEP_TOTAL,
            )
            _update_progress(
                db,
                job_id,
                current=0,
                total=CONFIRM_STEP_TOTAL,
                message="Confirm: starting",
            )

            def on_step(key: str, message: str, current: int, total: int) -> None:
                write_job_progress_sidecar(
                    job_id=job_id,
                    message=message,
                    current=current,
                    total=total,
                )

            result = confirm_offseason(
                db,
                division_assignments=assignments or None,
                on_step=on_step,
            )
            commit_simulation(db, repair_brackets=False)
            _update_progress(
                db,
                job_id,
                current=CONFIRM_STEP_TOTAL,
                total=CONFIRM_STEP_TOTAL,
                message="Confirm complete",
            )
        elif job_type == "to_date":
            target = date.fromisoformat(request["target_date"])
            _update_progress(db, job_id, message=f"Simulating to {target.isoformat()}...")

            def reached_date(session: Session) -> bool:
                state = session.get(CurrentSeasonState, 1)
                return state is None or state.current_date is None or state.current_date >= target

            with large_slate_batch(db, **large_slate_batch_kwargs(full_season=True, date_cap=target)):
                events = _advance_events_with_checkpoints(
                    db,
                    job_id,
                    max_steps=5000,
                    should_stop=reached_date,
                    repair_brackets=False,
                )
            if not events and not _is_cancelled(db, job_id):
                events = list(simulate_to_date(db, target) or [])
                commit_simulation(db, repair_brackets=False)
            result = {"steps": len(events), "target_date": target.isoformat()}
        else:
            raise ValueError(f"Unknown job type: {job_type}")

        job = db.get(SimulationJob, job_id)
        if job is None:
            return
        if job.cancel_requested:
            job.status = "cancelled"
            job.progress_message = "Cancelled"
            job.result_payload = {"partial": True, **result}
        else:
            job.status = "completed"
            job.progress_message = "Complete"
            job.result_payload = result
            if job.progress_current <= 0:
                job.progress_current = 1
        job.finished_at = datetime.now(timezone.utc)
        job.heartbeat_at = datetime.now(timezone.utc)
        db.commit()
    except Exception as exc:  # noqa: BLE001 — persist failure onto the job row
        db.rollback()
        try:
            job = db.get(SimulationJob, job_id)
            if job is not None:
                job.status = "failed"
                job.error_message = str(exc)
                job.progress_message = "Failed"
                job.finished_at = datetime.now(timezone.utc)
                job.heartbeat_at = datetime.now(timezone.utc)
                db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
    finally:
        try:
            side = read_job_progress_sidecar()
            if side and int(side.get("job_id") or 0) == int(job_id):
                clear_job_progress_sidecar()
        except Exception:  # noqa: BLE001
            pass
        try:
            from backend.sim.parallel_day import shutdown_day_worker_pool

            shutdown_day_worker_pool(wait=True)
        except Exception:  # noqa: BLE001
            pass
        db.close()
