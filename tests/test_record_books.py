"""SIM-236: record books — holders, HR break detection, news wire, API."""

from __future__ import annotations

from sqlalchemy import select, text

from backend.database import SessionLocal, engine, init_db
from backend.models import (
    Base,
    League,
    Player,
    PlayerSeasonStats,
    RecordBookEntry,
    RecordBreakEvent,
    SimulationResult,
    Team,
)
from backend.record_books import (
    SCOPE_SEASON,
    get_league_record_book,
    update_league_record_book,
)
from fastapi.testclient import TestClient

from backend.main import app


def _wipe() -> None:
    init_db()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        Base.metadata.drop_all(bind=conn)
        conn.execute(text("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(bind=engine)
    from backend.database import _ensure_schema_upgrades

    _ensure_schema_upgrades()


def _seed_league(db):
    league = League(
        name="Record League",
        abbreviation="RCL",
        region="Europe",
        type="Club",
        level="1",
    )
    db.add(league)
    db.flush()
    team = Team(
        name="Gamma",
        nick_name="Giants",
        abbreviation="GAM",
        country="Germany",
        city="Hamburg",
        league_id=league.id,
    )
    db.add(team)
    db.flush()
    old_holder = Player(
        name="Old Holder",
        team_id=team.id,
        position="1B",
        age=32,
        debut_age=22,
        peak_age=28,
        bats="R",
        throws="R",
    )
    new_holder = Player(
        name="New Slugger",
        team_id=team.id,
        position="OF",
        age=26,
        debut_age=21,
        peak_age=28,
        bats="L",
        throws="L",
    )
    db.add_all([old_holder, new_holder])
    db.flush()
    return league, team, old_holder, new_holder


def _batting_line(player_id: int, team_id: int, season: int, *, hr: int, pa: int = 400) -> PlayerSeasonStats:
    ab = max(pa - 40, 1)
    hits = min(ab, 100 + hr)
    return PlayerSeasonStats(
        player_id=player_id,
        season=season,
        team_id=team_id,
        games=140,
        pa=pa,
        ab=ab,
        hits=hits,
        doubles=20,
        triples=2,
        hr=hr,
        runs=80,
        rbi=90,
        bb=40,
        so=100,
        sb=5,
        avg=round(hits / ab, 3),
        obp=0.350,
        slg=0.500,
        ops=0.850,
        ops_plus=120,
    )


def test_hr_record_break_sets_holder_and_news():
    _wipe()
    with SessionLocal() as db:
        league, team, old_holder, new_holder = _seed_league(db)
        db.add(_batting_line(old_holder.id, team.id, 1999, hr=40))
        db.commit()

        first = update_league_record_book(db, league_id=league.id, season=1999)
        db.commit()
        assert first["breaks"] >= 1

        hr_entry = db.scalar(
            select(RecordBookEntry).where(
                RecordBookEntry.league_id == league.id,
                RecordBookEntry.record_key == "hr",
                RecordBookEntry.scope == SCOPE_SEASON,
            )
        )
        assert hr_entry is not None
        assert hr_entry.holder_player_id == old_holder.id
        assert float(hr_entry.value) == 40.0

        db.add(_batting_line(new_holder.id, team.id, 2000, hr=52))
        db.commit()

        second = update_league_record_book(db, league_id=league.id, season=2000)
        db.commit()
        assert second["breaks"] >= 1
        assert any(
            detail["record_key"] == "hr" and detail["scope"] == SCOPE_SEASON
            for detail in second["break_details"]
        )

        db.refresh(hr_entry)
        assert hr_entry.holder_player_id == new_holder.id
        assert float(hr_entry.value) == 52.0
        assert hr_entry.previous_holder.get("player_id") == old_holder.id
        assert float(hr_entry.previous_holder.get("value")) == 40.0

        break_event = db.scalar(
            select(RecordBreakEvent)
            .where(
                RecordBreakEvent.league_id == league.id,
                RecordBreakEvent.record_key == "hr",
                RecordBreakEvent.scope == SCOPE_SEASON,
                RecordBreakEvent.season == 2000,
            )
            .order_by(RecordBreakEvent.id.desc())
        )
        assert break_event is not None
        assert break_event.player_id == new_holder.id
        assert "home run" in break_event.headline.lower() or "Home runs" in break_event.headline

        news = db.scalars(
            select(SimulationResult).where(SimulationResult.result_type == "record_break")
        ).all()
        assert any(row.season == 2000 and "New Slugger" in row.headline for row in news)

        book = get_league_record_book(db, league_id=league.id, scope=SCOPE_SEASON)
        hr_rows = [row for row in book["records"] if row["record_key"] == "hr"]
        assert len(hr_rows) == 1
        assert hr_rows[0]["holder_player_name"] == "New Slugger"
        assert hr_rows[0]["previous_holder"]["player_name"] == "Old Holder"
        assert book["recent_breaks"]


def test_career_and_season_scopes_present():
    _wipe()
    with SessionLocal() as db:
        league, team, old_holder, _new = _seed_league(db)
        db.add(_batting_line(old_holder.id, team.id, 2000, hr=30))
        db.add(_batting_line(old_holder.id, team.id, 2001, hr=28))
        db.commit()
        update_league_record_book(db, league_id=league.id, season=2001)
        db.commit()

        season_hr = db.scalar(
            select(RecordBookEntry).where(
                RecordBookEntry.league_id == league.id,
                RecordBookEntry.record_key == "hr",
                RecordBookEntry.scope == "season",
            )
        )
        career_hr = db.scalar(
            select(RecordBookEntry).where(
                RecordBookEntry.league_id == league.id,
                RecordBookEntry.record_key == "hr",
                RecordBookEntry.scope == "career",
            )
        )
        assert season_hr is not None
        assert float(season_hr.value) == 30.0
        assert career_hr is not None
        assert float(career_hr.value) == 58.0


def test_records_api_endpoint():
    _wipe()
    with SessionLocal() as db:
        league, team, old_holder, _ = _seed_league(db)
        db.add(_batting_line(old_holder.id, team.id, 2000, hr=44))
        db.commit()
        update_league_record_book(db, league_id=league.id, season=2000)
        db.commit()
        league_id = league.id

    client = TestClient(app)
    response = client.get(f"/api/records/league/{league_id}?scope=season")
    assert response.status_code == 200
    payload = response.json()
    assert payload["league_id"] == league_id
    assert payload["competition"] == "league"
    hr = next(row for row in payload["records"] if row["record_key"] == "hr")
    assert hr["holder_player_name"] == "Old Holder"
    assert hr["value"] == 44
