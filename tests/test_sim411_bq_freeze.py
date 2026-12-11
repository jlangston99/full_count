"""SIM-411 / SIM-488: freeze BQ; custom-only ladders start empty and stay frozen."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.bq_auto_adjust import (
    ladder_field_rows,
    project_stored_bq,
    run_bq_auto_adjust,
    update_bq_growth,
    update_bq_ladder,
    use_builtins_enabled,
)
from backend.database import SessionLocal
from backend.main import app
from backend.models import Nation, WorldMeta
from backend.seed import reset_database
from tests.test_sim292_bq_ladder_v2 import _club, _league, _nation, _reset_db

client = TestClient(app)


def _enable_builtins(db) -> None:
    """Legacy flag is ignored by SIM-488; kept only for migration assertions."""
    update_bq_ladder(db, {"use_builtins": True})


def _disable_all_customs(db) -> None:
    rows = ladder_field_rows(db.get(WorldMeta, 1).bq_ladder)
    update_bq_ladder(db, {row["key"]: {"enabled": False} for row in rows})


def test_project_stored_bq_max_climb_zero_freezes() -> None:
    assert project_stored_bq(0, 0, 6, 1.0, max_climb=0) == (0, 0.0, 0.0, 0.0)
    assert project_stored_bq(2, 0.5, 6, 0.5, max_climb=0) == (2, 0.5, 0.0, 0.0)


def test_builtins_off_by_default_no_silent_climb() -> None:
    _reset_db(author_ladder=False)
    with SessionLocal() as db:
        update_bq_ladder(db, {"use_builtins": False})
        nation = _nation(db, name="Silent", abbreviation="SIL", baseball_quality=0)
        league = _league(db, name="Silent League", region="Ocean", abbr="SIL")
        _club(db, name="Silent Club", country="Silent", league_id=league.id, abbr="SCL")
        meta = db.get(WorldMeta, 1)
        assert meta is not None
        assert use_builtins_enabled(meta.bq_ladder if isinstance(meta.bq_ladder, dict) else None) is False
        db.commit()

        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 0
        assert not any(row["name"] == "Silent" for row in summary["changed"])


def test_customs_off_builtins_on_still_climbs() -> None:
    _reset_db(author_ladder=False)
    with SessionLocal() as db:
        nation = _nation(db, name="Climber", abbreviation="CLM", baseball_quality=0)
        league = _league(db, name="Climb League", region="Ocean", abbr="CLB")
        _club(db, name="Climb Club", country="Climber", league_id=league.id, abbr="CCC")
        _enable_builtins(db)
        added = update_bq_ladder(db, {"add": {"kind": "clubs", "threshold": 1, "rung": 1}})
        meta = db.get(WorldMeta, 1)
        rows = ladder_field_rows(meta.bq_ladder)
        extra = next(row for row in rows if row["builtin"] is False)
        db.commit()

        assert added == {}
        assert use_builtins_enabled(meta.bq_ladder if isinstance(meta.bq_ladder, dict) else None) is True
        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 1
        assert any(row["name"] == "Climber" for row in summary["changed"])


def test_use_builtins_opt_in_toggle() -> None:
    _reset_db(author_ladder=False)
    with SessionLocal() as db:
        update_bq_ladder(db, {"use_builtins": False})
        nation = _nation(db, name="Toggle", abbreviation="TGL", baseball_quality=0)
        league = _league(db, name="Toggle League", region="Ocean", abbr="TGL")
        _club(db, name="Toggle Club", country="Toggle", league_id=league.id, abbr="TGC")
        db.commit()

        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 0
        assert not any(row["name"] == "Toggle" for row in summary["changed"])

        update_bq_ladder(db, {"add": {"kind": "clubs", "threshold": 1, "rung": 1}})
        db.commit()
        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 1
        assert any(row["name"] == "Toggle" for row in summary["changed"])

        update_bq_ladder(db, {"use_builtins": False})
        db.commit()
        meta = db.get(WorldMeta, 1)
        assert meta is not None
        assert use_builtins_enabled(meta.bq_ladder if isinstance(meta.bq_ladder, dict) else None) is False
        assert (meta.bq_ladder or {}).get("_extra")


def test_max_climb_zero_freezes_offseason_climb() -> None:
    _reset_db()
    with SessionLocal() as db:
        nation = _nation(db, name="Frozen", abbreviation="FRZ", baseball_quality=0)
        league = _league(db, name="Frozen League", region="Ocean", abbr="FRZ")
        _club(db, name="Frozen Club", country="Frozen", league_id=league.id, abbr="FCL")
        _enable_builtins(db)
        update_bq_growth(db, {"max_climb": 0, "neighbor_leak": 0})
        db.commit()

        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 0
        assert float(nation.bq_partial or 0) == 0
        assert not any(row["name"] == "Frozen" for row in summary["changed"])


def test_builtins_disabled_and_leak_zero_freezes() -> None:
    _reset_db()
    with SessionLocal() as db:
        haiti = _nation(db, name="Haiti", abbreviation="HAI", baseball_quality=0)
        _nation(db, name="Dominican Republic", abbreviation="DOM", baseball_quality=4)
        league = _league(db, name="Haitian League", region="Caribbean", abbr="HTL")
        _club(db, name="Port Club", country="Haiti", league_id=league.id, abbr="POR")
        _disable_all_customs(db)
        update_bq_growth(db, {"neighbor_leak": 0, "max_climb": 1})
        db.commit()

        rows = ladder_field_rows(db.get(WorldMeta, 1).bq_ladder)
        assert rows
        assert all(row["enabled"] is False for row in rows)

        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(haiti)
        assert haiti.baseball_quality == 0
        assert float(haiti.bq_partial or 0) == 0
        assert not any(row["name"] == "Haiti" for row in summary["changed"])


def test_league_create_respects_max_climb_freeze() -> None:
    reset_database()
    with SessionLocal() as db:
        france = db.scalar(select(Nation).where(Nation.name == "France"))
        assert france is not None
        before = int(france.baseball_quality or 0)
        _enable_builtins(db)
        update_bq_growth(db, {"max_climb": 0, "neighbor_leak": 0})
        db.commit()

    payload = {
        "name": "Freeze League",
        "abbreviation": "FRL",
        "region": "Europe",
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": 162},
        "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
        "teams": [
            {
                "name": "Paris",
                "nick_name": "Lights",
                "abbreviation": "PAR",
                "country": "France",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Lyon",
                "nick_name": "Lions",
                "abbreviation": "LYO",
                "country": "France",
                "subleague": "Main",
                "division": "Main",
            },
        ],
    }
    response = client.post("/api/leagues", json=payload)
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        france = db.scalar(select(Nation).where(Nation.name == "France"))
        assert france is not None
        assert int(france.baseball_quality or 0) == before
        growth = (db.get(WorldMeta, 1).bq_growth or {})
        assert float(growth.get("max_climb") or 0) == pytest.approx(0.0)


def test_league_create_no_builtin_climb_without_opt_in() -> None:
    reset_database()
    with SessionLocal() as db:
        france = db.scalar(select(Nation).where(Nation.name == "France"))
        assert france is not None
        before = int(france.baseball_quality or 0)
        update_bq_ladder(db, {"use_builtins": False})
        meta = db.get(WorldMeta, 1)
        assert meta is not None
        assert use_builtins_enabled(meta.bq_ladder if isinstance(meta.bq_ladder, dict) else None) is False
        db.commit()

    payload = {
        "name": "Opt Out League",
        "abbreviation": "OOL",
        "region": "Europe",
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": 162},
        "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
        "teams": [
            {
                "name": "Paris",
                "nick_name": "Lights",
                "abbreviation": "PAR",
                "country": "France",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Lyon",
                "nick_name": "Lions",
                "abbreviation": "LYO",
                "country": "France",
                "subleague": "Main",
                "division": "Main",
            },
        ],
    }
    response = client.post("/api/leagues", json=payload)
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        france = db.scalar(select(Nation).where(Nation.name == "France"))
        assert france is not None
        assert int(france.baseball_quality or 0) == before
