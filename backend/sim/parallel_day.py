"""
FILE GUIDE — Parallel same-day game simulation (SIM-41)
=======================================================
What this file does:
    Runs a slate of games across spawn-safe worker processes. Each worker
    simulates one game in memory (full PA-level resolution + box lines) against
    a read-only SQLite snapshot, then returns a picklable outcome. The parent
    process is the sole writer of the live .sim file.

Who calls it:
    backend.sim.engine.simulate_games_batch (bulk league days / tournament rounds).

    Windows notes:
    Uses multiprocessing get_context("spawn"). Snapshots use SQLite's backup API
    so workers never contend with the parent's writer lock (VACUUM INTO used to
    rewrite the whole save every fat day). Cleanup unlinks that closed copy
    directly; checkpointing it first stalled every fat day on Windows. Auto mode
    uses up to min(cpu_count, 8) workers when a slate has 8+ games; smaller days stay sequential (snapshot
    overhead otherwise wins). The process pool stays warm across days (SIM-298 B).
    Override with OOTP_SIM_DAY_WORKERS.
"""

from __future__ import annotations

import logging
import os
import random
import sqlite3
import tempfile
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from multiprocessing import get_context
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

_ENV_WORKERS = "OOTP_SIM_DAY_WORKERS"
# Parallel day sims (spawn workers + VACUUM snapshot). Off for small slates;
# set OOTP_SIM_DAY_WORKERS=0 to force sequential always.
# SIM-298 B: use more cores than the SIM-41 cap of 4, still bounded so a
# 16-core box does not spawn a worker per game.
_MIN_GAMES_FOR_PARALLEL = 8
_MAX_AUTO_WORKERS = 8


def _auto_max_workers() -> int:
    """Default pool size: every core up to 8."""
    cpus = os.cpu_count() or 4
    return max(1, min(cpus, _MAX_AUTO_WORKERS))

_POOL: ProcessPoolExecutor | None = None
_POOL_SIZE: int | None = None

logger = logging.getLogger(__name__)


@dataclass
class SnapStats:
    """Ephemeral counting line used inside workers (never an ORM row)."""

    games: int = 0
    pa: int = 0
    ab: int = 0
    hits: int = 0
    doubles: int = 0
    triples: int = 0
    hr: int = 0
    runs: int = 0
    rbi: int = 0
    bb: int = 0
    so: int = 0
    sb: int = 0
    cs: int = 0
    hbp: int = 0
    sf: int = 0
    gdp: int = 0
    errors: int = 0
    gs: int = 0
    ip: float = 0.0
    h: int = 0
    er: int = 0
    runs_allowed: int = 0
    hr_allowed: int = 0
    w: int = 0
    l: int = 0
    sv: int = 0
    hld: int = 0
    bs: int = 0
    cg: int = 0
    sho: int = 0
    qs: int = 0
    gf: int = 0
    irs: int = 0
    ph: int = 0
    pr: int = 0
    avg: float = 0.0
    obp: float = 0.0
    slg: float = 0.0
    ops: float = 0.0
    ops_plus: int = 100
    era: float = 0.0
    whip: float = 0.0
    era_plus: int = 100


def snap_stats_to_dict(stats: SnapStats) -> dict[str, Any]:
    return asdict(stats)


def apply_stat_delta(orm_row: object, delta: dict[str, Any]) -> None:
    """Add ephemeral worker deltas onto a season/tournament ORM stats row."""
    int_fields = (
        "games",
        "pa",
        "ab",
        "hits",
        "doubles",
        "triples",
        "hr",
        "runs",
        "rbi",
        "bb",
        "so",
        "sb",
        "cs",
        "hbp",
        "sf",
        "gdp",
        "errors",
        "gs",
        "h",
        "er",
        "runs_allowed",
        "hr_allowed",
        "w",
        "l",
        "sv",
        "hld",
        "bs",
        "cg",
        "sho",
        "qs",
        "gf",
        "irs",
        "ph",
        "pr",
    )
    for name in int_fields:
        if not hasattr(orm_row, name):
            continue
        add = int(delta.get(name, 0) or 0)
        if add:
            setattr(orm_row, name, int(getattr(orm_row, name) or 0) + add)
    if hasattr(orm_row, "ip"):
        add_ip = float(delta.get("ip", 0.0) or 0.0)
        if add_ip:
            orm_row.ip = round(float(orm_row.ip or 0.0) + add_ip, 1)


