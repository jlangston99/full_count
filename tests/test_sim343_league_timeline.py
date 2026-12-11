"""SIM-343: league multi-team season timeline — all clubs, GB overlay."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.main import app
from backend.models import Base, Team, TeamSeasonHistory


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


def test_league_timeline_overlays_all_teams() -> None:
    _wipe()
    alpha_id, beta_id, league_id = _seed_league_pair()

    response = client.get(f"/api/leagues/{league_id}/timeline")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["league_id"] == league_id
    assert body["default_mode"] == "league"
    assert {team["id"] for team in body["teams"]} >= {alpha_id, beta_id}
    assert all("logo_path" in team or "logo_paths" in team for team in body["teams"])

    league = next(mode for mode in body["modes"] if mode["key"] == "league")
    assert league["y_metric"] == "games_back"
    assert league["higher_is_better"] is False
    by_team = {entry["team_id"]: entry for entry in league["series"]}
    assert alpha_id in by_team and beta_id in by_team
    assert by_team[alpha_id]["team"]["id"] == alpha_id
    alpha_points = {row["season"]: row["value"] for row in by_team[alpha_id]["points"]}
    beta_points = {row["season"]: row["value"] for row in by_team[beta_id]["points"]}
    assert alpha_points[2000] == 0
    assert beta_points[2000] == 5.0
    assert alpha_points[2002] == 3.0
    assert beta_points[2002] == 0
    assert 2001 not in alpha_points

    # League Detail timeline is League + Playoffs only (SIM-530).
    # Club leagues omit XII entirely (SIM-429).
    mode_keys = {mode["key"] for mode in body["modes"]}
    assert mode_keys == {"league", "playoffs"}
    assert "tournaments" not in mode_keys
    assert "gac" not in mode_keys
    assert "xii" not in mode_keys
    assert "xxi" not in mode_keys


def test_league_timeline_404() -> None:
    _wipe()
    response = client.get("/api/leagues/999999/timeline")
    assert response.status_code == 404


def test_team_timeline_includes_team_branding_and_series() -> None:
    _wipe()
    alpha_id, _beta_id, _league_id = _seed_league_pair()
    response = client.get(f"/api/teams/{alpha_id}/timeline")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["team"]["id"] == alpha_id
    assert body["teams"][0]["id"] == alpha_id
    league = next(mode for mode in body["modes"] if mode["key"] == "league")
    assert len(league["series"]) == 1
    assert league["series"][0]["team_id"] == alpha_id
    assert league["points"][0]["season"] == 2000
