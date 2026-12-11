"""SIM-270: older saves missing SIM-245 stats columns must repair on init_db / bulk sim."""

from __future__ import annotations

import sqlite3

from sqlalchemy import text as sql_text


REQUIRED_STATS_FLAGS = {"cg", "sho", "qs", "gf", "irs", "ph", "pr"}


def _legacy_stats_schema_sql() -> str:
    """Minimal pre-SIM-245 tables (no cg/sho/qs/…)."""
    return """
    CREATE TABLE players (
        id INTEGER PRIMARY KEY,
        name VARCHAR(120) NOT NULL,
        position VARCHAR(8) NOT NULL DEFAULT 'SP'
    );
    CREATE TABLE teams (
        id INTEGER PRIMARY KEY,
        name VARCHAR(120) NOT NULL,
        nick_name VARCHAR(120) NOT NULL DEFAULT 'T',
        abbreviation VARCHAR(12) NOT NULL DEFAULT 'TST',
        country VARCHAR(80) NOT NULL DEFAULT 'USA',
        wins INTEGER NOT NULL DEFAULT 0,
        losses INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE player_season_stats (
        id INTEGER PRIMARY KEY,
        player_id INTEGER NOT NULL,
        season INTEGER NOT NULL,
        team_id INTEGER,
        games INTEGER DEFAULT 0,
        pa INTEGER DEFAULT 0,
        ab INTEGER DEFAULT 0,
        hits INTEGER DEFAULT 0,
        doubles INTEGER DEFAULT 0,
        triples INTEGER DEFAULT 0,
        hr INTEGER DEFAULT 0,
        rbi INTEGER DEFAULT 0,
        bb INTEGER DEFAULT 0,
        so INTEGER DEFAULT 0,
        sb INTEGER DEFAULT 0,
        cs INTEGER DEFAULT 0,
        avg REAL DEFAULT 0.0,
        obp REAL DEFAULT 0.0,
        slg REAL DEFAULT 0.0,
        ops REAL DEFAULT 0.0,
        ops_plus INTEGER DEFAULT 100,
        gs INTEGER DEFAULT 0,
        ip REAL DEFAULT 0.0,
        w INTEGER DEFAULT 0,
        l INTEGER DEFAULT 0,
        sv INTEGER DEFAULT 0,
        era REAL DEFAULT 0.0,
        whip REAL DEFAULT 0.0,
        h INTEGER DEFAULT 0,
        er INTEGER DEFAULT 0,
        era_plus INTEGER DEFAULT 100
    );
    CREATE TABLE box_score_line_players (
        id INTEGER PRIMARY KEY,
        game_id INTEGER NOT NULL,
        player_id INTEGER NOT NULL,
        team_id INTEGER,
        is_pitcher INTEGER DEFAULT 0
    );
    CREATE TABLE player_tournament_stats (
        id INTEGER PRIMARY KEY,
        player_id INTEGER NOT NULL,
        tournament_id INTEGER NOT NULL,
        season INTEGER DEFAULT 0,
        team_id INTEGER,
        games INTEGER DEFAULT 0
    );
    CREATE TABLE player_skills (
        id INTEGER PRIMARY KEY,
        player_id INTEGER NOT NULL,
        season INTEGER NOT NULL,
        contact INTEGER,
        power INTEGER,
        eye INTEGER,
        speed INTEGER,
        velocity INTEGER,
        control INTEGER,
        stuff INTEGER,
        stamina INTEGER,
        defense INTEGER DEFAULT 40,
        overall INTEGER DEFAULT 40
    );
    INSERT INTO players (id, name, position) VALUES (1, 'Legacy Ace', 'SP');
    INSERT INTO teams (id, name) VALUES (1, 'Legacy Club');
    INSERT INTO player_skills (id, player_id, season) VALUES (1, 1, 2004);
    """


def test_legacy_save_gains_sim245_stats_columns(tmp_path) -> None:
    """Older .sim missing cg must gain all SIM-245 flags after stats migration."""
    import backend.database as database

    legacy = tmp_path / "legacy_pre245.sim"
    with sqlite3.connect(legacy) as conn:
        conn.executescript(_legacy_stats_schema_sql())
        season_before = {row[1] for row in conn.execute("PRAGMA table_info(player_season_stats)")}
    assert "cg" not in season_before

    previous = database.get_active_db_path()
    database.rebind_engine(legacy)
    try:
        database._migrate_player_stats_columns(
            {"player_season_stats", "box_score_line_players", "player_tournament_stats"}
        )
        with database.engine.connect() as db_conn:
            season_cols = {
                row[1]
                for row in db_conn.execute(sql_text("PRAGMA table_info(player_season_stats)"))
            }
            box_cols = {
                row[1]
                for row in db_conn.execute(sql_text("PRAGMA table_info(box_score_line_players)"))
            }
            tourney_cols = {
                row[1]
                for row in db_conn.execute(sql_text("PRAGMA table_info(player_tournament_stats)"))
            }
        assert REQUIRED_STATS_FLAGS <= season_cols
        assert REQUIRED_STATS_FLAGS <= box_cols
        assert REQUIRED_STATS_FLAGS <= tourney_cols
    finally:
        if previous is not None:
            database.rebind_engine(previous)
        else:
            database.rebind_engine(memory=True)


def test_ensure_season_stats_selects_after_repair(tmp_path) -> None:
    """Bulk-sim warm path must SELECT player_season_stats.cg after schema repair."""
    import backend.database as database
    from backend.sim.engine import ensure_season_skills_and_stats

    legacy = tmp_path / "legacy_bulk.sim"
    with sqlite3.connect(legacy) as conn:
        conn.executescript(_legacy_stats_schema_sql())

    previous = database.get_active_db_path()
    database.rebind_engine(legacy)
    try:
        database._migrate_player_stats_columns(
            {"player_season_stats", "box_score_line_players", "player_tournament_stats"}
        )
        with database.SessionLocal() as db:
            skills, stats = ensure_season_skills_and_stats(db, [1], 2004, team_id=1)
            db.commit()
        assert 1 in skills
        assert 1 in stats
        assert hasattr(stats[1], "cg")
        assert int(stats[1].cg or 0) == 0
    finally:
        if previous is not None:
            database.rebind_engine(previous)
        else:
            database.rebind_engine(memory=True)


def test_run_simulation_job_calls_init_db_after_rebind(monkeypatch, tmp_path) -> None:
    """Spawn worker must migrate schema before opening a session on the save."""
    from backend.sim import jobs

    save = tmp_path / "worker.sim"
    save.write_text("placeholder", encoding="utf-8")
    calls: list[str] = []

    monkeypatch.setattr(jobs, "_resolve_worker_db_path", lambda _p: str(save))

    def fake_rebind(path=None, **_kwargs):  # noqa: ANN001
        calls.append(f"rebind:{path}")

    def fake_init():
        calls.append("init_db")

    class BoomSession:
        def __init__(self, *args, **kwargs):  # noqa: ANN002, ANN003
            raise RuntimeError("stop after schema repair")

    monkeypatch.setattr(jobs, "rebind_engine", fake_rebind)
    monkeypatch.setattr(jobs, "init_db", fake_init)
    monkeypatch.setattr(jobs, "SessionLocal", BoomSession)

    try:
        jobs.run_simulation_job(1, db_path=str(save))
    except RuntimeError as exc:
        assert "stop after schema repair" in str(exc)

    assert calls == [f"rebind:{save}", "init_db"]
