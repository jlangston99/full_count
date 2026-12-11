"""
FILE GUIDE — in-process runtime diagnostics for crash / health context
======================================================================
What this file does:
    Tracks the last non-health API request and builds a cheap /api/health
    payload with last-activity, interactive-sim, and best-effort sim-job
    hints so start-dev crash logs can distinguish process death vs hung
    health with useful mid-sim context (SIM-463).

Who calls it:
    backend.main middleware + /api/health; optional readers of
    logs/dev-last-activity.json written on each health probe.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_lock = threading.Lock()
_started_at = time.time()
_last_request: dict[str, Any] | None = None

# Cap how long health will wait on a locked SQLite before giving up.
_HEALTH_DB_BUSY_MS = 50


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def note_request(method: str, path: str, status_code: int | None = None) -> None:
    """Record the latest completed API request (skip health to avoid noise)."""
    if not path or path.startswith("/api/health"):
        return
    global _last_request
    with _lock:
        _last_request = {
            "method": method,
            "path": path,
            "status_code": status_code,
            "at": _iso_now(),
        }


def get_last_request() -> dict[str, Any] | None:
    with _lock:
        return dict(_last_request) if _last_request else None


def _worker_hint(interactive: dict[str, Any], sim_job: dict[str, Any] | None) -> str:
    if interactive.get("busy"):
        label = interactive.get("label") or "interactive"
        elapsed = interactive.get("elapsed_ms")
        elapsed_bit = f", elapsed_ms={elapsed}" if elapsed is not None else ""
        return f"interactive-sim busy ({label}{elapsed_bit})"
    if isinstance(sim_job, dict) and sim_job.get("status") in {"queued", "running"}:
        pid = sim_job.get("worker_pid")
        jid = sim_job.get("id")
        jtype = sim_job.get("job_type")
        msg = sim_job.get("progress_message") or sim_job.get("status")
        return f"bulk-job id={jid} type={jtype} status={sim_job.get('status')} pid={pid} msg={msg}"
    if isinstance(sim_job, dict) and sim_job.get("unavailable"):
        return str(sim_job.get("hint") or "sim-job unavailable")
    return "idle (no interactive advance / no active bulk job)"


def _best_effort_sim_job() -> dict[str, Any] | None:
    """Peek active SimulationJob without blocking health on a locked DB."""
    try:
        from backend.database import SessionLocal
        from backend.sim.jobs import get_active_job, job_payload
    except Exception as exc:  # noqa: BLE001 — health must never fail here
        return {"unavailable": True, "hint": f"import failed: {exc.__class__.__name__}"}

    db = None
    try:
        db = SessionLocal()
        conn = db.connection()
        conn.exec_driver_sql(f"PRAGMA busy_timeout={_HEALTH_DB_BUSY_MS}")
        job = get_active_job(db)
        if job is None:
            return None
        payload = job_payload(job)
        # Trim bulky request/result blobs for crash logs.
        payload.pop("request_payload", None)
        payload.pop("result_payload", None)
        return payload
    except Exception as exc:  # noqa: BLE001
        return {
            "unavailable": True,
            "hint": f"db busy or error ({exc.__class__.__name__}: {exc})",
        }
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass


def build_health_payload() -> dict[str, Any]:
    """Assemble the enriched /api/health body (always cheap; DB is best-effort)."""
    try:
        from backend.routers.sim import interactive_advance_status

        interactive = interactive_advance_status()
    except Exception:
        interactive = {"busy": False, "label": None, "started_at": None, "elapsed_ms": None}

    sim_job = _best_effort_sim_job()
    last_request = get_last_request()
    payload = {
        "status": "ok",
        "pid": os.getpid(),
        "uptime_sec": round(time.time() - _started_at, 1),
        "last_request": last_request,
        "interactive_sim": interactive,
        "sim_job": sim_job,
        "worker_hint": _worker_hint(interactive, sim_job),
        "probed_at": _iso_now(),
    }
    _write_activity_snapshot(payload)
    return payload


def _activity_path() -> Path:
    root = Path(__file__).resolve().parents[1]
    return root / "logs" / "dev-last-activity.json"


def _write_activity_snapshot(payload: dict[str, Any]) -> None:
    """Durable last-activity file for crash logs after process exit."""
    path = _activity_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        slim = {
            "probed_at": payload.get("probed_at"),
            "pid": payload.get("pid"),
            "uptime_sec": payload.get("uptime_sec"),
            "last_request": payload.get("last_request"),
            "interactive_sim": payload.get("interactive_sim"),
            "sim_job": payload.get("sim_job"),
            "worker_hint": payload.get("worker_hint"),
        }
        path.write_text(json.dumps(slim, indent=2), encoding="utf-8")
    except Exception:
        # Never fail health because of disk/IO.
        pass
