"""
FILE GUIDE — on-demand full save repair (SIM-459)
=================================================
Runs ``seed.repair_database`` as an intentional background job with progress
and cancel. Never invoked from uvicorn bootstrap (boot stays ``run_repair=False``).

Who calls it:
    ``POST/GET /api/world/repair`` and ``POST /api/world/repair/cancel``;
    ``scripts/repair_save.py`` CLI.
"""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any, Callable

from backend.seed import RepairCancelled, repair_database
from backend import world_io

_job_lock = threading.Lock()
_job_state: dict[str, Any] = {
    "job_id": None,
    "running": False,
    "cancel": False,
    "status": "idle",  # idle | queued | running | completed | failed | cancelled
    "message": "",
    "step": None,
    "index": 0,
    "total": 0,
    "pct": 0,
    "changed": None,
    "error": None,
    "started_at": None,
    "finished_at": None,
}
_worker: threading.Thread | None = None


def get_repair_job_state() -> dict[str, Any]:
    """Snapshot of the in-process repair job for UI / CLI polling."""
    with _job_lock:
        return dict(_job_state)


def _update_job(**kwargs: Any) -> None:
    with _job_lock:
        _job_state.update(kwargs)


def request_repair_cancel() -> dict[str, Any]:
    """Ask a running repair to stop at the next checkpoint."""
    with _job_lock:
        if not _job_state["running"]:
            return dict(_job_state)
        _job_state["cancel"] = True
        _job_state["message"] = "Cancel requested — stopping at next checkpoint."
        return dict(_job_state)


def _should_cancel() -> bool:
    with _job_lock:
        return bool(_job_state["cancel"])


def _on_progress(info: dict[str, Any]) -> None:
    _update_job(
        step=info.get("step"),
        index=int(info.get("index") or 0),
        total=int(info.get("total") or 0),
        pct=int(info.get("pct") or 0),
        message=str(info.get("step") or "Repairing…"),
        status="running",
    )


def _sim_job_blocking() -> bool:
    """True when a durable simulation job is queued/running on the active save."""
    try:
        from backend.database import SessionLocal
        from backend.sim.jobs import get_active_job, recover_stale_simulation_jobs

        with SessionLocal() as db:
            recover_stale_simulation_jobs(db)
            return get_active_job(db) is not None
    except Exception:
        return False


def start_repair_job(*, sync: bool = False) -> dict[str, Any]:
    """
    Start full ``repair_database`` on the active world.

    ``sync=True`` runs inline (tests / CLI). Default starts a daemon thread so
    the API stays responsive with progress polling.
    """
    global _worker

    if not world_io.has_active_world():
        raise RuntimeError("No active world to repair. Load a save first.")

    if _sim_job_blocking():
        raise RuntimeError("A background simulation job is already running.")

    with _job_lock:
        if _job_state["running"]:
            raise RuntimeError("A save repair is already running.")
        job_id = str(uuid.uuid4())
        _job_state.update(
            {
                "job_id": job_id,
                "running": True,
                "cancel": False,
                "status": "queued",
                "message": "Queued full save repair…",
                "step": None,
                "index": 0,
                "total": 0,
                "pct": 0,
                "changed": None,
                "error": None,
                "started_at": time.time(),
                "finished_at": None,
            }
        )

    def _run() -> None:
        try:
            _update_job(status="running", message="Starting full save repair…")
            changed = repair_database(
                on_progress=_on_progress,
                should_cancel=_should_cancel,
            )
            if _should_cancel():
                _update_job(
                    status="cancelled",
                    message="Repair cancelled.",
                    changed=bool(changed),
                    running=False,
                    finished_at=time.time(),
                )
                return
            if changed:
                try:
                    world_io.mark_dirty()
                except Exception:
                    pass
            _update_job(
                status="completed",
                message="Repair complete." if changed else "Repair complete — no changes needed.",
                changed=bool(changed),
                pct=100,
                running=False,
                finished_at=time.time(),
            )
        except RepairCancelled:
            _update_job(
                status="cancelled",
                message="Repair cancelled.",
                running=False,
                finished_at=time.time(),
            )
        except Exception as exc:
            _update_job(
                status="failed",
                message=str(exc) or "Repair failed.",
                error=str(exc),
                running=False,
                finished_at=time.time(),
            )

    if sync:
        _run()
        return get_repair_job_state()

    _worker = threading.Thread(target=_run, name="save-repair", daemon=True)
    _worker.start()
    return get_repair_job_state()


def run_repair_sync_with_printer(printer: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Synchronous repair for CLI; optional printer receives progress dicts."""
    if not world_io.has_active_world():
        raise RuntimeError("No active world to repair. Load a save first.")

    with _job_lock:
        if _job_state["running"]:
            raise RuntimeError("A save repair is already running.")
        job_id = str(uuid.uuid4())
        _job_state.update(
            {
                "job_id": job_id,
                "running": True,
                "cancel": False,
                "status": "running",
                "message": "Starting full save repair…",
                "step": None,
                "index": 0,
                "total": 0,
                "pct": 0,
                "changed": None,
                "error": None,
                "started_at": time.time(),
                "finished_at": None,
            }
        )

    def _progress(info: dict[str, Any]) -> None:
        _on_progress(info)
        if printer is not None:
            printer(info)

    try:
        changed = repair_database(on_progress=_progress, should_cancel=_should_cancel)
        if changed:
            try:
                world_io.mark_dirty()
            except Exception:
                pass
        _update_job(
            status="completed",
            message="Repair complete." if changed else "Repair complete — no changes needed.",
            changed=bool(changed),
            pct=100,
            running=False,
            finished_at=time.time(),
        )
    except RepairCancelled:
        _update_job(
            status="cancelled",
            message="Repair cancelled.",
            running=False,
            finished_at=time.time(),
        )
    except Exception as exc:
        _update_job(
            status="failed",
            message=str(exc) or "Repair failed.",
            error=str(exc),
            running=False,
            finished_at=time.time(),
        )
    return get_repair_job_state()
