"""SIM-547: HTTP cache headers only on proven archived almanac GETs."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.main import app
from backend.models import Base, Team
from backend.sim.relegation import process_season_end
from backend.yearbook import write_yearbook_snapshot

pytestmark = pytest.mark.serial

client = TestClient(app)


def _wipe() -> None:
    init_db()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        Base.metadata.drop_all(bind=conn)
        conn.execute(text("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(bind=engine)
    from backend.database import _ensure_schema_upgrades

    _ensure_schema_upgrades()


def _seed_completed_season(db) -> int:
    league = create_league_from_payload(
        db,
        {
            "name": "Cache League",
            "abbreviation": "CSH",
            "region": "Europe",
            "type": "Club",
            "level": "1",
            "schedule": {"config_type": "total_games", "total_games": 4},
            "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
            "teams": [
                {"name": "Alpha", "nick_name": "A", "abbreviation": "ALA", "country": "Germany", "city": "Berlin"},
                {"name": "Beta", "nick_name": "B", "abbreviation": "BET", "country": "Germany", "city": "Munich"},
            ],
        },
    )
    teams = list(db.scalars(select(Team).where(Team.league_id == league.id).order_by(Team.id)).all())
    teams[0].wins, teams[0].losses = 3, 1
    teams[1].wins, teams[1].losses = 1, 3
    db.commit()
    process_season_end(2000, db)
    write_yearbook_snapshot(db, 2000)
    db.commit()
    return int(league.id)


def test_archived_almanac_gets_use_private_cache_control() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league_id = _seed_completed_season(db)
    finally:
        db.close()

    yearbook = client.get("/api/almanac/year/2000")
    assert yearbook.status_code == 200
    assert yearbook.headers.get("cache-control") == "private, max-age=86400"
    assert "X-Full-Count-Save" in (yearbook.headers.get("vary") or "")
    assert "immutable" not in (yearbook.headers.get("cache-control") or "")
    assert yearbook.headers.get("etag")

    league_almanac = client.get(f"/api/almanac/league/{league_id}/season/2000")
    assert league_almanac.status_code == 200
    assert league_almanac.headers.get("cache-control") == "private, max-age=86400"
    assert "X-Full-Count-Save" in (league_almanac.headers.get("vary") or "")

    years = client.get("/api/almanac/years")
    assert years.status_code == 200
    assert years.headers.get("cache-control") == "no-store"
    assert "immutable" not in (years.headers.get("cache-control") or "")


def test_live_standings_are_not_http_immutable() -> None:
    _wipe()
    db = SessionLocal()
    try:
        _seed_completed_season(db)
    finally:
        db.close()

    standings = client.get("/api/standings")
    assert standings.status_code == 200
    cache_control = standings.headers.get("cache-control") or ""
    assert "immutable" not in cache_control
    assert "max-age=86400" not in cache_control
