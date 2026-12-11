"""SIM-282: tournament end_stage bulk sim survives via checkpointed advances."""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import (
    CurrentSeasonState,
    Game,
    SimulationJob,
    Team,
    Tournament,
    TournamentGame,
    TournamentStage,
)
from backend.seed import reset_database
from backend.sim import jobs as jobs_mod
from backend.sim.calendar import (
    advance_to_season_milestone,
    build_milestone_checkpoint_plan,
    estimate_milestone_bulk_work,
)
from backend.sim.jobs import create_simulation_job, run_simulation_job
from backend.sim.tournament_engine import initialize_stage
from backend.team_scope import club_team_clause


def test_build_end_stage_checkpoint_plan_uses_per_round_checkpoints() -> None:
    reset_database()
    db = SessionLocal()
    try:
        plan = build_milestone_checkpoint_plan(db, "end_stage")
    finally:
        db.close()
    assert plan["checkpoint_every"] == 1
    assert plan["repair_brackets"] is True
    assert plan["should_stop"] is not None
    # Fresh seed starts in league phase, so there may be no active tournament stage yet.
    assert plan["max_steps"] >= 0


def test_end_year_and_schedule_milestones_build_calendar_stop_plans() -> None:
    reset_database()
    db = SessionLocal()
    try:
        from backend.sim.season_schedule import ensure_season_schedule

        state = db.get(CurrentSeasonState, 1)
        rows = ensure_season_schedule(db, int(state.season), bind=True)
        current_index = int(state.current_schedule_id or -1)
        current_row = next((row for row in rows if row.id == current_index), None)
        current_index = int(current_row.schedule_index) if current_row is not None else -1
        future_rows = [
            row for row in rows
            if row.kind != "offseason"
            and int(row.schedule_index) > current_index
        ]
        if not future_rows:
            return
        target = future_rows[0]

        schedule_plan = build_milestone_checkpoint_plan(db, f"schedule:{target.id}")
        assert schedule_plan["target_schedule_id"] == target.id
        assert schedule_plan["should_stop"] is not None

        end_year_plan = build_milestone_checkpoint_plan(db, "end_year")
        assert end_year_plan["target_schedule_id"] is not None
        assert end_year_plan["should_stop"] is not None
    finally:
        db.close()


def test_tournament_milestone_job_uses_checkpoints(monkeypatch) -> None:
    """Tournament milestones must checkpoint instead of one silent advance_to_season_milestone call."""
    reset_database()
    advances = {"n": 0}
    commits = {"n": 0}
    milestone_calls = {"n": 0}

    def fake_advance(db, bulk=True):  # noqa: ARG001
        advances["n"] += 1
        return {
            "phase": "intl_phase_i",
            "event_type": "tournament_round",
            "headline": f"Round {advances['n']}",
            "message": f"Round {advances['n']}",
        }

    def fake_commit(db, *, recalculate_records=False, repair_brackets=False):  # noqa: ARG001
        commits["n"] += 1
        db.commit()

    def fake_should_stop(db):  # noqa: ARG001
        return advances["n"] >= 3

    def fake_plan(db, milestone):  # noqa: ARG001
        return {
            "max_steps": 10,
            "should_stop": fake_should_stop,
            "repair_brackets": True,
            "checkpoint_every": 1,
            "progress_total": 3,
            "warning": None,
            "bound_stage_id": 1,
        }

    def fake_advance_milestone(db, milestone, rng=None, **kwargs):  # noqa: ARG001
        milestone_calls["n"] += 1
        return {"milestone": milestone, "steps_advanced": advances["n"]}

    monkeypatch.setattr(jobs_mod, "advance_next_event", fake_advance)
    monkeypatch.setattr(jobs_mod, "commit_simulation", fake_commit)
    monkeypatch.setattr(jobs_mod, "build_milestone_checkpoint_plan", fake_plan)
    monkeypatch.setattr(jobs_mod, "advance_to_season_milestone", fake_advance_milestone)

    db = SessionLocal()
    try:
        job = create_simulation_job(db, "milestone", {"milestone": "end_stage"})
        job_id = job.id
    finally:
        db.close()

    run_simulation_job(job_id)

    assert advances["n"] == 3
    assert commits["n"] >= 3
    assert milestone_calls["n"] == 0


def test_estimate_milestone_bulk_work_warns_on_large_pool() -> None:
    reset_database()
    db = SessionLocal()
    try:
        work = estimate_milestone_bulk_work(db, "end_stage")
    finally:
        db.close()
    assert work["milestone"] == "end_stage"
    assert "estimated_events" in work


