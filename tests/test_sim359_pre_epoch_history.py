"""SIM-359: baseball starts at epoch 2000 — no fictional 1999 history surfaces."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import Team, TeamSeasonHistory, YearbookSnapshot
from backend.seed import reset_database, seed_database
from backend.sim.calendar import confirm_offseason
from backend.sim_clock import EPOCH_YEAR
from backend.team_records import cleanup_pre_epoch_history


client = TestClient(app)


def test_fresh_seed_year_lists_exclude_pre_epoch() -> None:
    """Fresh seed history / almanac / season year pickers never offer 1999."""
    seed_database()

    history_years = client.get("/api/history/seasons")
    assert history_years.status_code == 200
    assert all(int(year) >= EPOCH_YEAR for year in history_years.json())
    assert 1999 not in history_years.json()

    season_years = client.get("/api/season/years")
    assert season_years.status_code == 200
    assert all(int(year) >= EPOCH_YEAR for year in season_years.json())
    assert 1999 not in season_years.json()

    almanac_years = client.get("/api/almanac/years")
    assert almanac_years.status_code == 200
    assert all(int(year) >= EPOCH_YEAR for year in (almanac_years.json().get("seasons") or []))
    assert 1999 not in (almanac_years.json().get("seasons") or [])


def test_opening_offseason_does_not_archive_1999() -> None:
    """Confirming the epoch-year opening offseason must not invent prior-year archives."""
    reset_database()
    db = SessionLocal()
    try:
        confirm_offseason(db)
        db.commit()

        pre_epoch_history = db.scalars(
            select(TeamSeasonHistory).where(TeamSeasonHistory.season < EPOCH_YEAR)
        ).all()
        assert pre_epoch_history == []

        pre_epoch_yearbooks = db.scalars(
            select(YearbookSnapshot).where(YearbookSnapshot.season < EPOCH_YEAR)
        ).all()
        assert pre_epoch_yearbooks == []
    finally:
        db.close()

    history_years = client.get("/api/history/seasons")
    assert history_years.status_code == 200
    assert 1999 not in history_years.json()


def test_cleanup_removes_pre_epoch_team_history_and_hides_from_profile() -> None:
    """Existing DBs: purge deletes pre-epoch rows; profile never lists them."""
    seed_database()
    db = SessionLocal()
    try:
        team = db.scalar(select(Team).where(Team.league_id.is_not(None)))
        assert team is not None
        team_id = team.id
        db.add(
            TeamSeasonHistory(
                team_id=team_id,
                season=1999,
                league_id=team.league_id,
                division_id=team.division_id,
                wins=90,
                losses=72,
                final_standing=1,
                movement="stayed",
            )
        )
        db.add(YearbookSnapshot(season=1999, payload={"kind": "yearbook", "season": 1999}))
        db.commit()

        assert cleanup_pre_epoch_history(db) is True
        db.commit()

        assert (
            db.scalars(select(TeamSeasonHistory).where(TeamSeasonHistory.season < EPOCH_YEAR)).all()
            == []
        )
        assert (
            db.scalars(select(YearbookSnapshot).where(YearbookSnapshot.season < EPOCH_YEAR)).all()
            == []
        )
    finally:
        db.close()

    profile = client.get(f"/api/teams/{team_id}/profile")
    assert profile.status_code == 200
    assert not any(row.get("season") == 1999 for row in profile.json().get("league_history") or [])

    history_years = client.get("/api/history/seasons")
    assert 1999 not in history_years.json()
