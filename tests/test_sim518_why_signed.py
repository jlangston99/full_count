"""SIM-518: top deciding-factor helper + payload.why / signing_details."""

from __future__ import annotations

import random
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import Player, TransactionLog
from backend.sim.free_agency import derive_top_factor, run_free_agency
from backend.sim.free_agent_preferences import WEIGHT_KEYS, PlayerPreferences, PreferenceNos, PreferenceWeights
from tests.test_free_agency import (
    SEASON,
    _nation,
    _one_club,
    _park,
    _player,
    _stock,
    _two_clubs,
)


client = TestClient(app)


def test_derive_top_factor_weight_tilt_and_tie_break() -> None:
    weights = {key: 0.1 for key in WEIGHT_KEYS}
    weights["money"] = 0.4
    weights["years"] = 0.3
    winner = {key: 0.5 for key in WEIGHT_KEYS}
    winner["money"] = 0.9
    winner["years"] = 0.9
    runner = {key: 0.5 for key in WEIGHT_KEYS}
    runner["money"] = 0.5
    runner["years"] = 0.2

    top = derive_top_factor(weights, winner, runner)
    assert top is not None
    assert top["key"] == "years"  # 0.3 * 0.7 = 0.21 > 0.4 * 0.4 = 0.16
    assert top["label"] == "Years"
    assert top["runner_up_score"] == 0.2

    # Equal margins: first WEIGHT_KEYS key wins (hometown before money).
    equal_weights = {key: 0.0 for key in WEIGHT_KEYS}
    equal_weights["hometown"] = 0.5
    equal_weights["money"] = 0.5
    equal_winner = {key: 0.0 for key in WEIGHT_KEYS}
    equal_winner["hometown"] = 1.0
    equal_winner["money"] = 1.0
    equal_runner = {key: 0.0 for key in WEIGHT_KEYS}
    tied = derive_top_factor(equal_weights, equal_winner, equal_runner)
    assert tied is not None
    assert tied["key"] == "hometown"


def test_derive_top_factor_single_offer_and_missing_data() -> None:
    weights = {key: 0.0 for key in WEIGHT_KEYS}
    weights["location"] = 0.6
    weights["aav"] = 0.4
    winner = {key: 0.0 for key in WEIGHT_KEYS}
    winner["location"] = 0.8
    winner["aav"] = 1.0
    top = derive_top_factor(weights, winner, None)
    assert top is not None
    assert top["key"] == "location"  # 0.6 * 0.8 = 0.48 > 0.4 * 1.0
    assert "runner_up_score" not in top

    assert derive_top_factor(None, winner) is None
    assert derive_top_factor(weights, None) is None
    assert derive_top_factor({key: 0.0 for key in WEIGHT_KEYS}, {key: 0.0 for key in WEIGHT_KEYS}) is None

    # All deltas vs runner-up non-positive → fall back to weight * winner score.
    dominated = derive_top_factor(
        weights,
        {key: 0.0 for key in WEIGHT_KEYS} | {"location": 0.8, "aav": 1.0},
        {key: 1.0 for key in WEIGHT_KEYS},
    )
    assert dominated is not None
    assert dominated["key"] == "location"
    assert "runner_up_score" not in dominated


def test_run_free_agency_persists_why_and_signing_details() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, needy, quiet = _two_clubs(db, token)
        _stock(db, needy, token, "Needy", missing={"SS"})
        _stock(db, quiet, token, "Quiet", missing=set())
        star = _player(db, f"Star {token}", "SS", 90)
        star.fa_preferences = PlayerPreferences(
            weights=PreferenceWeights(money=0.55, hometown=0.09, years=0.09, aav=0.09, league_prestige=0.09, location=0.09),
            hard_nos=PreferenceNos(),
            soft_nos=PreferenceNos(),
        ).to_dict()
        _park(db, {needy.id, quiet.id}, {star.id})

        result = run_free_agency(db, SEASON, random.Random(5181), allow_generate=False)
        db.refresh(star)
        assert star.team_id == needy.id
        assert result["signings"] >= 1
        assert isinstance(result.get("signing_details"), list)
        assert result["signing_details"]

        detail_ids = {row["transaction_id"] for row in result["signing_details"]}
        sign_rows = list(
            db.scalars(
                select(TransactionLog).where(
                    TransactionLog.event_type == "sign",
                    TransactionLog.season == SEASON,
                    TransactionLog.player_id == star.id,
                )
            ).all()
        )
        assert len(sign_rows) == 1
        row = sign_rows[0]
        assert row.id in detail_ids
        assert row.team_id == needy.id
        why = row.payload.get("why")
        assert isinstance(why, dict)
        assert why.get("kind") == "utility"
        top = why.get("top_factor")
        assert isinstance(top, dict)
        assert top["key"] in WEIGHT_KEYS
        assert top.get("label")
        assert float(top.get("margin") or 0) > 0

        matched = next(item for item in result["signing_details"] if item["transaction_id"] == row.id)
        assert matched["player_id"] == star.id
        assert matched["team_id"] == needy.id
        assert matched["kind"] == "utility"
        assert matched.get("top_factor", {}).get("key") == top["key"]
    finally:
        db.rollback()
        db.close()


