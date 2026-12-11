"""SIM-309: one rotating checkpoint undoes the last sim job only."""

from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal, get_active_db_path, rebind_engine
from backend.main import app
from backend.models import CurrentSeasonState, Player, SimulationJob, SimulationResult
from backend.seed import seed_database
from backend.sim.jobs import enqueue_simulation_job
from backend.sim.undo import (
    capture_sim_checkpoint,
    checkpoint_db_path,
    discard_sim_checkpoint,
    undo_status,
)
from backend.world_io import list_saves


client = TestClient(app)


def setup_module() -> None:
    seed_database()


def _clock() -> tuple:
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        results = db.scalar(select(SimulationResult.id).order_by(SimulationResult.id.desc()).limit(1))
        return (
            state.season,
            state.current_phase,
            state.phase_day,
            state.current_date,
            bool(state.paused_for_review),
            results,
        )
    finally:
        db.close()


def _clear_checkpoint() -> None:
    discard_sim_checkpoint(get_active_db_path())


def test_undo_disabled_until_a_sim_runs() -> None:
    _clear_checkpoint()
    payload = client.get("/api/sim/undo").json()
    assert payload["available"] is False
    second = client.post("/api/sim/undo").json()
    assert second["restored"] is False
    assert second["available"] is False


def test_roster_patch_does_not_create_a_checkpoint() -> None:
    _clear_checkpoint()
    db = SessionLocal()
    try:
        player = db.scalar(select(Player).limit(1))
        assert player is not None
        player_id = player.id
        original = player.name
    finally:
        db.close()

    edited = f"{original} UndoEdit"
    response = client.patch(f"/api/players/{player_id}", json={"name": edited})
    assert response.status_code == 200
    assert client.get("/api/sim/undo").json()["available"] is False

    client.patch(f"/api/players/{player_id}", json={"name": original})


def test_next_event_undo_restores_clock_and_keeps_prior_roster_edit() -> None:
    _clear_checkpoint()
    db = SessionLocal()
    try:
        player = db.scalar(select(Player).limit(1))
        assert player is not None
        player_id = player.id
        original = player.name
    finally:
        db.close()

    edited = f"{original} Kept"
    assert client.patch(f"/api/players/{player_id}", json={"name": edited}).status_code == 200
    before = _clock()

    advanced = client.post("/api/sim/next-event")
    assert advanced.status_code == 200, advanced.text
    after = _clock()
    assert after != before, advanced.text
    assert client.get("/api/sim/undo").json()["available"] is True

    db = SessionLocal()
    try:
        assert db.get(Player, player_id).name == edited
    finally:
        db.close()

    restored = client.post("/api/sim/undo")
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["restored"] is True
    assert body["available"] is False
    assert _clock() == before

    db = SessionLocal()
    try:
        assert db.get(Player, player_id).name == edited
    finally:
        db.close()

    again = client.post("/api/sim/undo").json()
    assert again["restored"] is False
    assert _clock() == before
    assert client.get("/api/sim/undo").json()["available"] is False

    client.patch(f"/api/players/{player_id}", json={"name": original})


def test_checkpoint_is_not_a_managed_sim_save() -> None:
    _clear_checkpoint()
    capture_sim_checkpoint(label="next-event")
    path = checkpoint_db_path(get_active_db_path())
    assert path.is_file()
    assert not path.name.endswith(".sim")
    listed = {item.get("filename") for item in list_saves()}
    assert path.name not in listed
    assert undo_status()["label"] == "next-event"
    _clear_checkpoint()


def test_checkpoint_is_local_to_the_open_save(tmp_path) -> None:
    _clear_checkpoint()
    original = get_active_db_path()
    assert original is not None
    before = _clock()
    capture_sim_checkpoint(label="to_date")

    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        state.phase_day = int(state.phase_day) + 3
        db.commit()
        bumped = state.phase_day
    finally:
        db.close()

    other = tmp_path / "other-save.sqlite3"
    rebind_engine(None)
    try:
        other.write_bytes(original.read_bytes())
    finally:
        rebind_engine(other)

    assert undo_status()["available"] is False
    assert client.post("/api/sim/undo").json()["restored"] is False

    rebind_engine(original)
    assert undo_status()["available"] is True
    restored = client.post("/api/sim/undo").json()
    assert restored["restored"] is True
    assert _clock()[2] == before[2]
    assert _clock()[2] != bumped
    assert undo_status()["available"] is False


def test_enqueue_captures_before_the_job_row(monkeypatch) -> None:
    _clear_checkpoint()

    class _FakeProcess:
        def __init__(self, *args, **kwargs) -> None:
            self.pid = 99999999

        def start(self) -> None:
            return None

        def is_alive(self) -> bool:
            return True

    monkeypatch.setattr("backend.sim.jobs._CTX.Process", _FakeProcess)

    db = SessionLocal()
    job_id = None
    try:
        job = enqueue_simulation_job(db, "to_date", {"target_date": "2001-04-02"})
        job_id = job.id
        checkpoint = checkpoint_db_path(get_active_db_path())
        assert checkpoint.is_file()
        with sqlite3.connect(str(checkpoint)) as conn:
            found = conn.execute(
                "SELECT id FROM simulation_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        assert found is None
    finally:
        if job_id is not None:
            row = db.get(SimulationJob, job_id)
            if row is not None:
                row.status = "cancelled"
                row.worker_pid = None
                db.commit()
        db.close()
        _clear_checkpoint()