def day_worker_count(game_count: int) -> int:
    """How many spawn workers to use for a slate (1 => sequential)."""
    raw = os.environ.get(_ENV_WORKERS)
    if raw is not None:
        try:
            configured = int(raw)
        except ValueError:
            configured = _auto_max_workers()
    else:
        configured = _auto_max_workers()
    if configured <= 1 or game_count < 2:
        return 1
    if game_count < _MIN_GAMES_FOR_PARALLEL and raw is None:
        # Auto mode: skip parallel on tiny 6+8-style days (snapshot overhead wins).
        return 1
    cpus = os.cpu_count() or 4
    return max(1, min(configured, cpus, game_count))


def _snapshot_via_vacuum(db: Session) -> Path:
    """
    Create a consistent DB snapshot for spawn workers.

    Commits the parent session first (roster/cache warmups are already flushed).
    Copies via SQLite backup instead of VACUUM INTO so a fat league day does not
    rewrite the whole save. Schema repair runs only when this process has not
    already migrated the live file.
    """
    from backend.database import (
        _force_wal_release,
        _run_sqlite_with_retry,
        init_db,
        schema_ready_for_workers,
    )

    db.commit()
    parent_ready = schema_ready_for_workers()
    if not parent_ready:
        # Live world must include columns workers SELECT via ORM (SIM-268 UAT).
        init_db()
        db.commit()
        parent_ready = schema_ready_for_workers()

    fd, name = tempfile.mkstemp(prefix="ootp-sim-day-", suffix=".sqlite3")
    os.close(fd)
    dest = Path(name)
    dest.unlink(missing_ok=True)
    dest_sql = dest.resolve().as_posix().replace("'", "''")
    try:
        def _copy() -> None:
            # Same AUTOCOMMIT connection the old VACUUM INTO used, so we do not
            # open a second sqlite3 handle against a session that still holds the file.
            with db.get_bind().connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                raw = getattr(conn.connection, "dbapi_connection", None)
                if raw is not None and hasattr(raw, "backup"):
                    target = sqlite3.connect(str(dest), timeout=60)
                    try:
                        raw.backup(target)
                        try:
                            target.execute("PRAGMA journal_mode=DELETE")
                        except sqlite3.Error:
                            pass
                        target.commit()
                    finally:
                        target.close()
                else:
                    conn.execute(text(f"VACUUM INTO '{dest_sql}'"))
                conn.execute(text("PRAGMA wal_checkpoint(PASSIVE)"))

        _run_sqlite_with_retry(_copy)
        if not parent_ready:
            _repair_snapshot_schema(dest)
        _force_wal_release(dest)
    except Exception:
        _release_snapshot_files(dest)
        raise
    return dest


def _repair_snapshot_schema(snapshot: Path) -> None:
    """Ensure worker-required columns exist on a VACUUM snapshot (pre-migration saves)."""
    import sqlite3

    from backend.database import repair_orm_schema_sqlite, repair_season_awards_schema_sqlite

    with sqlite3.connect(str(snapshot), timeout=60) as conn:
        conn.execute("PRAGMA busy_timeout=60000")
        # SIM-276: generic ORM table/column sync (covers ballpark_id, cg, slot_key, …).
        repair_orm_schema_sqlite(conn)
        # Unique slot_key backfill + indexes still need an explicit pass (SIM-272).
        repair_season_awards_schema_sqlite(conn)
        conn.commit()
        # Prefer DELETE journal so spawn workers do not open a shared WAL.
        try:
            conn.execute("PRAGMA journal_mode=DELETE")
        except sqlite3.Error:
            pass


def _snapshot_sidecar_paths(snapshot: Path) -> list[Path]:
    """Main snapshot plus WAL/SHM sidecars that still exist on disk."""
    paths: list[Path] = []
    for suffix in ("", "-wal", "-shm"):
        side = Path(str(snapshot) + suffix) if suffix else snapshot
        if side.exists():
            paths.append(side)
    return paths


