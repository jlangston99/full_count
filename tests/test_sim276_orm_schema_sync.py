"""SIM-276: generic ORM→SQLite schema sync adds any missing mapped columns."""

from __future__ import annotations

import sqlite3

from sqlalchemy import text as sql_text


def _legacy_partial_players_sql() -> str:
    """Older players table missing several mapped columns (no dedicated migrator needed)."""
    return """
    CREATE TABLE nations (
        id INTEGER PRIMARY KEY,
        name VARCHAR(120) NOT NULL
    );
    CREATE TABLE teams (
        id INTEGER PRIMARY KEY,
        name VARCHAR(120) NOT NULL
    );
    CREATE TABLE players (
        id INTEGER PRIMARY KEY,
        name VARCHAR(120) NOT NULL,
        age INTEGER NOT NULL DEFAULT 25,
        position VARCHAR(8) NOT NULL DEFAULT 'SP',
        team_id INTEGER,
        nation_id INTEGER
    );
    CREATE TABLE player_milestones (
        id INTEGER PRIMARY KEY,
        player_id INTEGER NOT NULL,
        milestone_type VARCHAR(40) NOT NULL,
        season INTEGER NOT NULL
    );
    CREATE TABLE season_awards (
        id INTEGER PRIMARY KEY,
        league_id INTEGER,
        season INTEGER NOT NULL,
        award_type VARCHAR(32) NOT NULL,
        player_id INTEGER NOT NULL
    );
    INSERT INTO nations (id, name) VALUES (1, 'Legacyland');
    INSERT INTO teams (id, name) VALUES (1, 'Legacy Club');
    INSERT INTO players (id, name, age, position, team_id, nation_id)
        VALUES (1, 'Legacy Ace', 28, 'SP', 1, 1);
    INSERT INTO player_milestones (id, player_id, milestone_type, season)
        VALUES (1, 1, 'no_hitter', 2004);
    INSERT INTO season_awards (id, league_id, season, award_type, player_id)
        VALUES (1, NULL, 2004, 'mvp', 1);
    """


def test_sync_adds_missing_orm_columns_without_dedicated_migrator(tmp_path) -> None:
    """Stripped mapped columns return after generic sync; ORM SELECT/INSERT works."""
    import backend.database as database
    from backend.models import Player, PlayerMilestone, SeasonAward

    legacy = tmp_path / "legacy_partial.sim"
    with sqlite3.connect(legacy) as conn:
        conn.executescript(_legacy_partial_players_sql())
        player_before = {row[1] for row in conn.execute("PRAGMA table_info(players)")}
        milestone_before = {
            row[1] for row in conn.execute("PRAGMA table_info(player_milestones)")
        }
        award_before = {row[1] for row in conn.execute("PRAGMA table_info(season_awards)")}
    assert "is_two_way" not in player_before
    assert "nt_locked_nation_id" not in player_before
    assert "injury_days_remaining" not in player_before
    assert "dedupe_key" not in milestone_before
    assert "payload" not in milestone_before
    assert "slot_key" not in award_before

    previous = database.get_active_db_path()
    database.rebind_engine(legacy)
    try:
        database._migrate_orm_schema_from_metadata()
        # Explicit awards backfill still required for unique slot_key semantics.
        database._migrate_season_awards_columns({"season_awards"})

        with database.engine.connect() as db_conn:
            player_cols = {
                row[1] for row in db_conn.execute(sql_text("PRAGMA table_info(players)"))
            }
            milestone_cols = {
                row[1]
                for row in db_conn.execute(sql_text("PRAGMA table_info(player_milestones)"))
            }
            award_cols = {
                row[1]
                for row in db_conn.execute(sql_text("PRAGMA table_info(season_awards)"))
            }

        assert "is_two_way" in player_cols
        assert "nt_locked_nation_id" in player_cols
        assert "injury_days_remaining" in player_cols
        assert "dedupe_key" in milestone_cols
        assert "payload" in milestone_cols
        assert "slot_key" in award_cols

        with database.SessionLocal() as db:
            player = db.get(Player, 1)
            assert player is not None
            assert player.is_two_way is False
            assert player.injury_days_remaining == 0

            milestone = db.get(PlayerMilestone, 1)
            assert milestone is not None
            assert milestone.dedupe_key == ""

            # INSERT through ORM after repair must succeed.
            db.add(
                PlayerMilestone(
                    dedupe_key="game:9:cycle:1",
                    player_id=1,
                    milestone_type="cycle",
                    season=2005,
                    payload={"note": "sim276"},
                )
            )
            db.commit()
            inserted = (
                db.query(PlayerMilestone)
                .filter(PlayerMilestone.dedupe_key == "game:9:cycle:1")
                .one()
            )
            assert inserted.milestone_type == "cycle"
            assert inserted.payload.get("note") == "sim276"

            award = db.get(SeasonAward, 1)
            assert award is not None
            assert award.slot_key  # backfilled non-empty
    finally:
        if previous is not None:
            database.rebind_engine(previous)
        else:
            database.rebind_engine(memory=True)


def test_init_db_runs_generic_orm_sync(tmp_path) -> None:
    """init_db path must bring a legacy .sim up to the ORM column set."""
    import backend.database as database

    legacy = tmp_path / "legacy_init.sim"
    with sqlite3.connect(legacy) as conn:
        conn.executescript(_legacy_partial_players_sql())

    previous = database.get_active_db_path()
    database.rebind_engine(legacy)
    try:
        database.init_db()
        with database.engine.connect() as db_conn:
            player_cols = {
                row[1] for row in db_conn.execute(sql_text("PRAGMA table_info(players)"))
            }
            milestone_cols = {
                row[1]
                for row in db_conn.execute(sql_text("PRAGMA table_info(player_milestones)"))
            }
        assert "is_two_way" in player_cols
        assert "dedupe_key" in milestone_cols
    finally:
        if previous is not None:
            database.rebind_engine(previous)
        else:
            database.rebind_engine(memory=True)


def test_repair_snapshot_uses_generic_orm_sync(tmp_path) -> None:
    """Parallel VACUUM repair must add arbitrary missing ORM columns, not just stats."""
    from backend.sim.parallel_day import _repair_snapshot_schema

    snap = tmp_path / "snap.sqlite3"
    with sqlite3.connect(snap) as conn:
        conn.executescript(_legacy_partial_players_sql())
        before = {row[1] for row in conn.execute("PRAGMA table_info(players)")}
    assert "ballpark_id" not in {
        row[1]
        for row in sqlite3.connect(snap).execute("PRAGMA table_info(teams)")
    }
    assert "is_two_way" not in before

    _repair_snapshot_schema(snap)

    with sqlite3.connect(snap) as conn:
        player_cols = {row[1] for row in conn.execute("PRAGMA table_info(players)")}
        team_cols = {row[1] for row in conn.execute("PRAGMA table_info(teams)")}
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        slot = conn.execute("SELECT slot_key FROM season_awards WHERE id = 1").fetchone()[0]
    assert "is_two_way" in player_cols
    assert "ballpark_id" in team_cols
    assert "team_ballpark_history" in tables
    assert slot  # backfilled by awards repair after generic sync