def test_generated_and_commissioner_have_no_top_factor() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, team = _one_club(db, token)
        _stock(db, team, token, "Club", missing={"CL"})
        result = run_free_agency(db, SEASON, random.Random(5182), allow_generate=True)
        assert result["generated"] >= 1
        generated_details = [row for row in result["signing_details"] if row.get("kind") == "generated"]
        assert generated_details
        assert all(row.get("top_factor") is None for row in generated_details)

        debut_id = generated_details[0]["player_id"]
        debut_row = db.scalar(
            select(TransactionLog).where(
                TransactionLog.player_id == debut_id,
                TransactionLog.event_type == "sign",
            )
        )
        assert debut_row is not None
        assert debut_row.payload.get("why", {}).get("kind") == "generated"
        assert debut_row.payload.get("why", {}).get("top_factor") is None
    finally:
        db.rollback()
        db.close()

    # Commissioner override omits why.
    token2 = uuid4().hex[:8]
    db = SessionLocal()
    free_id = None
    try:
        _league, club = _one_club(db, token2)
        nation = _nation(db, token2)
        free = _player(db, f"Free {token2}", "1B", 70, team_id=None, status="free_agent", nation_id=nation.id)
        free_id = free.id
        _park(db, {club.id}, {free.id})
        db.commit()
        response = client.post(
            "/api/transactions/override/sign",
            json={"player_id": free.id, "action": "sign", "team_id": club.id, "season": SEASON},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert "why" not in (body.get("payload") or {})

        listed = client.get(f"/api/transactions?season={SEASON}&type=sign&player_id={free.id}")
        assert listed.status_code == 200
        match = next(item for item in listed.json() if item["player_id"] == free.id)
        assert "why" not in (match.get("payload") or {})
    finally:
        if free_id is not None:
            cleanup = SessionLocal()
            try:
                row = cleanup.get(Player, free_id)
                if row is not None:
                    row.is_active = False
                    row.team_id = None
                    cleanup.commit()
            finally:
                cleanup.close()
        db.close()


def test_no_signings_returns_empty_signing_details() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, team = _one_club(db, token)
        _stock(db, team, token, "Full", missing=set())
        result = run_free_agency(db, SEASON, random.Random(5183), allow_generate=False)
        assert result["signings"] == 0
        assert result["signing_details"] == []
    finally:
        db.rollback()
        db.close()


def test_legacy_payload_without_why_serializes_safely() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    player_id = None
    try:
        _league, team = _one_club(db, token)
        nation = _nation(db, token)
        player = _player(db, f"Legacy {token}", "C", 60, team_id=team.id, status="pro", nation_id=nation.id)
        player_id = player.id
        row = TransactionLog(
            season=SEASON,
            event_type="sign",
            headline=f"{player.name} signed by Club",
            detail="Legacy signing",
            team_id=team.id,
            player_id=player.id,
            nation_id=nation.id,
            payload={"action": "sign", "position": "C"},
        )
        db.add(row)
        db.commit()
        listed = client.get(f"/api/transactions?season={SEASON}&type=sign&player_id={player.id}")
        assert listed.status_code == 200
        match = next(item for item in listed.json() if item["player_id"] == player.id)
        assert match["payload"].get("why") is None
        assert match["team_id"] == team.id
    finally:
        if player_id is not None:
            cleanup = SessionLocal()
            try:
                row = cleanup.get(Player, player_id)
                if row is not None:
                    row.is_active = False
                    cleanup.commit()
            finally:
                cleanup.close()
        db.close()