def _release_snapshot_files(snapshot: Path) -> None:
    """Remove temp snapshot and WAL/SHM sidecars; warn instead of failing the sim day.

    Workers already close the snapshot before this runs, and the copy is in
    DELETE journal mode. Unlink that closed file directly. Checkpointing it
    first reopens a handle Windows keeps for about 1.5s, which every fat day
    used to pay after the games were already done.
    """
    from backend.database import _force_wal_release
    from backend.world_io import SimFileInUseError, _is_file_in_use_error, _unlink_with_retry

    busy = False
    for side in _snapshot_sidecar_paths(snapshot):
        try:
            side.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            if _is_file_in_use_error(exc):
                busy = True
                continue
            logger.warning("Could not delete parallel sim snapshot %s: %s", side, exc)

    if not busy:
        return

    try:
        # Only when a handle is still open. Short timeout so a stuck file
        # cannot hold the calendar step.
        _force_wal_release(snapshot, timeout=0.2)
    except Exception:
        pass

    for side in _snapshot_sidecar_paths(snapshot):
        try:
            # A just-closed worker handle can linger ~1.5s on Windows. Wait
            # that out so the temp file is removed; the fast path above never
            # reaches this when the snapshot is already closed.
            _unlink_with_retry(side, attempts=6, base_delay=0.08)
        except SimFileInUseError as exc:
            logger.warning("Could not delete parallel sim snapshot %s: %s", side, exc)
        except OSError as exc:
            logger.warning("Could not delete parallel sim snapshot %s: %s", side, exc)


def shutdown_day_worker_pool(*, wait: bool = False) -> None:
    """Release the cached spawn pool (call after a bulk job or before world save)."""
    global _POOL, _POOL_SIZE
    if _POOL is not None:
        _POOL.shutdown(wait=wait, cancel_futures=True)
        _POOL = None
        _POOL_SIZE = None


def _worker_simulate_game(payload: tuple[int, str, int]) -> dict[str, Any]:
    """Spawn entry: bind snapshot DB, simulate one game in memory, return outcome."""
    game_id, db_path, seed = payload
    from backend.database import SessionLocal, _run_sqlite_with_retry, rebind_engine
    from backend.sim.engine import simulate_game

    os.environ["OOTP_SIM_WORKER_READONLY"] = "1"
    # Shared snapshot: read-only URI (no WAL) so peers never contend on journal flips.
    rebind_engine(Path(db_path), readonly=True)
    db = SessionLocal()
    try:
        def _run() -> dict[str, Any]:
            return simulate_game(
                db,
                game_id,
                rng=random.Random(seed),
                write_logs=False,
                flush=False,
                persist=False,
            )

        return _run_sqlite_with_retry(_run)
    finally:
        db.close()
        # Do not WAL-checkpoint the shared snapshot — other workers may still read it.
        rebind_engine(memory=True, checkpoint=False)


def run_games_in_worker_pool(
    *,
    db_path: str,
    game_ids: list[int],
    seeds: list[int],
    max_workers: int,
    parent_db: Session | None = None,
    parent_dbapi_conn: Any | None = None,
) -> list[dict[str, Any]]:
    """Simulate many games in spawn workers; preserve input order in results."""
    global _POOL, _POOL_SIZE
    del parent_dbapi_conn  # legacy kw; prefer parent_db + VACUUM INTO

    if len(game_ids) != len(seeds):
        raise ValueError("game_ids and seeds must be the same length")
    if max_workers <= 1 or len(game_ids) < 2:
        payloads = [(game_id, db_path, seed) for game_id, seed in zip(game_ids, seeds)]
        return [_worker_simulate_game(payload) for payload in payloads]

    if parent_db is None:
        raise ValueError("parent_db is required for parallel day simulation")

    snapshot = _snapshot_via_vacuum(parent_db)
    # Absolute path string — workers rebind via sqlite URI; relative paths break spawn cwd.
    snap_path = str(snapshot.resolve())
    payloads = [(game_id, snap_path, seed) for game_id, seed in zip(game_ids, seeds)]
    try:
        if _POOL is None or _POOL_SIZE != max_workers:
            if _POOL is not None:
                _POOL.shutdown(wait=False, cancel_futures=True)
            ctx = get_context("spawn")
            _POOL = ProcessPoolExecutor(max_workers=max_workers, mp_context=ctx)
            _POOL_SIZE = max_workers

        assert _POOL is not None
        # map() waits until each worker closes its snapshot connection.
        try:
            return list(_POOL.map(_worker_simulate_game, payloads, chunksize=1))
        except Exception:
            shutdown_day_worker_pool(wait=True)
            raise
    finally:
        # Pool stays warm for the next slate (SIM-298). Snapshot file is per day.
        _release_snapshot_files(snapshot)
