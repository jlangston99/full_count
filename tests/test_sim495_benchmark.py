"""SIM-548 / SIM-495: disposable-save benchmark gate for postseason and offseason."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.serial

from backend.benchmark import (
    copy_save_for_benchmark,
    fingerprint_save,
    live_save_path,
    run_benchmarks,
    _assert_disposable_path,
)
from backend.database import get_active_db_path, rebind_engine
from backend.perf import collect_runtime_metadata
from backend import database as database_mod


def test_runtime_metadata_includes_machine_and_wal_fields() -> None:
    metadata = collect_runtime_metadata(database_mod.engine)
    assert metadata["python"]
    assert metadata["sqlite"]
    assert metadata["cpu_count"]
    assert "journal_mode" in metadata
    assert "synchronous" in metadata
    assert "wal_autocheckpoint" in metadata


def test_benchmark_refuses_to_bind_the_live_save(tmp_path: Path) -> None:
    live = live_save_path()
    with pytest.raises(RuntimeError, match="abc.sim|saves directory"):
        _assert_disposable_path(live)
    disposable = tmp_path / "bench.sim"
    disposable.write_bytes(b"ok")
    _assert_disposable_path(disposable)


def test_copy_save_does_not_mutate_the_source(tmp_path: Path) -> None:
    source = tmp_path / "source.sim"
    source.write_bytes(b"live-shaped-save-bytes")
    before = fingerprint_save(source)
    copy_path = copy_save_for_benchmark(source)
    try:
        assert copy_path.is_file()
        assert copy_path.read_bytes() == source.read_bytes()
        assert copy_path.resolve() != source.resolve()
        copy_path.write_bytes(b"mutated-copy")
        after = fingerprint_save(source)
        assert after["sha256_16"] == before["sha256_16"]
        assert after["size"] == before["size"]
    finally:
        parent = copy_path.parent
        if parent.exists():
            for child in parent.iterdir():
                child.unlink(missing_ok=True)
            parent.rmdir()


def test_new_presets_run_on_disposable_world_and_restore_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Spawn workers inherit pytest's isolated DB env; sequential days keep the gate test stable.
    monkeypatch.setenv("OOTP_SIM_DAY_WORKERS", "0")
    sentinel = tmp_path / "active.sim"
    sentinel.write_bytes(b"do-not-touch")
    before = fingerprint_save(sentinel)
    previous = get_active_db_path()
    rebind_engine(sentinel)
    try:
        results = run_benchmarks(
            presets=["postseason", "offseason_to_new_year"],
            quick=True,
        )
        assert results.get("postseason_ms", 0) > 0
        assert results.get("postseason_statements", 0) > 0
        assert results.get("offseason_to_new_year_ms", 0) > 0
        assert results.get("offseason_to_new_year_statements", 0) > 0
        assert fingerprint_save(sentinel)["sha256_16"] == before["sha256_16"]
        active = get_active_db_path()
        assert active is not None
        assert active.resolve() == sentinel.resolve()
        live = live_save_path()
        if live.is_file():
            assert active.resolve() != live
    finally:
        if previous is not None:
            rebind_engine(previous)
        else:
            rebind_engine(memory=True)
