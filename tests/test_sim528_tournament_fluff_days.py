"""SIM-528: collapse empty Next Event ticks around tournament start/finish."""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import CurrentSeasonState, Game, Team, TournamentEntry, TournamentStage
from backend.seed import reset_database, seed_database
from backend.sim.calendar import advance_next_event, _bump_event_clock_if_progressed
from backend.sim.season_schedule import ensure_season_schedule


def _point_at_row(db, row, *, progress_day: int, clock: date) -> CurrentSeasonState:
    state = db.get(CurrentSeasonState, 1)
    assert state is not None
    rows = ensure_season_schedule(db, int(state.season), bind=False)
    for item in rows:
        if item.schedule_index < row.schedule_index:
            item.status = "complete"
        elif item.id == row.id:
            item.status = "in_progress"
        else:
            item.status = "pending"
    state.current_schedule_id = row.id
    state.current_phase = "event"
    state.phase_day = 1
    state.season_progress_day = progress_day
    state.current_date = clock
    db.commit()
    return state


def _four_team_cup(db, *, season: int = 2000, name: str = "Fluff Cup"):
    teams = list(db.scalars(select(Team).order_by(Team.id).limit(4)).all())
    assert len(teams) == 4
    tournament = create_tournament_from_payload(
        db,
        {
            "name": name,
            "abbreviation": "FLUFF",
            "type": "international",
            "team_source": "club",
            "season": season,
            "phase": "intl_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Bracket",
                    "format": "single_elim",
                    "config": {
                        "team_count": 4,
                        "seeded": True,
                        "default_games": 1,
                        "seeding": {"initial": "seed", "reseed_each_round": False},
                    },
                    "groups": [],
                    "advancement_rules": [],
                }
            ],
        },
    )
    stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
    assert stage is not None
    for seed, team in enumerate(teams, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=team.id,
                seed=seed,
                status="active",
            )
        )
    db.flush()
    return tournament


def test_bump_event_clock_skips_empty_completion_flags() -> None:
    state = CurrentSeasonState(
        id=1,
        season=2000,
        current_phase="event",
        phase_day=3,
        season_progress_day=10,
        current_date=date(2000, 1, 10),
    )
    assert (
        _bump_event_clock_if_progressed(
            state, games=0, round_complete=True, finished=True
        )
        is False
    )
    assert state.phase_day == 3
    assert state.season_progress_day == 10
    assert state.current_date == date(2000, 1, 10)
    assert _bump_event_clock_if_progressed(state, games=2) is True
    assert state.phase_day == 4
    assert state.season_progress_day == 11
    assert state.current_date == date(2000, 1, 11)


def test_cup_start_first_next_event_plays_games() -> None:
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        tournament = _four_team_cup(db)
        rows = ensure_season_schedule(db, 2000, bind=False)
        cup_row = next(row for row in rows if row.tournament_id == tournament.id)
        state = _point_at_row(db, cup_row, progress_day=5, clock=date(2000, 1, 5))
        before_date = state.current_date
        before_progress = int(state.season_progress_day)

        payload = advance_next_event(db, bulk=False)
        db.commit()
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        games = int((payload.get("details") or {}).get("games") or payload.get("games") or 0)
        assert games > 0
        assert int(state.season_progress_day) == before_progress + 1
        assert (state.current_date - before_date).days == 1
        finals = db.scalar(
            select(func.count()).select_from(Game).where(
                Game.tournament_id == tournament.id,
                Game.status == "final",
            )
        )
        assert int(finals or 0) == games
    finally:
        db.close()
        reset_database()


def test_cup_finish_handoff_does_not_burn_extra_calendar_day() -> None:
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        tournament = _four_team_cup(db)
        tournament.status = "complete"
        rows = ensure_season_schedule(db, 2000, bind=False)
        cup_row = next(row for row in rows if row.tournament_id == tournament.id)
        next_row = next(row for row in rows if row.schedule_index > cup_row.schedule_index)
        state = _point_at_row(db, cup_row, progress_day=20, clock=date(2000, 1, 20))
        clock_before = state.current_date
        progress_before = int(state.season_progress_day)

        handoff = advance_next_event(db, bulk=False)
        db.commit()
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        assert state.current_schedule_id == next_row.id
        assert handoff.get("schedule_kind") == next_row.kind
        assert "Next:" in str(handoff.get("message") or "")
        # Necessary transition bumps Day once; no padded empty calendar day.
        assert int(state.season_progress_day) == progress_before + 1
        assert state.current_date == clock_before
    finally:
        db.close()
        reset_database()
