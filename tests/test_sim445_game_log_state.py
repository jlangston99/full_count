"""SIM-445: pre-PA scorebug state on compact archives and GameLog rows."""

from __future__ import annotations

from backend.database import SessionLocal
from backend.models import Game, GameLog, GamePlayArchive
from backend.seed import reset_database, seed_database
from backend.serializers import game_log_payload
from backend.sim.engine import simulate_game
from backend.sim.log_writer import ending_count_for_result
from backend.sim.play_archive import decode_payload, encode_events, expand_log_state, expand_play_archive


def test_ending_count_is_deterministic() -> None:
    assert ending_count_for_result("walk", salt=0) == (3, 0)
    assert ending_count_for_result("walk", salt=0) == (3, 0)
    assert ending_count_for_result("strikeout", salt=1) == (1, 2)


def test_expand_log_state_flattens_compact_keys() -> None:
    row = expand_log_state({"o": 2, "b": 5, "as": 1, "hs": 3, "bb": 2, "k": 1})
    assert row["outs"] == 2
    assert row["bases"] == {"first": True, "second": False, "third": True}
    assert row["away_score"] == 1
    assert row["home_score"] == 3
    assert row["balls"] == 2
    assert row["strikes"] == 1


def test_encode_events_bumps_to_v3_when_state_present() -> None:
    bare = [("pa", 1, "top", 5, 9, "strikeout", 0, 1)]
    rich = [("pa", 1, "top", 5, 9, "strikeout", 0, 1, {"o": 1, "b": 2, "as": 0, "hs": 0, "bb": 1, "k": 2})]
    assert decode_payload("json", encode_events(bare, "json"))["v"] == 1
    decoded = decode_payload("json", encode_events(rich, "json"))
    assert decoded["v"] == 3
    assert decoded["e"][0][-1]["o"] == 1


def test_expand_v1_without_state_still_works() -> None:
    """Historic thin archives must not crash."""
    blob = encode_events([("pa", 1, "top", 5, 9, "single", 0, 0)], "json")
    # Force-decode as if stored on a fake archive shape via expand helpers.
    data = decode_payload("json", blob)
    assert data["v"] == 1
    from backend.sim.play_archive import _expand_event

    row = _expand_event(1, data["e"][0], {5: "Batter", 9: "Pitcher"})
    assert "outs" not in row
    assert "single" in row["event_text"].lower() or "singles" in row["event_text"].lower()


def test_bulk_archive_includes_pre_pa_state() -> None:
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.status == "scheduled").first()
        assert game is not None
        simulate_game(db, game.id, write_logs=False, flush=True)
        archive = db.get(GamePlayArchive, game.id)
        assert archive is not None
        payload = expand_play_archive(db, archive)
        plated = [row for row in payload if row.get("outs") is not None]
        assert plated, "expected at least one PA with outs/bases/score"
        sample = plated[0]
        assert sample["bases"] is not None
        assert sample["away_score"] is not None
        assert sample["home_score"] is not None
        assert sample.get("balls") is not None
        assert sample.get("strikes") is not None
    finally:
        db.close()


def test_verbose_gamelog_rows_carry_state() -> None:
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.status == "scheduled").first()
        assert game is not None
        simulate_game(db, game.id, write_logs=True, flush=True)
        logs = db.query(GameLog).filter(GameLog.game_id == game.id).order_by(GameLog.id).all()
        assert logs
        with_state = [row for row in logs if row.state]
        assert with_state
        api = game_log_payload(logs, db)
        assert any(row.get("outs") is not None for row in api)
    finally:
        db.close()
