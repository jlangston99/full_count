"""SIM-459 — on-demand full save repair (not on API boot)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from backend.config import get_settings
from backend import save_repair
from backend import world_io
from backend.seed import RepairCancelled, repair_database


@pytest.fixture(autouse=True)
def _reset_repair_job():
    """Keep in-process job state isolated across tests."""
    with save_repair._job_lock:
        save_repair._job_state.update(
            {
                "job_id": None,
                "running": False,
                "cancel": False,
                "status": "idle",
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
        )
    yield


def test_repair_database_reports_progress_and_honors_cancel(tmp_path, monkeypatch):
    """Checkpoints emit progress; cancel between steps raises RepairCancelled."""
    saves = tmp_path / "saves"
    templates = tmp_path / "templates"
    saves.mkdir()
    templates.mkdir()
    monkeypatch.setenv("OOTP_SAVES_DIR", str(saves))
    monkeypatch.setenv("OOTP_TEMPLATES_DIR", str(templates))
    get_settings.cache_clear()

    sim = saves / "repair-progress.sim"
    world_io._seed_database_at_path(sim, profile="empty")
    world_io.activate_sim(sim, dirty=False, run_repair=False)

    seen: list[str] = []
    cancel_after = {"n": 2}

    def on_progress(info):
        seen.append(info["step"])

    def should_cancel():
        return len(seen) >= cancel_after["n"]

    with pytest.raises(RepairCancelled):
        repair_database(on_progress=on_progress, should_cancel=should_cancel)

    assert len(seen) >= 2
    get_settings.cache_clear()


def test_start_repair_job_sync_completes(tmp_path, monkeypatch):
    saves = tmp_path / "saves"
    templates = tmp_path / "templates"
    saves.mkdir()
    templates.mkdir()
    monkeypatch.setenv("OOTP_SAVES_DIR", str(saves))
    monkeypatch.setenv("OOTP_TEMPLATES_DIR", str(templates))
    get_settings.cache_clear()

    sim = saves / "repair-job.sim"
    world_io._seed_database_at_path(sim, profile="empty")
    world_io.activate_sim(sim, dirty=False, run_repair=False)

    job = save_repair.start_repair_job(sync=True)
    assert job["status"] == "completed"
    assert job["running"] is False
    assert job["pct"] == 100
    get_settings.cache_clear()


def test_start_repair_job_requires_active_world(tmp_path, monkeypatch):
    saves = tmp_path / "saves"
    templates = tmp_path / "templates"
    saves.mkdir()
    templates.mkdir()
    monkeypatch.setenv("OOTP_SAVES_DIR", str(saves))
    monkeypatch.setenv("OOTP_TEMPLATES_DIR", str(templates))
    get_settings.cache_clear()

    from backend.database import rebind_engine, init_db

    rebind_engine(memory=True)
    init_db()
    # No active pointer / file world
    monkeypatch.setattr(world_io, "has_active_world", lambda: False)

    with pytest.raises(RuntimeError, match="No active world"):
        save_repair.start_repair_job(sync=True)
    get_settings.cache_clear()


def test_clear_stale_schema_locks_force_and_aged(tmp_path):
    """force=True and aged locks must not permanently brick boot."""
    import time

    from backend.database import clear_stale_schema_locks

    aged = tmp_path / "aged.sim.schema.lock"
    aged.write_text(f"pid={os.getpid()}\n", encoding="utf-8")
    # Make mtime old enough that age fallback treats it as stale even if PID is us.
    old = time.time() - 900
    os.utime(aged, (old, old))

    removed = clear_stale_schema_locks(tmp_path)
    assert removed >= 1
    assert not aged.exists()

    live = tmp_path / "force.sim.schema.lock"
    live.write_text(f"pid={os.getpid()}\n", encoding="utf-8")
    removed_force = clear_stale_schema_locks(tmp_path, force=True)
    assert removed_force >= 1
    assert not live.exists()


def test_schema_lock_pid_reuse_treated_as_stale(tmp_path, monkeypatch):
    """Live PID whose create time is after the lock write is PID reuse — clear it."""
    import time

    from backend import database as db

    lock = tmp_path / "reuse.sim.schema.lock"
    started = time.time() - 30
    lock.write_text(f"pid={os.getpid()}\nstarted={started:.3f}\n", encoding="utf-8")
    os.utime(lock, (started, started))

    monkeypatch.setattr(db, "_pid_appears_alive", lambda _pid: True)
    # Process "created" well after the lock → cannot be the original owner.
    monkeypatch.setattr(db, "_process_create_time", lambda _pid: started + 60.0)

    removed = db.clear_stale_schema_locks(tmp_path)
    assert removed >= 1
    assert not lock.exists()


def test_schema_lock_timeout_message_is_actionable(tmp_path, monkeypatch):
    """Lock timeout errors must name restart-dev / schema.lock remediation."""
    from backend import database as db

    lock = tmp_path / "held.sim.schema.lock"
    lock.write_text(f"pid={os.getpid()}\nstarted={__import__('time').time():.3f}\n", encoding="utf-8")

    monkeypatch.setattr(db, "_schema_lock_path", lambda: lock)
    monkeypatch.setattr(db, "_pid_appears_alive", lambda _pid: True)
    monkeypatch.setattr(db, "_process_create_time", lambda _pid: __import__("time").time() - 10.0)
    monkeypatch.setattr(db, "_remove_stale_schema_lock", lambda *_a, **_k: False)

    with pytest.raises(RuntimeError, match="restart-dev|schema\\.lock") as excinfo:
        db._acquire_schema_lock(timeout_seconds=0.15)
    msg = str(excinfo.value)
    assert "Timed out" in msg and "schema migration" in msg.lower()


def test_sim499_custom_only_ladder_resolves_without_legacy_builtins():
    """SIM-499 residual P0: a world BQ ladder must resolve from custom rows.

    SIM-488 removed the premade pack, but an interrupted edit left dangling
    references to deleted builtin symbols (``_expand_disabled_keys``,
    ``BUILTIN_SPECS``, ``BUILTIN_BY_ID``, ``_USE_BUILTINS_KEY``). ``world_io``
    calls ``ladder_field_rows`` while starting/loading a save, so those names
    surfaced as HTTP 500 on ``POST /api/world/new``.
    """
    from backend import bq_auto_adjust as bq

    custom = {
        "_use_builtins": True,  # legacy flag must be harmless
        "_disabled": ["world_cup_quarterfinal"],
        "_extra": [
            {
                "id": "extra_custom_elo",
                "kind": "elo",
                "params": {"rating": 1650},
                "rung": 3,
                "enabled": True,
            }
        ],
    }
    assert bq.normalize_ladder(custom) == {}
    assert bq.use_builtins_enabled(custom) is True

    rows = bq.ladder_field_rows(custom)
    assert len(rows) == 1
    assert rows[0]["key"] == "extra_custom_elo"
    assert rows[0]["builtin"] is False
    assert "1650" in str(rows[0]["label"])

    # Unsaved-world stand-in must not explode or invent premade rows.
    assert bq.ladder_field_rows(bq.empty_world_ladder()) == []
    assert bq.resolve_rows(None) == []
    # Legacy public row dicts rehydrate without consulting BUILTIN_BY_ID.
    rehydrated = bq.resolve_rows([{"key": "custom_elo", "kind": "elo", "rung": 4}])
    assert len(rehydrated) == 1
    assert rehydrated[0].id == "custom_elo"
    assert rehydrated[0].builtin is False
