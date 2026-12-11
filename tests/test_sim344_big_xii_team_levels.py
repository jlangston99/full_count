"""SIM-344: Team page shows current and max Big XII table levels."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.main import app
from backend.models import (
    Base,
    CurrentSeasonState,
    Team,
    Tournament,
    TournamentEntry,
    TournamentStage,
    WorldMeta,
)
from backend.wbl import FAMILY_KEY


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


def _seed_team_with_wbl(*, current_season: int = 2009) -> int:
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "XII League",
                "abbreviation": "XII",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 4},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {
                        "name": "Alpha",
                        "nick_name": "Aces",
                        "abbreviation": "ALA",
                        "country": "Germany",
                        "city": "Berlin",
                    },
                    {
                        "name": "Beta",
                        "nick_name": "Bats",
                        "abbreviation": "BET",
                        "country": "Germany",
                        "city": "Munich",
                    },
                ],
            },
        )
        teams = db.scalars(select(Team).where(Team.league_id == league.id).order_by(Team.id)).all()
        club = teams[0]

        state = db.get(CurrentSeasonState, 1)
        if state is None:
            db.add(
                CurrentSeasonState(
                    id=1,
                    season=current_season,
                    current_phase="intl_phase_i",
                    phase_day=1,
                )
            )
        else:
            state.season = current_season
            state.current_phase = "intl_phase_i"

        meta = db.get(WorldMeta, 1)
        if meta is None:
            db.add(WorldMeta(id=1, name="Test World", kind="save", wbl_enabled=True))
        else:
            meta.wbl_enabled = True

        for season, tier in ((2008, 3), (2009, 7)):
            event = Tournament(
                name=f"Big XII Tables {tier}",
                season=season,
                type="wbl",
                phase="intl_phase_i",
                status="in_progress" if season == current_season else "complete",
                family_key=FAMILY_KEY,
                family_tier=tier,
            )
            db.add(event)
            db.flush()
            stage = TournamentStage(
                tournament_id=event.id,
                stage_number=1,
                name="Table",
                format="round_robin",
                status=event.status,
            )
            db.add(stage)
            db.flush()
            db.add(
                TournamentEntry(
                    tournament_id=event.id,
                    stage_id=stage.id,
                    team_id=club.id,
                    status="active",
                    seed=1,
                )
            )

        db.commit()
        return club.id
    finally:
        db.close()


def test_profile_shows_current_and_max_big_xii_levels() -> None:
    _wipe()
    team_id = _seed_team_with_wbl()

    response = client.get(f"/api/teams/{team_id}/profile")
    assert response.status_code == 200, response.text
    body = response.json()
    big_xii = body["big_xii"]
    assert big_xii is not None
    assert big_xii["current"]["tier"] == 7
    assert big_xii["current"]["roman"] == "VII"
    assert big_xii["current"]["short_label"] == "Tables VII"
    assert big_xii["current"]["label"] == "Big XII Tables VII"
    assert big_xii["max"]["tier"] == 3
    assert big_xii["max"]["roman"] == "III"
    assert big_xii["max"]["short_label"] == "Tables III"
    assert big_xii["display"] == "Tables VII (max Tables III)"
    assert big_xii["family_path_key"] == "bigxii"
    assert big_xii["family_href"] == "/tournaments/family/bigxii"


def test_profile_hides_big_xii_when_never_entered() -> None:
    _wipe()
    team_id = _seed_team_with_wbl()
    db = SessionLocal()
    try:
        other = db.scalars(select(Team).where(Team.id != team_id).order_by(Team.id)).first()
        assert other is not None
        other_id = other.id
        meta = db.get(WorldMeta, 1)
        meta.wbl_enabled = True
        db.commit()
    finally:
        db.close()

    response = client.get(f"/api/teams/{other_id}/profile")
    assert response.status_code == 200, response.text
    assert response.json()["big_xii"] is None


def test_profile_hides_big_xii_when_world_flag_off() -> None:
    _wipe()
    team_id = _seed_team_with_wbl()
    db = SessionLocal()
    try:
        meta = db.get(WorldMeta, 1)
        meta.wbl_enabled = False
        db.commit()
    finally:
        db.close()

    response = client.get(f"/api/teams/{team_id}/profile")
    assert response.status_code == 200, response.text
    assert response.json()["big_xii"] is None
