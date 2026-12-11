"""Adding teams / creating leagues must rebuild schedules so new clubs get games."""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import and_, func, or_, select

from backend.database import SessionLocal
from backend.main import app
from backend.models import CurrentSeasonState, Game, LeagueScheduleConfig, Team
from backend.seed import reset_database
from backend.sim.schedule import generate_league_schedule, repair_unscheduled_league_teams


client = TestClient(app)


def _league_payload(**overrides):
    payload = {
        "name": "Schedule Membership League",
        "abbreviation": "SML",
        "region": "Europe",
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": 20},
        "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
        "teams": [
            {
                "name": "Alpha",
                "nick_name": "Aces",
                "abbreviation": "ALP",
                "country": "France",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Beta",
                "nick_name": "Bears",
                "abbreviation": "BET",
                "country": "Germany",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Gamma",
                "nick_name": "Goats",
                "abbreviation": "GAM",
                "country": "Italy",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Delta",
                "nick_name": "Dogs",
                "abbreviation": "DEL",
                "country": "Spain",
                "subleague": "Main",
                "division": "Main",
            },
        ],
    }
    payload.update(overrides)
    return payload


def _set_phase(phase: str) -> None:
    with SessionLocal() as db:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = phase
        db.commit()


def _team_regular_game_count(db, team_id: int, season: int) -> int:
    return int(
        db.scalar(
            select(func.count(Game.id)).where(
                and_(
                    Game.season == season,
                    Game.game_type == "regular",
                    or_(Game.home_team_id == team_id, Game.away_team_id == team_id),
                )
            )
        )
        or 0
    )


def test_create_league_generates_schedule_for_teams() -> None:
    reset_database()
    created = client.post("/api/leagues", json=_league_payload())
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]

    with SessionLocal() as db:
        season = db.get(CurrentSeasonState, 1).season
        games = int(
            db.scalar(
                select(func.count(Game.id)).where(
                    Game.league_id == league_id,
                    Game.season == season,
                    Game.game_type == "regular",
                    Game.status == "scheduled",
                )
            )
            or 0
        )
        assert games > 0
        teams = db.scalars(select(Team).where(Team.league_id == league_id)).all()
        assert len(teams) == 4
        for team in teams:
            assert _team_regular_game_count(db, team.id, season) > 0


def test_adding_team_in_offseason_rebuilds_schedule() -> None:
    reset_database()
    _set_phase("offseason")
    created = client.post("/api/leagues", json=_league_payload())
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]

    detail = client.get(f"/api/leagues/{league_id}")
    assert detail.status_code == 200
    body = detail.json()
    teams = body["teams"]
    by_abbr = {t["abbreviation"]: t for t in teams}
    divisions = client.get(f"/api/leagues/{league_id}/divisions").json()
    sub = divisions["subleagues"][0]
    main_div = divisions["divisions"][0]

    patched = client.patch(
        f"/api/leagues/{league_id}",
        json={
            "subleagues": [
                {
                    "id": sub["id"],
                    "name": sub["name"],
                    "divisions": [{"id": main_div["id"], "name": main_div["name"]}],
                }
            ],
            "teams": [
                {
                    "id": by_abbr["ALP"]["id"],
                    "subleague": "Main",
                    "division": "Main",
                },
                {
                    "id": by_abbr["BET"]["id"],
                    "subleague": "Main",
                    "division": "Main",
                },
                {
                    "id": by_abbr["GAM"]["id"],
                    "subleague": "Main",
                    "division": "Main",
                },
                {
                    "id": by_abbr["DEL"]["id"],
                    "subleague": "Main",
                    "division": "Main",
                },
                {
                    "name": "Epsilon",
                    "nick_name": "Eagles",
                    "abbreviation": "EPS",
                    "country": "Portugal",
                    "subleague": "Main",
                    "division": "Main",
                },
            ],
            # Unchanged schedule numbers — previously skipped regenerate.
            "schedule": {"config_type": "total_games", "total_games": 20},
        },
    )
    assert patched.status_code == 200, patched.text

    with SessionLocal() as db:
        season = db.get(CurrentSeasonState, 1).season
        epsilon = db.scalar(select(Team).where(Team.abbreviation == "EPS", Team.league_id == league_id))
        assert epsilon is not None
        assert _team_regular_game_count(db, epsilon.id, season) > 0
        for abbr in ("ALP", "BET", "GAM", "DEL", "EPS"):
            team = db.scalar(select(Team).where(Team.abbreviation == abbr, Team.league_id == league_id))
            assert team is not None
            assert _team_regular_game_count(db, team.id, season) > 0


def test_repair_unscheduled_teams_builds_next_season_when_slate_complete() -> None:
    reset_database()
    created = client.post("/api/leagues", json=_league_payload(name="Repair League", abbreviation="RPL"))
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]

    with SessionLocal() as db:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        season = int(state.season)
        # Simulate "added after schedule freeze": wipe a team's involvement by
        # regenerating for a subset, then re-adding an orphan team id on the league.
        teams = list(db.scalars(select(Team).where(Team.league_id == league_id).order_by(Team.id)).all())
        orphan = teams[-1]
        # Delete all scheduled games, rebuild for everyone except orphan, then
        # mark those games final and leave orphan at 0.
        for game in db.scalars(
            select(Game).where(Game.league_id == league_id, Game.season == season, Game.game_type == "regular")
        ).all():
            db.delete(game)
        db.flush()
        kept = [t for t in teams if t.id != orphan.id]
        # Temporarily detach orphan so generator ignores it.
        orphan.league_id = None
        db.flush()
        generate_league_schedule(db, league_id, season, date(season, 1, 1))
        for game in db.scalars(
            select(Game).where(Game.league_id == league_id, Game.season == season, Game.game_type == "regular")
        ).all():
            game.status = "final"
        orphan.league_id = league_id
        state.current_phase = "postseason_i"
        db.commit()
        orphan_id = orphan.id

    with SessionLocal() as db:
        assert _team_regular_game_count(db, orphan_id, season) == 0
        assert repair_unscheduled_league_teams(db) is True
        db.commit()
        # Current season finals preserved; next season includes the orphan.
        assert _team_regular_game_count(db, orphan_id, season) == 0
        assert _team_regular_game_count(db, orphan_id, season + 1) > 0
        finals = int(
            db.scalar(
                select(func.count(Game.id)).where(
                    Game.league_id == league_id,
                    Game.season == season,
                    Game.game_type == "regular",
                    Game.status == "final",
                )
            )
            or 0
        )
        assert finals > 0
        config = db.scalar(select(LeagueScheduleConfig).where(LeagueScheduleConfig.league_id == league_id))
        assert config is not None
