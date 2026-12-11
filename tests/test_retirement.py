"""SIM-232: player retirement rules, class report, commissioner overrides."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import CurrentSeasonState, Player, Team, TransactionLog
from backend.seed import reset_database
from backend.sim.retirement import (
    RETIREMENT_CONFIG,
    hall_of_fame_export,
    should_retire,
)


client = TestClient(app)


def setup_module() -> None:
    reset_database()


def _active_player(**overrides) -> Player:
    defaults = {
        "name": "Test Player",
        "position": "CF",
        "age": 30,
        "debut_age": 21,
        "peak_age": 28,
        "bats": "R",
        "throws": "R",
        "is_active": True,
        "retired_season": None,
        "retirement_postponed_until_season": None,
        "max_pot": 80,
    }
    defaults.update(overrides)
    return Player(**defaults)


def test_should_retire_age_edges() -> None:
    young = _active_player(age=39)
    old = _active_player(age=40)
    assert should_retire(young, overall=50) is False
    assert should_retire(old, overall=50) is True


def test_should_retire_weak_overall_edges() -> None:
    weak_young = _active_player(age=31)
    weak_old_enough = _active_player(age=32)
    strong = _active_player(age=35)
    threshold = RETIREMENT_CONFIG["weak_overall_threshold"]
    assert should_retire(weak_young, overall=threshold - 1) is False
    assert should_retire(weak_old_enough, overall=threshold - 1) is True
    assert should_retire(strong, overall=threshold) is False


def test_should_retire_respects_postpone_flag() -> None:
    player = _active_player(age=42, retirement_postponed_until_season=2001)
    assert should_retire(player, overall=20, retirement_season=2001) is False
    assert should_retire(player, overall=20, retirement_season=2002) is True


def test_retirement_class_report_and_override() -> None:
    reset_database()
    with SessionLocal() as db:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        season = int(state.season)
        team = db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(1)).first()
        assert team is not None
        candidate = db.scalars(
            select(Player).where(Player.is_active.is_(True), Player.team_id == team.id).limit(1)
        ).first()
        assert candidate is not None
        player_id = candidate.id
        player_name = candidate.name
        candidate.age = 41
        db.commit()

    force = client.post(
        "/api/transactions/override/retire",
        json={"player_id": player_id, "action": "force", "season": season},
    )
    assert force.status_code == 200, force.text
    force_body = force.json()
    assert force_body["action"] == "force"
    assert force_body["is_active"] is False
    assert force_body["retired_season"] == season

    report = client.get(f"/api/offseason/{season}/retirements")
    assert report.status_code == 200
    payload = report.json()
    assert payload["season"] == season
    assert payload["count"] >= 1
    names = {row["name"] for row in payload["retirements"]}
    assert player_name in names
    matched = next(row for row in payload["retirements"] if row["player_id"] == player_id)
    assert matched["age"] == 41
    assert "overall" in matched

    with SessionLocal() as db:
        rows = db.scalars(
            select(TransactionLog).where(
                TransactionLog.player_id == player_id,
                TransactionLog.event_type == "retire",
            )
        ).all()
        assert rows
        assert any(
            isinstance(row.payload, dict) and row.payload.get("source") == "commissioner" for row in rows
        )
        hof = hall_of_fame_export(db)
        assert any(entry["player_id"] == player_id for entry in hof)


def test_commissioner_postpone_skips_auto_retire() -> None:
    reset_database()
    with SessionLocal() as db:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        season = int(state.season)
        player = db.scalars(select(Player).where(Player.is_active.is_(True)).limit(1)).first()
        assert player is not None
        player_id = player.id
        player.age = 42
        db.commit()

    postpone = client.post(
        "/api/transactions/override/retire",
        json={"player_id": player_id, "action": "postpone", "season": season},
    )
    assert postpone.status_code == 200, postpone.text
    body = postpone.json()
    assert body["action"] == "postpone"
    assert body["retirement_postponed_until_season"] == season
    assert body["is_active"] is True

    with SessionLocal() as db:
        player = db.get(Player, player_id)
        assert player is not None
        assert player.is_active is True
        assert player.retirement_postponed_until_season == season
        assert should_retire(player, overall=20, retirement_season=season) is False

        log_rows = db.scalars(select(TransactionLog).where(TransactionLog.player_id == player_id)).all()
        assert any(
            isinstance(row.payload, dict)
            and row.payload.get("source") == "commissioner"
            and row.payload.get("action") == "postpone"
            for row in log_rows
        )


def test_override_rejects_invalid_action() -> None:
    reset_database()
    response = client.post(
        "/api/transactions/override/retire",
        json={"player_id": 1, "action": "unretire", "season": 2000},
    )
    assert response.status_code == 400
