"""SIM-343 / SIM-429: team season timeline — league GB, placements, XII (nationals only)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.main import app
from backend.models import Base, Team, TeamSeasonHistory, Tournament, TournamentEntry, TournamentStage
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


def _seed_league_pair() -> tuple[int, int, int]:
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "Timeline League",
                "abbreviation": "TML",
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
        alpha, beta = teams[0], teams[1]
        # 2000: Alpha leads (0 GB), Beta 5 GB. Gap year 2001. 2002: Alpha 3 GB.
        for team_id, season, wins, losses, standing in (
            (alpha.id, 2000, 100, 62, 1),
            (beta.id, 2000, 95, 67, 2),
            (alpha.id, 2002, 93, 69, 2),
            (beta.id, 2002, 96, 66, 1),
        ):
            db.add(
                TeamSeasonHistory(
                    team_id=team_id,
                    season=season,
                    league_id=league.id,
                    division_id=alpha.division_id,
                    wins=wins,
                    losses=losses,
                    final_standing=standing,
                )
            )
        db.commit()
        return alpha.id, beta.id, league.id
    finally:
        db.close()


def _seed_playoff(team_id: int) -> None:
    db = SessionLocal()
    try:
        playoff = Tournament(
            name="League Playoffs 2000",
            abbreviation="LP",
            type="postseason_i",
            team_source="club",
            season=2000,
            phase="postseason_i",
            status="complete",
        )
        db.add(playoff)
        db.flush()
        stage = TournamentStage(
            tournament_id=playoff.id,
            stage_number=1,
            name="Final",
            format="single_elim",
            status="complete",
            config={"team_count": 2},
        )
        db.add(stage)
        db.flush()
        db.add(
            TournamentEntry(
                tournament_id=playoff.id,
                stage_id=stage.id,
                team_id=team_id,
                seed=1,
                status="champion",
            )
        )
        db.commit()
    finally:
        db.close()


def _seed_national_with_xii() -> int:
    db = SessionLocal()
    try:
        nation = Team(
            name="Japan",
            nick_name="",
            abbreviation="JPN",
            country="Japan",
            city="Tokyo",
            league_id=None,
        )
        db.add(nation)
        db.flush()

        wbl = Tournament(
            name="Big XII Tables III",
            abbreviation="XII-III",
            type="wbl",
            team_source="national",
            season=2000,
            phase="intl_phase_i",
            status="complete",
            family_key=FAMILY_KEY,
            family_tier=3,
        )
        db.add(wbl)
        db.flush()
        wbl_stage = TournamentStage(
            tournament_id=wbl.id,
            stage_number=1,
            name="Table",
            format="round_robin",
            status="complete",
            config={"team_count": 12},
        )
        db.add(wbl_stage)
        db.flush()
        db.add(
            TournamentEntry(
                tournament_id=wbl.id,
                stage_id=wbl_stage.id,
                team_id=nation.id,
                seed=4,
                status="active",
            )
        )
        db.commit()
        return nation.id
    finally:
        db.close()


def test_timeline_league_games_back_and_gaps() -> None:
    _wipe()
    alpha_id, _beta_id, _league_id = _seed_league_pair()

    response = client.get(f"/api/teams/{alpha_id}/timeline")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["team_id"] == alpha_id
    assert body["default_mode"] == "league"

    league = next(mode for mode in body["modes"] if mode["key"] == "league")
    assert league["y_metric"] == "games_back"
    assert league["higher_is_better"] is False
    points = {row["season"]: row["value"] for row in league["points"]}
    assert points[2000] == 0
    assert points[2002] == 3.0
    assert 2001 not in points  # gap year omitted


def test_timeline_playoffs_and_club_omits_xii() -> None:
    _wipe()
    alpha_id, _beta_id, _league_id = _seed_league_pair()
    _seed_playoff(alpha_id)

    response = client.get(f"/api/teams/{alpha_id}/timeline")
    assert response.status_code == 200, response.text
    body = response.json()
    by_key = {mode["key"]: mode for mode in body["modes"]}

    playoffs = by_key["playoffs"]
    assert playoffs["points"][0]["season"] == 2000
    assert playoffs["points"][0]["value"] == 1
    assert playoffs["points"][0]["label"] == "Champion"

    # Clubs do not play XII — no xii/xxi mode tab (SIM-429).
    assert "xii" not in by_key
    assert "xxi" not in by_key
    assert body["is_national"] is False


def test_timeline_national_includes_xii_mode() -> None:
    _wipe()
    nation_id = _seed_national_with_xii()

    response = client.get(f"/api/teams/{nation_id}/timeline")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_national"] is True
    by_key = {mode["key"]: mode for mode in body["modes"]}

    assert "xxi" not in by_key
    xii = by_key["xii"]
    assert xii["label"] == "XII"
    assert xii["y_metric"] == "tier"
    assert xii["points"][0]["value"] == 3
    assert xii["points"][0]["label"] == "Big XII Tables III"
    assert body["default_mode"] == "xii"


def test_timeline_404_for_missing_team() -> None:
    _wipe()
    response = client.get("/api/teams/999999/timeline")
    assert response.status_code == 404
