"""SIM-320: the year follows an editable schedule, not phase buckets."""

from __future__ import annotations

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import CurrentSeasonState, SeasonSchedule, Tournament
from backend.sim.calendar import advance_next_event
from backend.sim.season_schedule import (
    ensure_season_schedule,
    following_open_row,
    move_schedule_row,
    schedule_rows,
)
from backend.wbl import FAMILY_KEY


SEASON = 2099


def _wipe(db) -> None:
    for row in db.scalars(select(SeasonSchedule).where(SeasonSchedule.season == SEASON)).all():
        db.delete(row)
    for tournament in db.scalars(select(Tournament).where(Tournament.season == SEASON)).all():
        db.delete(tournament)
    db.flush()


def _add(db, name: str, phase: str, **extra) -> Tournament:
    tournament = Tournament(
        name=name,
        type=extra.pop("type", "international"),
        team_source=extra.pop("team_source", "national"),
        season=SEASON,
        phase=phase,
        status=extra.pop("status", "upcoming"),
        **extra,
    )
    db.add(tournament)
    db.flush()
    return tournament


def test_migrate_order_matches_phase_then_id_and_collapses_big_xii() -> None:
    db = SessionLocal()
    try:
        _wipe(db)
        cup_a = _add(db, "Cup A", "intl_phase_i")
        wbl_late = _add(db, "Big XII Tables 2", "intl_phase_i", family_key=FAMILY_KEY, family_tier=2)
        wbl_early = _add(db, "Big XII Tables 1", "intl_phase_i", family_key=FAMILY_KEY, family_tier=1)
        cup_b = _add(db, "Cup B", "preseason_phase_iii", type="league_cup")
        _add(db, "League Playoffs", "postseason_i", type="postseason_i", team_source="club")
        _add(db, "Global Assembly of Champions", "postseason_ii", type="gac")
        # ids: cup_a, wbl_late, wbl_early, cup_b. Phase order still puts both WBL
        # conferences in intl, collapsed to one row at the first of those ids.
        assert wbl_late.id < wbl_early.id

        rows = ensure_season_schedule(db, SEASON)
        kinds = [row.kind for row in rows]
        assert kinds[0] == "offseason"
        assert kinds[-3:] == ["league", "playoffs", "gac"]
        family_rows = [row for row in rows if row.kind == "family"]
        assert len(family_rows) == 1
        assert family_rows[0].family_key == FAMILY_KEY
        tournament_rows = [row for row in rows if row.kind == "tournament"]
        assert [row.tournament_id for row in tournament_rows] == [cup_a.id, cup_b.id]
        family_index = next(index for index, row in enumerate(rows) if row.kind == "family")
        cup_a_index = next(index for index, row in enumerate(rows) if row.tournament_id == cup_a.id)
        cup_b_index = next(index for index, row in enumerate(rows) if row.tournament_id == cup_b.id)
        assert cup_a_index < family_index < cup_b_index
        assert not any(row.tournament_id == wbl_early.id or row.tournament_id == wbl_late.id for row in rows)
    finally:
        db.rollback()
        db.close()


def _state(db):
    state = db.get(CurrentSeasonState, 1)
    if state is None:
        state = CurrentSeasonState(id=1, season=SEASON, current_phase="offseason", phase_day=1)
        db.add(state)
        db.flush()
    return state


def test_completing_one_event_starts_the_next() -> None:
    db = SessionLocal()
    state = _state(db)
    try:
        _wipe(db)
        first = _add(db, "Opening Cup", "intl_phase_ii")
        second = _add(db, "Next Cup", "preseason_phase_i", type="league_cup")
        rows = ensure_season_schedule(db, SEASON)
        opening = next(row for row in rows if row.tournament_id == first.id)
        nxt = next(row for row in rows if row.tournament_id == second.id)
        for row in rows:
            row.status = "complete" if row.schedule_index < opening.schedule_index else "pending"
        opening.status = "in_progress"
        first.status = "complete"
        state.season = SEASON
        state.current_phase = "event"
        state.current_schedule_id = opening.id
        db.flush()

        advance_next_event(db)
        db.refresh(state)
        assert state.current_schedule_id == nxt.id
        assert state.season == SEASON
        current = db.get(SeasonSchedule, state.current_schedule_id)
        assert current is not None
        assert current.tournament_id == second.id
        assert current.status == "in_progress"
        assert db.get(SeasonSchedule, opening.id).status == "complete"
    finally:
        db.rollback()
        db.close()


def test_reorder_when_negative_indexes_are_already_taken() -> None:
    """Parking on -1 collides once a previous reorder left that index behind."""
    db = SessionLocal()
    try:
        _wipe(db)
        _add(db, "Cup A", "intl_phase_i")
        _add(db, "Cup B", "intl_phase_ii")
        rows = ensure_season_schedule(db, SEASON)
        assert len(rows) >= 2
        rows[1].schedule_index = -1
        db.flush()
        move_schedule_row(db, SEASON, rows[-1].id, "up")
        refreshed = schedule_rows(db, SEASON)
        assert [row.schedule_index for row in refreshed] == list(range(len(refreshed)))
    finally:
        db.rollback()
        db.close()


def test_reorder_changes_the_next_event() -> None:
    db = SessionLocal()
    state = _state(db)
    try:
        _wipe(db)
        first = _add(db, "Current Cup", "intl_phase_i", status="in_progress")
        later = _add(db, "Later Cup", "intl_phase_ii")
        sooner = _add(db, "Sooner Cup", "preseason_phase_i", type="league_cup")
        rows = ensure_season_schedule(db, SEASON)
        current_row = next(row for row in rows if row.tournament_id == first.id)
        later_row = next(row for row in rows if row.tournament_id == later.id)
        sooner_row = next(row for row in rows if row.tournament_id == sooner.id)
        for row in rows:
            row.status = "complete" if row.schedule_index < current_row.schedule_index else "pending"
        current_row.status = "in_progress"
        state.season = SEASON
        state.current_phase = "event"
        state.current_schedule_id = current_row.id
        db.flush()

        assert following_open_row(db, current_row).id == later_row.id
        # Later Cup sits above Sooner Cup. Move Sooner up until it is next.
        guard = 0
        while following_open_row(db, db.get(SeasonSchedule, current_row.id)).id != sooner_row.id:
            move_schedule_row(db, SEASON, sooner_row.id, "up")
            guard += 1
            assert guard < 12
        db.refresh(state)
        assert state.current_schedule_id == current_row.id
        assert following_open_row(db, db.get(SeasonSchedule, current_row.id)).tournament_id == sooner.id

        first.status = "complete"
        advance_next_event(db)
        db.refresh(state)
        started = db.get(SeasonSchedule, state.current_schedule_id)
        assert started is not None
        assert started.tournament_id == sooner.id
        assert started.status == "in_progress"
    finally:
        db.rollback()
        db.close()
