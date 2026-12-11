"""SIM-418: Soft B — optional total_games max on by_opponent_class."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import CurrentSeasonState, Game, LeagueScheduleConfig
from backend.seed import reset_database
from backend.sim.schedule import (
    _max_team_games,
    resolve_opponent_class_counts,
)


client = TestClient(app)


def _teams_two_divs_of_five():
    """10 clubs, one subleague, two divisions of five."""
    teams = []
    for index in range(10):
        teams.append(
            SimpleNamespace(
                id=index + 1,
                division_id=1 if index < 5 else 2,
                subleague_id=1,
            )
        )
    return teams


def _config(*, total_games, v_div, v_sl, v_ol):
    return SimpleNamespace(
        config_type="by_opponent_class",
        total_games=total_games,
        games_vs_division=v_div,
        games_vs_same_subleague=v_sl,
        games_vs_other_subleague=v_ol,
    )


def test_walkthrough_ratio_fill_yields_16_7_0_at_99() -> None:
    teams = _teams_two_divs_of_five()
    resolved = resolve_opponent_class_counts(
        teams,
        _config(total_games=100, v_div=10, v_sl=5, v_ol=0),
    )
    assert resolved.games_vs_division == 16
    assert resolved.games_vs_same_subleague == 7
    assert resolved.games_vs_other_subleague == 0
    assert _max_team_games(teams, 16, 7, 0) == 99
    assert any("99" in warning and "100" in warning for warning in resolved.warnings)


def test_exact_counts_when_total_omitted() -> None:
    teams = _teams_two_divs_of_five()
    resolved = resolve_opponent_class_counts(
        teams,
        _config(total_games=None, v_div=10, v_sl=5, v_ol=0),
    )
    assert (resolved.games_vs_division, resolved.games_vs_same_subleague, resolved.games_vs_other_subleague) == (
        10,
        5,
        0,
    )
    assert resolved.warnings == []
    assert _max_team_games(teams, 10, 5, 0) == 65


def test_vol_zero_is_noop_during_polish() -> None:
    teams = _teams_two_divs_of_five()
    resolved = resolve_opponent_class_counts(
        teams,
        _config(total_games=100, v_div=10, v_sl=5, v_ol=0),
    )
    assert resolved.games_vs_other_subleague == 0


def test_mins_over_max_warns_and_caps() -> None:
    teams = _teams_two_divs_of_five()
    # Base from mins 20/10/0 = 4*20+5*10 = 130 > 50.
    resolved = resolve_opponent_class_counts(
        teams,
        _config(total_games=50, v_div=20, v_sl=10, v_ol=0),
    )
    assert _max_team_games(
        teams,
        resolved.games_vs_division,
        resolved.games_vs_same_subleague,
        resolved.games_vs_other_subleague,
    ) <= 50
    assert any("minimums" in warning.lower() or "reducing" in warning.lower() for warning in resolved.warnings)


def test_uneven_divisions_never_exceed_max() -> None:
    # Div A has 4 teams, Div B has 6 — busiest team still capped.
    teams = []
    for index in range(10):
        teams.append(
            SimpleNamespace(
                id=index + 1,
                division_id=1 if index < 4 else 2,
                subleague_id=1,
            )
        )
    resolved = resolve_opponent_class_counts(
        teams,
        _config(total_games=80, v_div=8, v_sl=4, v_ol=0),
    )
    assert (
        _max_team_games(
            teams,
            resolved.games_vs_division,
            resolved.games_vs_same_subleague,
            resolved.games_vs_other_subleague,
        )
        <= 80
    )


def _create_ten_team_league_payload(**schedule_overrides):
    schedule = {
        "config_type": "by_opponent_class",
        "games_vs_division": 10,
        "games_vs_same_subleague": 5,
        "games_vs_other_subleague": 0,
    }
    schedule.update(schedule_overrides)
    east = [
        {
            "name": f"East{i}",
            "nick_name": f"E{i}",
            "abbreviation": f"E{i}",
            "country": "USA",
            "subleague": "Main",
            "division": "East",
        }
        for i in range(5)
    ]
    west = [
        {
            "name": f"West{i}",
            "nick_name": f"W{i}",
            "abbreviation": f"W{i}",
            "country": "USA",
            "subleague": "Main",
            "division": "West",
        }
        for i in range(5)
    ]
    return {
        "name": "Hybrid Schedule League",
        "abbreviation": "HSL",
        "region": "Pacific",
        "level": "1",
        "uses_dh": True,
        "schedule": schedule,
        "subleagues": [{"name": "Main", "divisions": [{"name": "East"}, {"name": "West"}]}],
        "teams": east + west,
    }


def test_api_create_hybrid_stores_total_and_caps_games() -> None:
    reset_database()
    created = client.post(
        "/api/leagues",
        json=_create_ten_team_league_payload(total_games=100),
    )
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]

    detail = client.get(f"/api/leagues/{league_id}")
    assert detail.status_code == 200
    config = detail.json()["schedule_config"]
    assert config["config_type"] == "by_opponent_class"
    assert config["total_games"] == 100
    assert config["games_vs_division"] == 10
    assert config["games_vs_same_subleague"] == 5
    assert config["games_vs_other_subleague"] == 0

    with SessionLocal() as db:
        season = db.get(CurrentSeasonState, 1).season
        from collections import Counter

        counts: Counter[int] = Counter()
        games = db.scalars(
            select(Game).where(
                Game.league_id == league_id,
                Game.season == season,
                Game.game_type == "regular",
            )
        ).all()
        for game in games:
            counts[game.home_team_id] += 1
            counts[game.away_team_id] += 1
        assert counts
        assert max(counts.values()) <= 100
        assert max(counts.values()) == 99


def test_api_patch_opponent_class_keeps_optional_total() -> None:
    reset_database()
    created = client.post(
        "/api/leagues",
        json=_create_ten_team_league_payload(),
    )
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]

    patched = client.patch(
        f"/api/leagues/{league_id}",
        json={
            "schedule": {
                "config_type": "by_opponent_class",
                "total_games": 100,
                "games_vs_division": 10,
                "games_vs_same_subleague": 5,
                "games_vs_other_subleague": 0,
            }
        },
    )
    assert patched.status_code == 200, patched.text

    with SessionLocal() as db:
        stored = db.scalar(select(LeagueScheduleConfig).where(LeagueScheduleConfig.league_id == league_id))
        assert stored is not None
        assert stored.total_games == 100
        assert stored.games_vs_division == 10


def test_total_games_mode_unchanged() -> None:
    reset_database()
    payload = _create_ten_team_league_payload()
    payload["schedule"] = {"config_type": "total_games", "total_games": 40}
    created = client.post("/api/leagues", json=payload)
    assert created.status_code == 200, created.text
    league_id = created.json()["id"]

    config = client.get(f"/api/leagues/{league_id}").json()["schedule_config"]
    assert config["config_type"] == "total_games"
    assert config["total_games"] == 40

    with SessionLocal() as db:
        season = db.get(CurrentSeasonState, 1).season
        from collections import Counter

        counts: Counter[int] = Counter()
        games = db.scalars(
            select(Game).where(
                Game.league_id == league_id,
                Game.season == season,
                Game.game_type == "regular",
            )
        ).all()
        for game in games:
            counts[game.home_team_id] += 1
            counts[game.away_team_id] += 1
        assert set(counts.values()) == {40}
