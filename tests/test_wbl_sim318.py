"""SIM-318: Big XII is off until the world flag is on."""

from __future__ import annotations

from sqlalchemy import func, select

from backend.database import SessionLocal
from backend.models import CurrentSeasonState, Tournament, WorldMeta
from backend.seed import prepare_new_season, seed_database
from backend.wbl import (
    FAMILY_KEY,
    apply_wbl_settings,
    ensure_wbl_ladder,
    reconcile_wbl_opt_in,
    sync_wbl_ladder,
    wbl_backfill_season,
    wbl_has_started,
)


def setup_module() -> None:
    seed_database(force=True)


def _count(db) -> int:
    return int(db.scalar(select(func.count(Tournament.id)).where(Tournament.family_key == FAMILY_KEY)) or 0)


def _meta(db, enabled: bool | None) -> WorldMeta:
    meta = db.get(WorldMeta, 1)
    if meta is None:
        meta = WorldMeta(id=1, name="SIM-318", kind="save", wbl_enabled=enabled)
        db.add(meta)
    else:
        meta.wbl_enabled = enabled
    db.flush()
    return meta


def test_new_world_has_no_ladder_until_the_flag_is_on() -> None:
    db = SessionLocal()
    try:
        assert wbl_has_started(db) is False
        assert _count(db) == 0
        _meta(db, False)
        assert reconcile_wbl_opt_in(db) is False
        assert ensure_wbl_ladder(db) is False
        assert sync_wbl_ladder(db) is False
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        prepare_new_season(db, int(state.season) + 1)
        assert _count(db) == 0
        assert wbl_has_started(db) is False
    finally:
        db.rollback()
        db.close()


def test_turning_the_flag_on_seats_the_next_eligible_season() -> None:
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = "offseason"
        db.flush()
        _meta(db, False)
        payload = apply_wbl_settings(db, enabled=True)
        season = int(state.season)
        assert payload["wbl_enabled"] is True
        assert payload["wbl_started"] is True
        assert payload["wbl_season"] == season
        assert payload["wbl_season"] == wbl_backfill_season(db)
        events = list(
            db.scalars(
                select(Tournament)
                .where(Tournament.family_key == FAMILY_KEY, Tournament.season == season)
                .order_by(Tournament.family_tier)
            ).all()
        )
        assert len(events) == 13
        assert [event.family_tier for event in events] == list(range(1, 14))
        opening = events[0].entry_config or {}
        assert "groups" in opening
        assert opening.get("source") != "qualifiers"
        nation_ids = opening["groups"][0]["nation_ids"]
        assert len(nation_ids) == 12
    finally:
        db.rollback()
        db.close()


def test_turning_the_flag_on_after_international_phase_waits_until_next_year() -> None:
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = "league"
        db.flush()
        _meta(db, False)
        payload = apply_wbl_settings(db, enabled=True)
        this_year = int(state.season)
        assert payload["wbl_season"] == this_year + 1
        assert (
            db.scalar(
                select(func.count(Tournament.id)).where(
                    Tournament.family_key == FAMILY_KEY,
                    Tournament.season == this_year,
                )
            )
            or 0
        ) == 0
        assert (
            db.scalar(
                select(func.count(Tournament.id)).where(
                    Tournament.family_key == FAMILY_KEY,
                    Tournament.season == this_year + 1,
                )
            )
            or 0
        ) == 13
    finally:
        db.rollback()
        db.close()


def test_existing_wbl_events_stay_on_and_are_not_deleted() -> None:
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        meta = _meta(db, None)
        kept = Tournament(
            name="Big XII Tables I",
            abbreviation="WBL-KEEP",
            type="wbl",
            team_source="national",
            season=int(state.season),
            phase="intl_phase_i",
            status="in_progress",
            family_key=FAMILY_KEY,
            family_tier=1,
        )
        db.add(kept)
        db.flush()
        kept_id = int(kept.id)
        assert reconcile_wbl_opt_in(db) is True
        assert meta.wbl_enabled is True
        assert db.get(Tournament, kept_id) is not None
        ensure_wbl_ladder(db)
        assert db.get(Tournament, kept_id) is not None
        assert meta.wbl_enabled is True
    finally:
        db.rollback()
        db.close()


def test_repair_does_not_recreate_the_ladder_while_off() -> None:
    db = SessionLocal()
    try:
        _meta(db, False)
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        assert ensure_wbl_ladder(db) is False
        assert sync_wbl_ladder(db) is False
        prepare_new_season(db, int(state.season) + 1)
        assert _count(db) == 0

        payload = apply_wbl_settings(db, enabled=True)
        seated = int(payload["wbl_season"])
        ids = [
            int(tournament_id)
            for tournament_id in db.scalars(
                select(Tournament.id).where(Tournament.family_key == FAMILY_KEY, Tournament.season == seated)
            ).all()
        ]
        assert len(ids) == 13
        apply_wbl_settings(db, enabled=False)
        for tournament_id in ids:
            assert db.get(Tournament, tournament_id) is not None
        state.current_phase = "league"
        db.flush()
        assert ensure_wbl_ladder(db) is False
        assert sync_wbl_ladder(db) is False
        assert (
            db.scalar(
                select(func.count(Tournament.id)).where(
                    Tournament.family_key == FAMILY_KEY,
                    Tournament.season == int(state.season) + 1,
                )
            )
            or 0
        ) == 0
    finally:
        db.rollback()
        db.close()
