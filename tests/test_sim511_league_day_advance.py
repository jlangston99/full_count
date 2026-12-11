"""SIM-511: league Next Event advances one day; cup→league does not snap the clock."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select

from backend.database import SessionLocal
from backend.models import CurrentSeasonState, Game
from backend.seed import reset_database, seed_database
from backend.sim.calendar import advance_next_event, simulate_next_day
from backend.sim.schedule import align_regular_season_dates_to_clock
from backend.sim.season_schedule import ensure_season_schedule


def _point_at_league(db, *, progress_day: int, clock: date) -> CurrentSeasonState:
    state = db.get(CurrentSeasonState, 1)
    assert state is not None
    rows = ensure_season_schedule(db, int(state.season), bind=False)
    league_row = next(row for row in rows if row.kind == "league")
    for row in rows:
        if row.schedule_index < league_row.schedule_index:
            row.status = "complete"
        elif row.id == league_row.id:
            row.status = "in_progress"
        else:
            row.status = "pending"
    state.current_schedule_id = league_row.id
    state.current_phase = "league"
    state.phase_day = 1
    state.season_progress_day = progress_day
    state.current_date = clock
    db.commit()
    return state


def test_align_shifts_jan1_slate_onto_post_cup_clock() -> None:
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        season = 2000
        before_min = db.scalar(
            select(func.min(Game.date)).where(Game.season == season, Game.game_type == "regular")
        )
        assert before_min == date(2000, 1, 1)
        clock = date(2000, 2, 10)
        delta = align_regular_season_dates_to_clock(db, season, clock)
        db.commit()
        assert delta == (clock - before_min).days
        after_min = db.scalar(
            select(func.min(Game.date)).where(
                Game.season == season,
                Game.game_type == "regular",
                Game.status == "scheduled",
            )
        )
        assert after_min == clock
    finally:
        db.close()
        reset_database()


def test_interactive_league_next_event_advances_one_day() -> None:
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        state = _point_at_league(db, progress_day=40, clock=date(2000, 2, 10))
        # Leave the Jan-1 slate in place — simulate_next_day must align then +1.
        before_progress = int(state.season_progress_day)
        payload = simulate_next_day(db, bulk=False)
        db.commit()
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        assert int(state.season_progress_day) == before_progress + 1
        assert payload["day"] == state.season_progress_day
        assert payload["display_day"] == f"Day {state.season_progress_day}, {state.season}"
        # Clock sits on the next packed day (ready for the following Next Event).
        assert state.current_date == date(2000, 2, 11)
        games_on_clock_day = db.scalar(
            select(func.count()).select_from(Game).where(
                Game.season == state.season,
                Game.game_type == "regular",
                Game.date == date(2000, 2, 10),
                Game.status == "final",
            )
        )
        assert int(games_on_clock_day or 0) > 0
    finally:
        db.close()
        reset_database()


def test_repeated_next_event_does_not_jump_multiple_days() -> None:
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        _point_at_league(db, progress_day=10, clock=date(2000, 1, 20))
        days = []
        dates = []
        for _ in range(5):
            payload = advance_next_event(db, bulk=False)
            db.commit()
            state = db.get(CurrentSeasonState, 1)
            assert state is not None
            days.append(int(payload["day"]))
            dates.append(state.current_date)
        # Each click: progress +1 and calendar +1 — no multi-day snaps.
        assert days == [days[0] + i for i in range(5)]
        assert dates == [dates[0] + timedelta(days=i) for i in range(5)]
        assert days[0] == 11
    finally:
        db.close()
        reset_database()
