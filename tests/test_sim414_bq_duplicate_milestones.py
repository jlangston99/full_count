"""SIM-414: commissioner may add multiple BQ milestones with the same kind+params.

SIM-488 removed the premade pack, so duplicates are tested against custom rows.
"""

from __future__ import annotations

from backend.bq_auto_adjust import (
    ladder_field_rows,
    run_bq_auto_adjust,
    update_bq_ladder,
)
from backend.database import SessionLocal
from backend.models import WorldMeta
from tests._custom_ladder_fixture import canonical_custom_rows
from tests.test_sim292_bq_ladder_v2 import _club, _league, _nation, _reset_db


def test_can_add_duplicate_of_custom_and_of_extra() -> None:
    _reset_db()
    with SessionLocal() as db:
        update_bq_ladder(db, {"add": {"kind": "clubs", "threshold": 8, "rung": 5}})
        update_bq_ladder(db, {"add": {"kind": "clubs", "threshold": 8, "rung": 2}})
        meta = db.get(WorldMeta, 1)
        rows = ladder_field_rows(meta.bq_ladder)
        clubs_8 = [row for row in rows if row["kind"] == "clubs" and row.get("params", {}).get("count") == 8]
        # Fixture clubs_8 plus two commissioner extras with identical recipe.
        assert len(clubs_8) == 3
        extras = [row for row in clubs_8 if row["key"] != "extra_clubs_8"]
        assert len(extras) == 2
        assert {row["rung"] for row in extras} == {5, 2}
        assert extras[0]["key"] != extras[1]["key"]
        db.commit()


def test_disabling_or_removing_one_duplicate_leaves_the_other() -> None:
    _reset_db(author_ladder=False)
    with SessionLocal() as db:
        update_bq_ladder(db, {"add": {"kind": "clubs", "threshold": 1, "rung": 4}})
        update_bq_ladder(db, {"add": {"kind": "clubs", "threshold": 1, "rung": 3}})
        meta = db.get(WorldMeta, 1)
        extras = [
            row
            for row in ladder_field_rows(meta.bq_ladder)
            if row["builtin"] is False and row["label"] == "1 club"
        ]
        assert len(extras) == 2
        first, second = extras
        # SIM-488: adding a lone custom row must not invent a premade pack.
        assert set(meta.bq_ladder) == {"_use_builtins", "_extra"}
        assert not meta.bq_ladder.get("_disabled")
        update_bq_ladder(db, {first["key"]: {"enabled": False}})
        meta = db.get(WorldMeta, 1)
        after_disable = {row["key"]: row for row in ladder_field_rows(meta.bq_ladder)}
        assert after_disable[first["key"]]["enabled"] is False
        assert after_disable[second["key"]]["enabled"] is True

        update_bq_ladder(db, {"remove": first["key"]})
        meta = db.get(WorldMeta, 1)
        remaining = [row for row in ladder_field_rows(meta.bq_ladder) if row["key"] == second["key"]]
        assert len(remaining) == 1
        assert remaining[0]["enabled"] is True
        assert remaining[0]["rung"] == second["rung"]
        db.commit()


def test_auto_adjust_uses_enabled_duplicate_extra() -> None:
    _reset_db()
    with SessionLocal() as db:
        nation = _nation(db, name="Twin", abbreviation="TWN", baseball_quality=0)
        league = _league(db, name="Twin League", region="Ocean", abbr="TWL")
        _club(db, name="Twin Club", country="Twin", league_id=league.id, abbr="TWC")
        # Disable the fixture's clubs_1 so only the commissioner duplicate drives.
        update_bq_ladder(db, {"extra_clubs_1": {"enabled": False}})
        update_bq_ladder(db, {"add": {"kind": "clubs", "threshold": 1, "rung": 4}})
        db.commit()

        summary = run_bq_auto_adjust(db, as_of_season=2005)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 1
        changed = next(row for row in summary["changed"] if row["name"] == "Twin")
        assert changed["eligible"] == 4