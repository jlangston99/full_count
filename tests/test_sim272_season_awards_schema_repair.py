"""SIM-272: older saves missing season_awards.slot_key must repair on init_db."""

from __future__ import annotations

import sqlite3

from sqlalchemy import text as sql_text


REQUIRED_AWARD_COLUMNS = {
    "slot_key",
    "tournament_id",
    "position",
    "formula_snapshot",
}


def _legacy_season_awards_schema_sql() -> str:
    """Pre-slot_key season_awards (and stubs needed for FK-less INSERT)."""
    return """
    CREATE TABLE leagues (
        id INTEGER PRIMARY KEY,
        name VARCHAR(120) NOT NULL
    );
    CREATE TABLE tournaments (
        id INTEGER PRIMARY KEY,
        name VARCHAR(120) NOT NULL,
        season INTEGER NOT NULL DEFAULT 2005,
        status VARCHAR(32) NOT NULL DEFAULT 'complete',
        league_id INTEGER
    );
    CREATE TABLE teams (
        id INTEGER PRIMARY KEY,
        name VARCHAR(120) NOT NULL
    );
    CREATE TABLE players (
        id INTEGER PRIMARY KEY,
        name VARCHAR(120) NOT NULL,
        position VARCHAR(8) NOT NULL DEFAULT '1B'
    );
    CREATE TABLE season_awards (
        id INTEGER PRIMARY KEY,
        league_id INTEGER,
        season INTEGER NOT NULL,
        award_type VARCHAR(32) NOT NULL,
        player_id INTEGER NOT NULL,
        team_id INTEGER,
        created_at DATETIME
    );
    INSERT INTO leagues (id, name) VALUES (1, 'Legacy League');
    INSERT INTO tournaments (id, name, season, status, league_id)
        VALUES (7, 'Legacy Cup', 2005, 'complete', 1);
    INSERT INTO teams (id, name) VALUES (259, 'Legacy Club');
    INSERT INTO players (id, name, position) VALUES (5021, 'Legacy Star', '1B');
    INSERT INTO season_awards (id, league_id, season, award_type, player_id, team_id)
        VALUES (1, 1, 2004, 'mvp', 5021, 259);
    """


def test_legacy_save_gains_season_awards_columns(tmp_path) -> None:
    """Older .sim missing slot_key must gain all current award columns after migration."""
    import backend.database as database

    legacy = tmp_path / "legacy_pre_slot.sim"
    with sqlite3.connect(legacy) as conn:
        conn.executescript(_legacy_season_awards_schema_sql())
        before = {row[1] for row in conn.execute("PRAGMA table_info(season_awards)")}
    assert "slot_key" not in before
    assert "tournament_id" not in before

    previous = database.get_active_db_path()
    database.rebind_engine(legacy)
    try:
        database._migrate_season_awards_columns({"season_awards"})
        with database.engine.connect() as db_conn:
            cols = {
                row[1]
                for row in db_conn.execute(sql_text("PRAGMA table_info(season_awards)"))
            }
            indexes = {
                row[1]
                for row in db_conn.execute(sql_text("PRAGMA index_list(season_awards)"))
            }
            row = db_conn.execute(
                sql_text("SELECT slot_key FROM season_awards WHERE id = 1")
            ).one()
        assert REQUIRED_AWARD_COLUMNS <= cols
        assert "uq_season_award_slot_key" in indexes
        assert row[0] == "league:1:2004:mvp:"
    finally:
        if previous is not None:
            database.rebind_engine(previous)
        else:
            database.rebind_engine(memory=True)


def test_persist_winners_after_schema_repair(tmp_path) -> None:
    """Awards publish INSERT must succeed after repairing a pre-slot_key table."""
    import backend.database as database
    from backend.awards import _persist_winners
    from backend.enums import SeasonAwardType

    legacy = tmp_path / "legacy_awards_publish.sim"
    with sqlite3.connect(legacy) as conn:
        conn.executescript(_legacy_season_awards_schema_sql())

    previous = database.get_active_db_path()
    database.rebind_engine(legacy)
    try:
        database._migrate_season_awards_columns({"season_awards"})
        with database.SessionLocal() as db:
            rows = _persist_winners(
                db,
                season=2005,
                league_id=1,
                tournament_id=7,
                winners=[
                    {
                        "award_type": SeasonAwardType.MVP,
                        "position": "",
                        "player_id": 5021,
                        "team_id": 259,
                        "formula_snapshot": {"score": 1.0},
                    }
                ],
            )
            db.commit()
            assert len(rows) == 1
            assert rows[0].slot_key == "tournament:7:2005:mvp:"
            assert rows[0].tournament_id == 7
            assert rows[0].formula_snapshot.get("score") == 1.0
    finally:
        if previous is not None:
            database.rebind_engine(previous)
        else:
            database.rebind_engine(memory=True)


def test_repair_snapshot_adds_season_awards_slot_key(tmp_path) -> None:
    """VACUUM snapshot repair must add season_awards.slot_key for workers."""
    from backend.sim.parallel_day import _repair_snapshot_schema

    snap = tmp_path / "snap.sqlite3"
    with sqlite3.connect(snap) as conn:
        conn.executescript(_legacy_season_awards_schema_sql())
        before = {row[1] for row in conn.execute("PRAGMA table_info(season_awards)")}
    assert "slot_key" not in before

    _repair_snapshot_schema(snap)

    with sqlite3.connect(snap) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(season_awards)")}
        key = conn.execute("SELECT slot_key FROM season_awards WHERE id = 1").fetchone()[0]
    assert "slot_key" in cols
    assert "tournament_id" in cols
    assert key == "league:1:2004:mvp:"
