"""SIM-298: compact play logs, historic gzip, and worker-count policy."""

from __future__ import annotations

import os

from backend.database import SessionLocal
from backend.models import BoxScoreLinePlayer, Game, GameLog, GamePlayArchive
from backend.seed import reset_database, seed_database
from backend.sim.engine import simulate_game
from backend.sim.parallel_day import day_worker_count
from backend.sim.play_archive import (
    archive_encoding,
    compact_historic_play_logs,
    decode_payload,
    encode_events,
    expand_play_archive,
    set_verbose_pbp,
    verbose_pbp_enabled,
)


def test_archive_encoding_keeps_current_and_last_year_fast() -> None:
    """Current year and last year stay JSON; older seasons are gzip."""
    assert archive_encoding(game_season=2026, current_season=2026) == "json"
    assert archive_encoding(game_season=2025, current_season=2026) == "json"
    assert archive_encoding(game_season=2024, current_season=2026) == "gzip"
    assert archive_encoding(game_season=2026, current_season=None) == "json"


def test_compact_event_roundtrip_json_and_gzip() -> None:
    """Plate-appearance codes survive JSON and gzip packing."""
    events = [("pa", 1, "top", 5, 9, "strikeout", 0, 1), ("sb", 3, "bottom", 5, 9, 1, 0, 0)]
    for encoding in ("json", "gzip"):
        blob = encode_events(events, encoding)
        decoded = decode_payload(encoding, blob)
        assert decoded["v"] == 1
        assert decoded["e"][0][5] == "strikeout"
        assert decoded["e"][1][0] == "sb"


def test_bulk_game_keeps_box_and_compact_play_log() -> None:
    """write_logs=False still stores a box and a play log blob (never score-only)."""
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.status == "scheduled").first()
        assert game is not None
        result = simulate_game(db, game.id, write_logs=False, flush=True)
        assert result["status"] == "final"
        lines = db.query(BoxScoreLinePlayer).filter(BoxScoreLinePlayer.game_id == game.id).all()
        assert lines
        assert db.query(GameLog).filter(GameLog.game_id == game.id).count() == 0
        archive = db.get(GamePlayArchive, game.id)
        assert archive is not None
        assert archive.encoding == "json"
        payload = expand_play_archive(db, archive)
        assert len(payload) > 10
        assert any(row["event_text"] for row in payload)
        plate = [row for row in payload if "strike" in row["event_text"].lower() or "out" in row["event_text"].lower() or "walk" in row["event_text"].lower() or "single" in row["event_text"].lower() or "home run" in row["event_text"].lower()]
        assert plate
    finally:
        db.close()


def test_historic_gzip_still_expands_to_text() -> None:
    """Seasons older than last year compress, and the log still expands."""
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.status == "scheduled").first()
        assert game is not None
        simulate_game(db, game.id, write_logs=False, flush=True)
        archive = db.get(GamePlayArchive, game.id)
        assert archive is not None
        before = expand_play_archive(db, archive)
        changed = compact_historic_play_logs(db, current_season=int(game.season) + 2)
        db.flush()
        assert changed >= 1
        db.refresh(archive)
        assert archive.encoding == "gzip"
        after = expand_play_archive(db, archive)
        assert [row["event_text"] for row in after] == [row["event_text"] for row in before]
    finally:
        db.close()


def test_verbose_pbp_setting_roundtrip() -> None:
    """World setting defaults off and can be turned on."""
    db = SessionLocal()
    try:
        assert verbose_pbp_enabled(db) is False
        set_verbose_pbp(db, True)
        db.info.pop("sim298_verbose_pbp", None)
        assert verbose_pbp_enabled(db) is True
        set_verbose_pbp(db, False)
    finally:
        db.close()


def test_day_worker_count_uses_more_cores_on_large_slates(monkeypatch) -> None:
    """Auto mode stays sequential for tiny days and scales up on big slates."""
    monkeypatch.delenv("OOTP_SIM_DAY_WORKERS", raising=False)
    assert day_worker_count(3) == 1
    monkeypatch.setenv("OOTP_SIM_DAY_WORKERS", "6")
    cpus = os.cpu_count() or 4
    assert day_worker_count(20) == max(1, min(6, cpus, 20))
