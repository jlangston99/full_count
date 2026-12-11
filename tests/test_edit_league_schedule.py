"""SIM-28: Edit League schedule config — offseason-only PATCH + regenerate."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.database import SessionLocal
from backend.main import app
from backend.models import CurrentSeasonState, Game, LeagueScheduleConfig
from backend.seed import reset_database


client = TestClient(app)


def _create_league_payload(**overrides):
    payload = {
        "name": "Schedule Edit League",
        "abbreviation": "SEL",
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


def test_schedule_patch_allowed_in_offseason_and_regenerates() -> None:
    reset_database()
    created = client.post("/api/leagues", json=_create_league_payload())
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]

    state = client.get("/api/season/state")
    assert state.status_code == 200
    assert state.json()["is_offseason"] is True
    assert state.json()["current_phase"] == "offseason"

    with SessionLocal() as db:
        season = db.get(CurrentSeasonState, 1).season
        before = int(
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

    patched = client.patch(
        f"/api/leagues/{league_id}",
        json={"schedule": {"config_type": "total_games", "total_games": 40}},
    )
    assert patched.status_code == 200, patched.text

    detail = client.get(f"/api/leagues/{league_id}")
    assert detail.status_code == 200
    config = detail.json()["schedule_config"]
    assert config["config_type"] == "total_games"
    assert config["total_games"] == 40

    with SessionLocal() as db:
        season = db.get(CurrentSeasonState, 1).season
        stored = db.scalar(select(LeagueScheduleConfig).where(LeagueScheduleConfig.league_id == league_id))
        assert stored is not None
        assert stored.total_games == 40
        after = int(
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
        assert after > before
        assert after > 0


def test_schedule_patch_blocked_outside_offseason() -> None:
    reset_database()
    created = client.post("/api/leagues", json=_create_league_payload())
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]

    _set_phase("league")
    blocked = client.patch(
        f"/api/leagues/{league_id}",
        json={"schedule": {"config_type": "total_games", "total_games": 99}},
    )
    assert blocked.status_code == 400, blocked.text
    assert "offseason" in blocked.json()["detail"].lower()

    detail = client.get(f"/api/leagues/{league_id}")
    assert detail.json()["schedule_config"]["total_games"] == 20

    # Metadata-only PATCH still works outside offseason.
    meta = client.patch(f"/api/leagues/{league_id}", json={"name": "Schedule Edit League Renamed"})
    assert meta.status_code == 200, meta.text
    assert meta.json()["name"] == "Schedule Edit League Renamed"


def test_schedule_opponent_class_patch_in_offseason() -> None:
    reset_database()
    created = client.post("/api/leagues", json=_create_league_payload())
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]

    patched = client.patch(
        f"/api/leagues/{league_id}",
        json={
            "schedule": {
                "config_type": "by_opponent_class",
                "games_vs_division": 4,
                "games_vs_same_subleague": 2,
                "games_vs_other_subleague": 0,
            }
        },
    )
    assert patched.status_code == 200, patched.text
    config = client.get(f"/api/leagues/{league_id}").json()["schedule_config"]
    assert config["config_type"] == "by_opponent_class"
    assert config["games_vs_division"] == 4
    assert config["games_vs_same_subleague"] == 2
    assert config["games_vs_other_subleague"] == 0
    assert config["total_games"] is None
