"""
FILE GUIDE — one-step undo of the last simulation job
=====================================================
What this file does:
    Keeps a single checkpoint of the open save, taken at the start of a sim
    job (Next Event, sim day, sim-to-date, bulk milestone, offseason confirm).
    Restore copies that snapshot back over the open save and then deletes it,
    so a second undo does nothing until another sim runs.

    The checkpoint is a sidecar next to the open database (``*.undo-checkpoint``),
    not a ``.sim`` the commissioner manages. Roster edits and berth assigns do
    not take a checkpoint. Edits made before the job are inside the snapshot
    and survive restore. Restore puts the whole save back to the moment the
    last job started.

Who calls it:
    backend.routers.sim (sync advances and undo endpoints),
    backend.sim.jobs.enqueue_simulation_job (background jobs),
    backend.world_io when a save is copied, renamed, or deleted.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.database import SessionLocal, get_active_db_path, init_db, rebind_engine


CHECKPOINT_DB_SUFFIX = ".undo-checkpoint"
CHECKPOINT_META_SUFFIX = ".undo-checkpoint.json"
_UNBOUND_NAME = ".unbound.sqlite3"


class SimUndoBusy(RuntimeError):
    """Raised when undo is requested while a simulation job is still running."""


def _active_sim_path() -> Path | None:
    """Filesystem path of the open save, or None when no world is loaded."""
    path = get_active_db_path()
    if path is None or not path.is_file():
        return None
    if path.name == _UNBOUND_NAME:
        return None
    return path.resolve()


def checkpoint_db_path(sim_path: Path) -> Path:
    """Sidecar database for ``sim_path``. Not a ``.sim`` save."""
    return Path(str(Path(sim_path)) + CHECKPOINT_DB_SUFFIX)


def checkpoint_meta_path(sim_path: Path) -> Path:
    """Small JSON record of when the sidecar was taken."""
    return Path(str(Path(sim_path)) + CHECKPOINT_META_SUFFIX)


def _remove_file(path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        side = Path(str(path) + suffix) if suffix else path
        try:
            side.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


def discard_sim_checkpoint(sim_path: Path | None) -> None:
    """Delete the undo sidecar for one save, if it exists."""
    if sim_path is None:
        return
    resolved = Path(sim_path)
    _remove_file(checkpoint_db_path(resolved))
    _remove_file(checkpoint_meta_path(resolved))
    _remove_file(Path(str(checkpoint_db_path(resolved)) + ".tmp"))


def tournament_start_checkpoint_db_path(tournament_id: int) -> Path | None:
    sim_path = _active_sim_path()
    if sim_path is None:
        return None
    return sim_path.with_name(
        f"{sim_path.name}.tournament-{int(tournament_id)}.start-checkpoint"
    )


def capture_tournament_start_checkpoint(tournament_id: int) -> bool:
    """Capture the first world state for a tournament edition, once only."""
    sim_path = _active_sim_path()
    checkpoint = tournament_start_checkpoint_db_path(tournament_id)
    if sim_path is None or checkpoint is None or checkpoint.is_file():
        return False
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(checkpoint) + ".tmp")
    _remove_file(tmp)
    source = sqlite3.connect(str(sim_path), timeout=30)
    try:
        source.execute("PRAGMA busy_timeout=30000")
        target = sqlite3.connect(str(tmp))
        try:
            source.backup(target)
            target.commit()
        finally:
            target.close()
    finally:
        source.close()
    tmp.replace(checkpoint)
    return True


def restore_tournament_start_checkpoint(tournament_id: int) -> bool:
    """Restore the whole open save to the start of a tournament edition."""
    sim_path = _active_sim_path()
    checkpoint = tournament_start_checkpoint_db_path(tournament_id)
    if sim_path is None or checkpoint is None or not checkpoint.is_file():
        return False
    _assert_no_active_job()
    try:
        rebind_engine(None)
        for suffix in ("-wal", "-shm"):
            try:
                Path(str(sim_path) + suffix).unlink()
            except FileNotFoundError:
                pass
        restored_tmp = Path(str(sim_path) + ".tournament-restart.tmp")
        shutil.copy2(checkpoint, restored_tmp)
        restored_tmp.replace(sim_path)
        _remove_file(checkpoint)
        _remove_file(Path(str(checkpoint) + ".tmp"))
    finally:
        rebind_engine(sim_path)
        init_db()
    try:
        from backend.world_io import mark_dirty, write_sim_meta_cache_for_active

        write_sim_meta_cache_for_active()
        mark_dirty()
    except Exception:
        pass
    return True


def relocate_sim_checkpoint(src: Path, dest: Path) -> None:
    """Copy the undo sidecar so it stays with a renamed or saved-as copy."""
    src_db = checkpoint_db_path(src)
    if not src_db.is_file():
        discard_sim_checkpoint(dest)
        return
    dest_db = checkpoint_db_path(dest)
    dest_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_db, dest_db)
    src_meta = checkpoint_meta_path(src)
    if src_meta.is_file():
        shutil.copy2(src_meta, checkpoint_meta_path(dest))
    else:
        _remove_file(checkpoint_meta_path(dest))


def _read_meta(sim_path: Path) -> dict[str, Any]:
    meta_path = checkpoint_meta_path(sim_path)
    if not meta_path.is_file():
        return {}
    try:
        payload = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def undo_status() -> dict[str, Any]:
    """Report whether the open save has a one-step sim checkpoint."""
    sim_path = _active_sim_path()
    if sim_path is None:
        return {"available": False, "captured_at": None, "label": None}
    db_path = checkpoint_db_path(sim_path)
    if not db_path.is_file():
        return {"available": False, "captured_at": None, "label": None}
    meta = _read_meta(sim_path)
    return {
        "available": True,
        "captured_at": meta.get("captured_at"),
        "label": meta.get("label"),
    }


def capture_sim_checkpoint(*, label: str) -> dict[str, Any]:
    """
    Replace the rotating checkpoint with a consistent copy of the open save.

    Uses SQLite's backup API so the WAL is included without publishing a second
    ``.sim``. Called only at sim-job start, before that job writes.
    """
    sim_path = _active_sim_path()
    if sim_path is None:
        return {"available": False, "captured_at": None, "label": None}

    dest = checkpoint_db_path(sim_path)
    tmp = Path(str(dest) + ".tmp")
    dest.parent.mkdir(parents=True, exist_ok=True)
    _remove_file(tmp)

    source = sqlite3.connect(str(sim_path), timeout=30)
    try:
        source.execute("PRAGMA busy_timeout=30000")
        target = sqlite3.connect(str(tmp))
        try:
            source.backup(target)
            target.commit()
        finally:
            target.close()
    finally:
        source.close()

    tmp.replace(dest)
    captured_at = datetime.now(timezone.utc).isoformat()
    clean_label = (label or "sim").strip()[:80] or "sim"
    checkpoint_meta_path(sim_path).write_text(
        json.dumps({"captured_at": captured_at, "label": clean_label}, indent=2),
        encoding="utf-8",
    )
    return {"available": True, "captured_at": captured_at, "label": clean_label}


def _assert_no_active_job() -> None:
    from backend.sim.jobs import get_active_job, recover_stale_simulation_jobs

    db = SessionLocal()
    try:
        recover_stale_simulation_jobs(db)
        active = get_active_job(db)
        if active is not None:
            raise SimUndoBusy("A simulation is running. Wait for it to finish before undoing.")
    finally:
        db.close()


def restore_last_sim_checkpoint() -> dict[str, Any]:
    """
    Put the open save back to the checkpoint and consume it.

    A missing checkpoint is a no-op (``restored`` false) so a second undo does
    nothing until another sim captures a new one.
    """
    sim_path = _active_sim_path()
    checkpoint = checkpoint_db_path(sim_path) if sim_path is not None else None
    if sim_path is None or checkpoint is None or not checkpoint.is_file():
        return {
            "restored": False,
            "available": False,
            "message": "No sim step to undo.",
        }

    _assert_no_active_job()

    try:
        # Drop the live engine so Windows will let us replace the save file.
        rebind_engine(None)
        for suffix in ("-wal", "-shm"):
            try:
                Path(str(sim_path) + suffix).unlink()
            except FileNotFoundError:
                pass
        restored_tmp = Path(str(sim_path) + ".undo-restore.tmp")
        shutil.copy2(checkpoint, restored_tmp)
        restored_tmp.replace(sim_path)
        discard_sim_checkpoint(sim_path)
    finally:
        rebind_engine(sim_path)
        init_db()

    try:
        from backend.world_io import mark_dirty, write_sim_meta_cache_for_active

        write_sim_meta_cache_for_active()
        mark_dirty()
    except Exception:
        pass

    return {
        "restored": True,
        "available": False,
        "message": "Restored the world to before the last sim.",
    }