def _stage_final_game_count(db, stage_id: int) -> int:
    tournament_games = list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage_id)))
    count = 0
    for row in tournament_games:
        game = db.get(Game, row.game_id)
        if game is not None and game.status == "final":
            count += 1
    return count


def _make_two_stage_active_cup(db):
    """4-team pool into a 2-team final, made the only active intl_phase_i tournament."""
    state = db.get(CurrentSeasonState, 1)
    assert state is not None
    teams = list(db.scalars(select(Team).where(club_team_clause()).order_by(Team.id).limit(4)).all())
    assert len(teams) == 4
    tournament = create_tournament_from_payload(
        db,
        {
            "name": "End Stage Stop Cup",
            "abbreviation": "ESSC",
            "type": "international",
            "team_source": "club",
            "season": state.season,
            "phase": "intl_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Pool",
                    "format": "pool_play",
                    "config": {
                        "games_per_pair": 1,
                        "groups": [{"name": "Pool A", "team_ids": [team.id for team in teams]}],
                    },
                    "groups": [{"name": "Pool A"}],
                    "advancement_rules": [{"qualifier_type": "top_n", "spots": 2, "to_stage": 2}],
                },
                {
                    "stage_number": 2,
                    "name": "Final",
                    "format": "single_elim",
                    "config": {"team_count": 2, "seeded": True, "default_games": 1},
                    "groups": [],
                    "advancement_rules": [],
                },
            ],
        },
    )
    for other in db.scalars(
        select(Tournament).where(
            Tournament.season == state.season,
            Tournament.phase == "intl_phase_i",
            Tournament.id != tournament.id,
        )
    ).all():
        other.status = "complete"
    stage1 = db.scalar(
        select(TournamentStage).where(
            TournamentStage.tournament_id == tournament.id,
            TournamentStage.stage_number == 1,
        )
    )
    stage2 = db.scalar(
        select(TournamentStage).where(
            TournamentStage.tournament_id == tournament.id,
            TournamentStage.stage_number == 2,
        )
    )
    assert stage1 is not None and stage2 is not None
    state.current_phase = "intl_phase_i"
    state.paused_for_review = False
    tournament.status = "in_progress"
    db.flush()
    initialize_stage(db, stage1.id)
    db.commit()
    return tournament, stage1, stage2


def test_end_stage_job_does_not_play_next_stage() -> None:
    """Bulk Sim to end of stage must not simulate the following knockout round."""
    reset_database()
    db = SessionLocal()
    try:
        _tournament, stage1, stage2 = _make_two_stage_active_cup(db)
        stage1_id = stage1.id
        stage2_id = stage2.id
        job = create_simulation_job(db, "milestone", {"milestone": "end_stage"})
        job_id = job.id
    finally:
        db.close()

    run_simulation_job(job_id)

    db = SessionLocal()
    try:
        stage1 = db.get(TournamentStage, stage1_id)
        stage2 = db.get(TournamentStage, stage2_id)
        job = db.get(SimulationJob, job_id)
        assert job is not None
        assert job.status == "completed"
        assert stage1 is not None and stage1.status == "complete"
        assert _stage_final_game_count(db, stage1_id) > 0
        assert _stage_final_game_count(db, stage2_id) == 0
        assert stage2 is not None
        assert stage2.status != "complete"
    finally:
        db.close()


def test_end_stage_leftover_bound_to_completed_stage_is_noop() -> None:
    """Leftover advance_to_season_milestone must not recapture the next stage."""
    reset_database()
    db = SessionLocal()
    try:
        _tournament, stage1, stage2 = _make_two_stage_active_cup(db)
        plan = build_milestone_checkpoint_plan(db, "end_stage")
        assert plan.get("bound_stage_id") == stage1.id
        events = jobs_mod._advance_events_with_checkpoints(
            db,
            create_simulation_job(db, "milestone", {"milestone": "end_stage"}).id,
            max_steps=plan["max_steps"],
            should_stop=plan["should_stop"],
            repair_brackets=True,
            checkpoint_every=1,
        )
        assert events
        assert stage1.status == "complete" or db.get(TournamentStage, stage1.id).status == "complete"
        leftover = advance_to_season_milestone(db, "end_stage", bound_stage_id=stage1.id)
        assert leftover["steps_advanced"] == 0
        assert _stage_final_game_count(db, stage2.id) == 0
        job = db.scalar(select(SimulationJob).order_by(SimulationJob.id.desc()))
        if job is not None and job.status in {"queued", "running"}:
            job.status = "completed"
            db.commit()
    finally:
        db.close()
