"""SIM-261: transaction log foundation — retirements and roster signings."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import Player, TransactionLog
from backend.seed import reset_database
from backend.sim.calendar import confirm_offseason


client = TestClient(app)


def setup_module() -> None:
    reset_database()


def test_offseason_confirm_writes_retire_and_sign_transactions() -> None:
    reset_database()
    db = SessionLocal()
    try:
        # Development (retirements / roster fill) runs on confirm, not preview.
        applied = confirm_offseason(db)
        db.commit()
        development = applied.get("development") or {}
        retired_names = set(development.get("retired_players") or [])
        new_names = set(development.get("new_players") or [])

        rows = db.scalars(select(TransactionLog).order_by(TransactionLog.id)).all()
        assert rows, "expected transaction rows after offseason confirm"

        retire_rows = [row for row in rows if row.event_type == "retire"]
        sign_rows = [row for row in rows if row.event_type == "sign"]
        assert retire_rows, "expected retirement transactions"
        assert retired_names, "expected retired player names in development summary"
        # Roster fill only signs when a position falls below target after retirements.
        if new_names:
            assert sign_rows, "expected signing transactions when development drafted replacements"

        for row in retire_rows:
            assert row.player_id is not None
            player = db.get(Player, row.player_id)
            assert player is not None
            assert player.name in retired_names
            assert row.headline.endswith("retires")
            assert player.is_active is False
            assert player.retired_season is not None

        for row in sign_rows:
            assert row.player_id is not None
            assert row.team_id is not None
            player = db.get(Player, row.player_id)
            assert player is not None
            assert any(player.name in name for name in new_names)

        response = client.get("/api/transactions?limit=500")
        assert response.status_code == 200
        payload = response.json()
        assert isinstance(payload, list)
        assert len(payload) == len(rows)
        assert all(item["type"] in {"retire", "sign", "trade", "position_change"} for item in payload)
        assert all(item.get("player") for item in payload if item["type"] == "retire")

        filtered = client.get("/api/transactions?type=retire&limit=500")
        assert filtered.status_code == 200
        assert all(item["type"] == "retire" for item in filtered.json())

        player_id = retire_rows[0].player_id
        by_player = client.get(f"/api/transactions?player_id={player_id}")
        assert by_player.status_code == 200
        assert all(item["player_id"] == player_id for item in by_player.json())

        class_season = retire_rows[0].season
        report = client.get(f"/api/offseason/{class_season}/retirements")
        assert report.status_code == 200
        class_payload = report.json()
        assert class_payload["count"] >= len(retire_rows)
        report_names = {row["name"] for row in class_payload["retirements"]}
        assert retired_names <= report_names
    finally:
        db.close()


def test_transaction_seasons_endpoint() -> None:
    reset_database()
    response = client.get("/api/transactions/seasons")
    assert response.status_code == 200
    seasons = response.json()
    assert isinstance(seasons, list)
    assert seasons
