"""SIM-226: amateurs enter free agency. This world has no draft."""

from __future__ import annotations

import importlib.util
import inspect
import random
from uuid import uuid4

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import TransactionLog
from backend.sim.calendar import _run_offseason_trade_window
from backend.sim.free_agency import enter_amateurs_into_free_agency, run_free_agency
from backend.sim.retirement import apply_retirement
from tests.test_free_agency import SEASON, _one_club, _park, _player, _stock

DRAFT_EVENT_TYPES = ("draft", "draft_pick")


def test_draft_pass_is_not_on_the_offseason_path() -> None:
    assert importlib.util.find_spec("backend.sim.draft") is None
    source = inspect.getsource(_run_offseason_trade_window)
    assert "run_draft" not in source
    assert "draft_pick" not in source


def test_aged_out_amateur_becomes_a_free_agent_and_signs_without_a_draft() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, team = _one_club(db, token)
        _stock(db, team, token, "Club", missing={"SS"})
        youth = _player(db, f"Youth {token}", "SS", 99, status="amateur")
        youth.age = 16
        graduate = _player(db, f"Graduate {token}", "SS", 88, status="amateur")
        graduate.age = 22
        spare = _player(db, f"Spare {token}", "1B", 70, status="amateur")
        spare.age = 23
        _park(db, {team.id}, {youth.id, graduate.id, spare.id})

        entered = enter_amateurs_into_free_agency(db)
        db.refresh(youth)
        db.refresh(graduate)
        db.refresh(spare)
        assert entered == 2
        assert youth.player_status == "amateur"
        assert youth.team_id is None
        assert graduate.player_status == "free_agent"
        assert graduate.team_id is None
        assert spare.player_status == "free_agent"
        assert spare.team_id is None

        # Neutral prefs so SIM-516 hard-nos do not obscure the no-draft path.
        from backend.sim.free_agent_preferences import (
            PlayerPreferences,
            PreferenceNos,
            PreferenceWeights,
        )

        neutral = PlayerPreferences(
            weights=PreferenceWeights(),
            hard_nos=PreferenceNos(),
            soft_nos=PreferenceNos(),
        ).to_dict()
        graduate.fa_preferences = neutral
        spare.fa_preferences = neutral
        db.flush()

        result = run_free_agency(db, SEASON, random.Random(226))
        db.refresh(youth)
        db.refresh(graduate)
        db.refresh(spare)

        assert graduate.team_id == team.id
        assert graduate.player_status == "pro"
        assert spare.team_id is None
        assert spare.player_status == "free_agent"
        assert youth.player_status == "amateur"
        assert youth.team_id is None
        assert result["from_pool"] == 1
        assert result["generated"] == 0

        sign_row = db.scalar(
            select(TransactionLog).where(
                TransactionLog.player_id == graduate.id,
                TransactionLog.event_type == "sign",
            )
        )
        assert sign_row is not None
        assert sign_row.team_id == team.id
        for player in (youth, graduate, spare):
            draft_row = db.scalar(
                select(TransactionLog.id).where(
                    TransactionLog.player_id == player.id,
                    TransactionLog.event_type.in_(DRAFT_EVENT_TYPES),
                )
            )
            assert draft_row is None
    finally:
        db.rollback()
        db.close()


def test_in_window_amateur_is_not_signed_or_drafted() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, team = _one_club(db, token)
        _stock(db, team, token, "Club", missing={"SS"})
        youth = _player(db, f"Only Youth {token}", "SS", 99, status="amateur")
        youth.age = 17
        _park(db, {team.id}, {youth.id})

        result = run_free_agency(db, SEASON, random.Random(227))
        db.refresh(youth)
        assert youth.player_status == "amateur"
        assert youth.team_id is None
        assert result["from_pool"] == 0
        assert result["generated"] == 1
        assert result["amateurs_entered"] == 0
        draft_row = db.scalar(
            select(TransactionLog.id).where(
                TransactionLog.player_id == youth.id,
                TransactionLog.event_type.in_(DRAFT_EVENT_TYPES),
            )
        )
        assert draft_row is None
    finally:
        db.rollback()
        db.close()


def test_retirement_marks_retired_and_inactive() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, team = _one_club(db, token)
        player = _player(db, f"Vet {token}", "CF", 50, team_id=team.id, status="pro")
        apply_retirement(db, player, retirement_season=SEASON, overall=50)
        assert player.is_active is False
        assert player.player_status == "retired"
    finally:
        db.rollback()
        db.close()
