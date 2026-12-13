"""SIM-45: offseason preview + confirm gate for promo/rel and BQ."""

from __future__ import annotations

from fastapi.testclient import TestClient

from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import CurrentSeasonState, Nation, Team
from backend.seed import reset_database
from backend.sim.calendar import advance_days, advance_next_event, confirm_offseason, preview_offseason_report
from backend.sim.relegation import process_season_end


client = TestClient(app)


def setup_module() -> None:
    reset_database()


def test_next_event_pauses_for_offseason_report_without_writes() -> None:
    reset_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        assert state.current_phase == "offseason"
        quality_before = {nation.id: nation.baseball_quality for nation in db.scalars(select(Nation)).all()}
        leagues_before = {team.id: team.league_id for team in db.scalars(select(Team)).all() if team.league_id}

        payload = advance_next_event(db)
        db.commit()
        db.refresh(state)

        assert payload["needs_confirm"] is True
        assert payload["checkpoint"] == "offseason_confirm"
        assert state.current_phase == "offseason"
        assert state.offseason_applied_season is None
        quality_after = {nation.id: nation.baseball_quality for nation in db.scalars(select(Nation)).all()}
        leagues_after = {team.id: team.league_id for team in db.scalars(select(Team)).all() if team.league_id}
        assert quality_after == quality_before
        assert leagues_after == leagues_before
    finally:
        db.close()


def test_confirm_applies_then_advances_and_is_idempotent() -> None:
    reset_database()
    db = SessionLocal()
    try:
        preview = preview_offseason_report(db)
        applied = confirm_offseason(db)
        db.commit()
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        assert state.current_phase != "offseason"
        assert state.current_schedule_id is not None
        assert state.offseason_applied_season == state.season
        assert applied["needs_confirm"] is False
        assert "development" in applied
        fa = applied.get("free_agency") or {}
        assert "signings" in fa
        assert isinstance(fa.get("signing_details"), list)
        assert len(fa["signing_details"]) == int(fa.get("signings") or 0)
        # Preview and apply should agree on which clubs/nations move.
        preview_teams = {(row["team"], row["movement"]) for row in preview["movement"].get("applied_moves") or []}
        applied_teams = {(row["team"], row["movement"]) for row in applied["movement"].get("applied_moves") or []}
        assert preview_teams == applied_teams
        preview_bq = {(row["nation_id"], row["from"], row["to"]) for row in preview["bq_auto_adjust"].get("changed") or []}
        applied_bq = {(row["nation_id"], row["from"], row["to"]) for row in applied["bq_auto_adjust"].get("changed") or []}
        assert preview_bq == applied_bq
    finally:
        db.close()


def test_bulk_advance_stops_at_offseason_report() -> None:
    reset_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        quality_before = {nation.id: nation.baseball_quality for nation in db.scalars(select(Nation)).all()}
        result = advance_days(db, 5)
        db.commit()
        db.refresh(state)
        assert state.current_phase == "offseason"
        assert result["steps_advanced"] == 1
        last_event = result.get("last_event") or {}
        assert last_event.get("needs_confirm") is True
        quality_after = {nation.id: nation.baseball_quality for nation in db.scalars(select(Nation)).all()}
        assert quality_after == quality_before
    finally:
        db.close()


def test_process_season_end_blocked_outside_offseason() -> None:
    reset_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = "league"
        db.commit()
    finally:
        db.close()

    response = client.post("/api/sim/process-season-end", json={"season": 2000})
    assert response.status_code == 409

    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        state.current_phase = "offseason"
        db.commit()
        dry = process_season_end(2000, db, dry_run=True)
        assert dry["dry_run"] is True
    finally:
        db.close()


def test_confirm_and_next_event_are_blocked_while_advance_lock_held() -> None:
    from backend.routers import sim as sim_router

    reset_database()
    assert sim_router._advance_lock.acquire(blocking=False)
    try:
        confirm = client.post("/api/sim/offseason-confirm")
        assert confirm.status_code == 409
        nxt = client.post("/api/sim/next-event")
        assert nxt.status_code == 409
    finally:
        sim_router._advance_lock.release()


def test_offseason_report_and_confirm_endpoints() -> None:
    reset_database()
    report = client.get("/api/sim/offseason-report")
    assert report.status_code == 200
    body = report.json()
    assert body["needs_confirm"] is True
    assert "no_team_moves" in body
    if body["no_team_moves"]:
        assert "No teams moved this offseason" in body["message"]
    confirm = client.post("/api/sim/offseason-confirm")
    assert confirm.status_code == 200
    body = confirm.json()
    assert isinstance(body.get("timing_ms"), dict)
    assert "total" in body["timing_ms"]
    assert "checkpoint" in body["timing_ms"]
    assert "apply" in body["timing_ms"]
    assert "commit" in body["timing_ms"]
    assert "season_end" in body["timing_ms"]
    assert "trades_fa" in body["timing_ms"]
    state = client.get("/api/season/state").json()
    assert state["current_phase"] != "offseason"
    assert state["offseason_pending"] is False
    assert state.get("current_schedule_id") is not None


def test_sim545_primed_fa_pool_matches_unprimed_selection() -> None:
    from backend.sim.free_agency import prime_free_agency_lookups, select_free_agent_for_hole

    reset_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        team = db.scalar(select(Team).where(Team.league_id.is_not(None)).order_by(Team.id))
        assert team is not None
        first = select_free_agent_for_hole(db, team, "SP", int(state.season))
        prime_free_agency_lookups(db, int(state.season))
        second = select_free_agent_for_hole(db, team, "SP", int(state.season))
        if first is None:
            assert second is None
        else:
            assert second is not None
            assert first[0].id == second[0].id
            assert first[1].utility == second[1].utility
    finally:
        db.close()


def test_preview_states_when_no_teams_move() -> None:
    reset_database()
    db = SessionLocal()
    try:
        preview = preview_offseason_report(db)
        assert preview["needs_confirm"] is True
        assert isinstance(preview["no_team_moves"], bool)
        assert isinstance(preview["no_bq_moves"], bool)
        if preview["no_team_moves"]:
            assert preview["promotions"] == []
            assert preview["relegations"] == []
            assert "No teams moved this offseason" in preview["message"]
    finally:
        db.close()
