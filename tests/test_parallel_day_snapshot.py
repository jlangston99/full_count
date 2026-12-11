"""Tests for parallel sim-day snapshot cleanup (SIM-268)."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock

from backend.sim import parallel_day


def setup_module() -> None:
    from backend.seed import seed_database

    seed_database()


def test_release_snapshot_unlinks_closed_file_without_checkpoint(tmp_path, monkeypatch) -> None:
    """A closed DELETE-journal snapshot unlinks immediately (SIM-334 v5).

    Checkpointing first reopened the file and Windows held that handle long
    enough to stall every fat day.
    """
    import gc

    from backend import database

    snapshot = tmp_path / "ootp-sim-day-free.sqlite3"
    conn = sqlite3.connect(str(snapshot))
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    del conn
    gc.collect()

    def boom(*_args, **_kwargs) -> None:
        raise AssertionError("closed snapshot must not be checkpointed before unlink")

    monkeypatch.setattr(database, "_force_wal_release", boom)
    parallel_day._release_snapshot_files(snapshot)
    assert not snapshot.exists()
    assert not Path(str(snapshot) + "-wal").exists()
    assert not Path(str(snapshot) + "-shm").exists()


def test_release_snapshot_warns_when_file_locked(tmp_path, caplog) -> None:
    """Unlink while a handle holds the snapshot must warn, not fail the day."""
    snapshot = tmp_path / "ootp-sim-day-locked.sqlite3"
    snapshot.write_text("sqlite", encoding="utf-8")
    conn = sqlite3.connect(str(snapshot))
    try:
        with caplog.at_level(logging.WARNING, logger="backend.sim.parallel_day"):
            parallel_day._release_snapshot_files(snapshot)
        assert any("parallel sim snapshot" in record.message.lower() for record in caplog.records)
        assert snapshot.exists()
    finally:
        conn.close()

    parallel_day._release_snapshot_files(snapshot)
    assert not snapshot.exists()


def test_sqlite_readonly_url_opens_on_windows(tmp_path) -> None:
    """Readonly URI must include uri=true so Windows can open the snapshot."""
    from sqlalchemy import create_engine, text

    from backend.database import sqlite_readonly_url_for_path

    snapshot = tmp_path / "ootp-sim-day-ro.sqlite3"
    with sqlite3.connect(str(snapshot)) as conn:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO t (id) VALUES (1)")
        conn.commit()

    url = sqlite_readonly_url_for_path(snapshot)
    assert "mode=ro" in url
    assert "uri=true" in url

    engine = create_engine(url, future=True, connect_args={"check_same_thread": False, "timeout": 30})
    try:
        with engine.connect() as conn:
            assert conn.execute(text("SELECT id FROM t")).scalar() == 1
    finally:
        engine.dispose()


def test_rebind_engine_readonly_opens_snapshot(tmp_path) -> None:
    """Worker-style rebind_engine(readonly=True) must open a real snapshot file."""
    from sqlalchemy import text

    from backend.database import SessionLocal, rebind_engine

    snapshot = tmp_path / "ootp-sim-day-rebind.sqlite3"
    with sqlite3.connect(str(snapshot)) as conn:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO t (id) VALUES (7)")
        conn.commit()

    previous = None
    try:
        from backend.database import get_active_db_path

        previous = get_active_db_path()
        rebind_engine(snapshot, readonly=True)
        db = SessionLocal()
        try:
            assert db.execute(text("SELECT id FROM t")).scalar() == 7
        finally:
            db.close()
    finally:
        rebind_engine(memory=True, checkpoint=False)
        if previous is not None and previous.exists():
            rebind_engine(previous)


def test_worker_rebinds_off_snapshot_after_simulate(monkeypatch, tmp_path) -> None:
    snapshot = tmp_path / "snap.sqlite3"
    snapshot.write_text("sqlite", encoding="utf-8")
    rebind_calls: list[dict] = []

    def fake_rebind(db_path=None, *, memory=False, readonly=False, checkpoint=True):  # noqa: ANN001
        rebind_calls.append(
            {
                "path": Path(db_path) if db_path else None,
                "memory": memory,
                "readonly": readonly,
                "checkpoint": checkpoint,
            }
        )

    def fake_simulate_game(*_args, **_kwargs):  # noqa: ANN002, ANN003
        return {"ok": True}

    monkeypatch.setattr("backend.database.rebind_engine", fake_rebind)
    monkeypatch.setattr("backend.sim.engine.simulate_game", fake_simulate_game)

    result = parallel_day._worker_simulate_game((1, str(snapshot), 42))

    assert result == {"ok": True}
    assert rebind_calls[0]["path"] == snapshot
    assert rebind_calls[0]["readonly"] is True
    assert rebind_calls[-1] == {
        "path": None,
        "memory": True,
        "readonly": False,
        "checkpoint": False,
    }


def test_repair_snapshot_adds_ballpark_id(tmp_path) -> None:
    """Pre-migration VACUUM copies must gain teams.ballpark_id before workers run."""
    snapshot = tmp_path / "ootp-sim-day-old.sqlite3"
    with sqlite3.connect(str(snapshot)) as conn:
        conn.execute("CREATE TABLE teams (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO teams (id, name) VALUES (1, 'Test')")
        conn.commit()

    parallel_day._repair_snapshot_schema(snapshot)

    with sqlite3.connect(str(snapshot)) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(teams)")}
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert "ballpark_id" in cols
    assert "team_ballpark_history" in tables


def test_repair_snapshot_adds_sim245_stats_columns(tmp_path) -> None:
    """Pre-SIM-245 VACUUM copies must gain cg/sho/qs/etc before workers SELECT."""
    from backend.database import PLAYER_SEASON_STATS_COLUMN_ADDITIONS

    snapshot = tmp_path / "ootp-sim-day-pre245.sqlite3"
    with sqlite3.connect(str(snapshot)) as conn:
        conn.execute(
            """
            CREATE TABLE player_season_stats (
                id INTEGER PRIMARY KEY,
                player_id INTEGER NOT NULL,
                season INTEGER NOT NULL,
                games INTEGER DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE box_score_line_players (
                id INTEGER PRIMARY KEY,
                game_id INTEGER NOT NULL,
                player_id INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE player_tournament_stats (
                id INTEGER PRIMARY KEY,
                player_id INTEGER NOT NULL,
                tournament_id INTEGER NOT NULL
            )
            """
        )
        conn.commit()

    parallel_day._repair_snapshot_schema(snapshot)

    required = {"cg", "sho", "qs", "gf", "irs", "ph", "pr"}
    assert required <= set(PLAYER_SEASON_STATS_COLUMN_ADDITIONS)
    with sqlite3.connect(str(snapshot)) as conn:
        season_cols = {row[1] for row in conn.execute("PRAGMA table_info(player_season_stats)")}
        box_cols = {row[1] for row in conn.execute("PRAGMA table_info(box_score_line_players)")}
        tourney_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(player_tournament_stats)")
        }
    assert required <= season_cols
    assert required <= box_cols
    assert required <= tourney_cols


def test_run_games_in_worker_pool_releases_snapshot_and_keeps_pool(monkeypatch, tmp_path) -> None:
    """Success path deletes the per-day snapshot; the spawn pool stays warm for the next slate."""
    snapshot = tmp_path / "ootp-sim-day-test.sqlite3"
    snapshot.write_text("sqlite", encoding="utf-8")
    order: list[tuple[str, object]] = []

    def fake_vacuum(_db):  # noqa: ANN001
        return snapshot

    def fake_shutdown(*, wait: bool = False) -> None:
        order.append(("shutdown", wait))

    def fake_release(path: Path) -> None:
        order.append(("release", path))

    fake_pool = MagicMock()
    fake_pool.map.return_value = [{"game_id": 1}, {"game_id": 2}]

    monkeypatch.setattr(parallel_day, "_snapshot_via_vacuum", fake_vacuum)
    monkeypatch.setattr(parallel_day, "shutdown_day_worker_pool", fake_shutdown)
    monkeypatch.setattr(parallel_day, "_release_snapshot_files", fake_release)
    monkeypatch.setattr(parallel_day, "_POOL", fake_pool)
    monkeypatch.setattr(parallel_day, "_POOL_SIZE", 2)

    results = parallel_day.run_games_in_worker_pool(
        db_path="ignored",
        game_ids=[1, 2],
        seeds=[10, 20],
        max_workers=2,
        parent_db=MagicMock(),
    )

    assert results == [{"game_id": 1}, {"game_id": 2}]
    assert order == [("release", snapshot)]


def test_run_games_in_worker_pool_returns_when_unlink_fails(monkeypatch, tmp_path, caplog) -> None:
    """Day outcomes must commit even if temp snapshot deletion fails after retries."""
    from backend.world_io import SimFileInUseError

    snapshot = tmp_path / "ootp-sim-day-stuck.sqlite3"
    snapshot.write_text("sqlite", encoding="utf-8")

    def fake_vacuum(_db):  # noqa: ANN001
        return snapshot

    def always_locked(path, **_kwargs):  # noqa: ANN001
        raise SimFileInUseError(path)

    real_unlink = Path.unlink

    def locked_unlink(self, *args, **kwargs):  # noqa: ANN001
        if self == snapshot or str(self).startswith(str(snapshot)):
            error = OSError(32, "The process cannot access the file because it is being used by another process")
            error.winerror = 32
            raise error
        return real_unlink(self, *args, **kwargs)

    fake_pool = MagicMock()
    fake_pool.map.return_value = [{"runs": 3}]

    monkeypatch.setattr(parallel_day, "_snapshot_via_vacuum", fake_vacuum)
    monkeypatch.setattr(parallel_day, "shutdown_day_worker_pool", lambda **_: None)
    monkeypatch.setattr(Path, "unlink", locked_unlink)
    monkeypatch.setattr("backend.world_io._unlink_with_retry", always_locked)
    monkeypatch.setattr(parallel_day, "_POOL", fake_pool)
    monkeypatch.setattr(parallel_day, "_POOL_SIZE", 2)

    with caplog.at_level(logging.WARNING, logger="backend.sim.parallel_day"):
        results = parallel_day.run_games_in_worker_pool(
            db_path="ignored",
            game_ids=[1, 2],
            seeds=[1, 2],
            max_workers=2,
            parent_db=MagicMock(),
        )

    assert results == [{"runs": 3}]
    assert any("parallel sim snapshot" in record.message.lower() for record in caplog.records)
    assert snapshot.exists()


def test_release_sim_path_does_not_close_active_save_session(tmp_path) -> None:
    """Temp snapshot cleanup must not detach the parent session (bulk-sim stuck queue)."""
    from sqlalchemy.orm import object_session

    from backend.database import SessionLocal, get_active_db_path, release_sim_path
    from backend.models import CurrentSeasonState

    active = get_active_db_path()
    assert active is not None

    snapshot = tmp_path / "ootp-sim-day-harmless.sqlite3"
    snapshot.write_bytes(b"not-a-real-db")

    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        assert object_session(state) is db

        release_sim_path(snapshot)

        assert object_session(state) is db
        assert state.phase_day is not None
    finally:
        db.close()


def test_run_simulation_job_shuts_down_pool_with_wait(monkeypatch) -> None:
    from backend.database import SessionLocal, get_active_db_path
    from backend.models import SimulationJob
    from backend.sim.jobs import create_simulation_job, run_simulation_job

    waits: list[bool] = []

    def fake_shutdown(*, wait: bool = False) -> None:
        waits.append(wait)

    monkeypatch.setattr("backend.sim.parallel_day.shutdown_day_worker_pool", fake_shutdown)

    active = get_active_db_path()
    assert active is not None

    db = SessionLocal()
    try:
        job = create_simulation_job(db, "advance_days", {"days": 1})
        job_id = job.id
    finally:
        db.close()

    run_simulation_job(job_id, str(active))

    assert waits == [True]

    db = SessionLocal()
    try:
        job = db.get(SimulationJob, job_id)
        assert job is not None
        assert job.status == "completed"
    finally:
        db.close()


def test_snapshot_uses_backup_and_skips_init_when_schema_ready(monkeypatch) -> None:
    """Fat-day copies must not re-migrate the live save on every slate (SIM-334)."""
    from backend.database import SessionLocal, init_db, schema_ready_for_workers
    from backend.seed import seed_database

    seed_database()
    init_db()
    assert schema_ready_for_workers()

    def boom() -> None:
        raise AssertionError("init_db should not run on a ready schema")

    monkeypatch.setattr("backend.database.init_db", boom)

    db = SessionLocal()
    snapshot = None
    try:
        snapshot = parallel_day._snapshot_via_vacuum(db)
        assert snapshot.is_file()
        with sqlite3.connect(str(snapshot)) as conn:
            tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert "games" in tables
        assert str(journal).lower() == "delete"
    finally:
        db.close()
        if snapshot is not None:
            parallel_day._release_snapshot_files(snapshot)
