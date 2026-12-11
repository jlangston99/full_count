"""SIM-391: Super Test GAC recipe matrix + forced chronological backfill."""

from __future__ import annotations

from sqlalchemy import select

from backend.berth_recipes import RECIPE_KINDS
from backend.database import SessionLocal
from backend.models import QualifierSpot, Tournament, WorldMeta
from backend.seed import seed_database
from backend.super_test_gac import (
    ABBR_EARLY_CUP,
    ABBR_LATE_CUP,
    ABBR_POOL_CUP,
    ABBR_TABLE_LEAGUE,
    apply_super_test_gac_matrix,
    authored_recipe_kinds_toward_gac,
    missing_recipe_kinds_toward_gac,
    run_forced_backfill_scenario,
)


def test_super_test_gac_matrix_authors_every_recipe_kind() -> None:
    seed_database()
    db = SessionLocal()
    try:
        # Mark as Super Test so ensure_* path would also fire; apply directly with force.
        meta = db.get(WorldMeta, 1)
        if meta is None:
            meta = WorldMeta(id=1, name="Super Test Template", kind="template", source_template="super-test")
            db.add(meta)
        else:
            meta.name = "Super Test Template"
            meta.source_template = "super-test"
        db.flush()

        assert apply_super_test_gac_matrix(db) is True
        db.flush()
        # Second apply is idempotent.
        assert apply_super_test_gac_matrix(db) is False

        authored = authored_recipe_kinds_toward_gac(db)
        assert authored == set(RECIPE_KINDS), f"missing={missing_recipe_kinds_toward_gac(db)}"

        season = 2000
        for abbr in (ABBR_EARLY_CUP, ABBR_LATE_CUP, ABBR_POOL_CUP):
            row = db.scalar(
                select(Tournament).where(Tournament.abbreviation == abbr, Tournament.season == season)
            )
            assert row is not None, abbr

        table_spots = list(
            db.scalars(
                select(QualifierSpot).where(
                    QualifierSpot.source_tournament_id.is_(None),
                    QualifierSpot.qualifier_type.in_(("league_champion", "league_top_n")),
                )
            ).all()
        )
        assert any(
            (spot.target_series_key or "").lower() in {"abbr:gac", "gac"}
            or (spot.target_tournament_id is not None)
            for spot in table_spots
        )

        gac = db.scalar(select(Tournament).where(Tournament.type == "gac", Tournament.season == season))
        assert gac is not None
        stage = next((s for s in (gac.stages or []) if int(s.stage_number or 0) > 0), None)
        assert stage is not None
        assert int((stage.config or {}).get("team_count") or 0) >= 32
    finally:
        db.close()


def test_forced_backfill_scenario_marks_late_winner_backfilled() -> None:
    seed_database()
    db = SessionLocal()
    try:
        meta = db.get(WorldMeta, 1)
        if meta is None:
            db.add(WorldMeta(id=1, name="Super Test Template", kind="template", source_template="super-test"))
        else:
            meta.name = "Super Test Template"
            meta.source_template = "super-test"
        db.flush()

        result = run_forced_backfill_scenario(db)
        assert result["late_winner_backfilled"] is True
        assert result["late_winner_team_id"] == result["runner_up_team_id"]
        assert result["champion_team_id"] != result["late_winner_team_id"]

        # Early champion kept the berth as a normal fill.
        early_fills = {qtype: (fill, team_id) for qtype, fill, team_id in result["early_fill"]}
        assert early_fills["tournament_winner"][0] == "in"
        assert early_fills["tournament_winner"][1] == result["champion_team_id"]
    finally:
        db.close()


def test_table_league_abbreviation_present_after_matrix() -> None:
    seed_database()
    db = SessionLocal()
    try:
        apply_super_test_gac_matrix(db)
        from backend.models import League

        assert db.scalar(select(League).where(League.abbreviation == ABBR_TABLE_LEAGUE)) is not None
    finally:
        db.close()
