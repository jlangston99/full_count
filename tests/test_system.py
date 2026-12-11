"""FILE GUIDE
This file checks the whole game at a high level: database seeding, simulating
games, calendar and season rollover, API endpoints, playoffs, tournaments,
standings markers, and bulk simulation. These are broad smoke tests for core features.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.serial

from backend.database import SessionLocal, engine
from backend.logo_utils import resolve_logo_path
from backend.main import app
from backend.models import BoxScoreLinePlayer, CurrentSeasonState, Game, GameLog, League, LeagueDivision, Player, QualifierSpot, RelegationRule, SeasonCalendar, SimulationResult, Team, TeamSeasonHistory, Tournament, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import reset_database, seed_database
from backend.sim.league_calendar import compute_league_phase_end_day
from backend.sim.calendar import (
    _build_season_calendar_spans,
    _is_at_current_phase_end,
    _milestone_target_global,
    _state_global_day,
    advance_next_event,
)
from backend.sim.engine import simulate_game
from backend.sim.postseason_entries import assemble_postseason_entries, resolve_entry_config_teams
from backend.standings_advancement import compute_advancement_markers
from backend.sim.tournament_engine import (
    _bracket_round_complete,
    _round_series_length,
    assemble_gac_tournament,
    initialize_stage,
    simulate_bracket_round,
)
from sqlalchemy import select, text


def _clean_orphan_tournament_stages() -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM tournament_stages WHERE tournament_id NOT IN (SELECT id FROM tournaments)"
            )
        )


# ---------------------------------------------------------------------------
# Database seed and world setup
# ---------------------------------------------------------------------------

def test_seed_and_reset_start_in_offseason_day_one() -> None:
    """Fresh seed and reset should start season 2000 on offseason day 1."""
    reset_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        assert state.season == 2000
        assert state.current_phase == "offseason"
        assert state.phase_day == 1

        offseason = db.scalar(
            select(SeasonCalendar).where(
                SeasonCalendar.season == 2000,
                SeasonCalendar.phase == "offseason",
            )
        )
        league = db.scalar(
            select(SeasonCalendar).where(
                SeasonCalendar.season == 2000,
                SeasonCalendar.phase == "league",
            )
        )
        # Plain: verify expected outcome
        assert offseason is not None
        assert league is not None
        assert offseason.status == "in_progress"
        assert league.status == "pending"
    finally:
        db.close()

    seed_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        assert state.current_phase == "offseason"
        assert state.phase_day == 1
    finally:
        db.close()


def test_seed_database_creates_expected_world() -> None:
    """Seeding should create eight leagues, eighty teams, players, games, and many logos."""
    seed_database()
    db = SessionLocal()
    try:
        # Plain: verify expected outcome
        assert db.query(League).count() == 8
        assert db.query(Team).count() == 80
        assert db.query(Player).count() == 1440
        assert db.query(Game).count() > 0
        teams_with_logos = db.query(Team).filter(Team.logo_path.isnot(None)).count()
        # Plain: verify expected outcome
        assert teams_with_logos >= 30
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Game simulation and static assets
# ---------------------------------------------------------------------------

def test_simulate_game_persists_logs_and_box_scores() -> None:
    """Simulating a game should save play-by-play logs and box score lines."""
    seed_database()
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.status == "scheduled").first()
        if game is None:
            game = db.query(Game).first()
            # Plain: verify expected outcome
            assert game is not None
            game.status = "scheduled"
            game.home_score = 0
            game.away_score = 0
            game.inning_scores = None
            db.commit()

        result = simulate_game(db, game.id)
        db.commit()

        assert result["status"] == "final"
        assert db.query(GameLog).filter(GameLog.game_id == game.id).count() > 0
        assert db.query(BoxScoreLinePlayer).filter(BoxScoreLinePlayer.game_id == game.id).count() > 0
    finally:
        db.close()


def test_logo_resolution_and_static_files() -> None:
    """Team logos should resolve to real PNG files served by the static file route."""
    path, primary, secondary = resolve_logo_path("teams", "Tokyo", "Shoguns")
    # Plain: verify expected outcome
    assert path is not None
    assert path.endswith(".png")
    assert primary.startswith("#")
    assert secondary.startswith("#")

    client = TestClient(app)
    response = client.get(path)
    # Plain: verify expected outcome
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/")


def test_api_leagues_and_next_event() -> None:
    """Leagues API should return eight leagues; next-event sim should return a payload."""
    seed_database()
    client = TestClient(app)

    leagues = client.get("/api/leagues")
    # Plain: verify expected outcome
    assert leagues.status_code == 200
    assert len(leagues.json()) == 8

    next_event = client.post("/api/sim/next-event")
    # Plain: verify expected outcome
    assert next_event.status_code == 200
    payload = next_event.json()
    # Plain: verify expected outcome
    assert isinstance(payload, dict)
    assert payload


# ---------------------------------------------------------------------------
# Calendar, milestones, and season rollover
# ---------------------------------------------------------------------------

def test_calendar_state_and_ranges() -> None:
    """Calendar API should expose phase day ranges without raw calendar dates on rows."""
    reset_database()
    client = TestClient(app)

    state = client.get("/api/season/state")
    # Plain: verify expected outcome
    assert state.status_code == 200
    state_payload = state.json()
    # Plain: verify expected outcome
    assert state_payload["season"] == 2000
    assert state_payload["current_phase"] == "offseason"
    assert state_payload["phase_day"] == 1
    assert state_payload["global_day"] == 1
    assert state_payload["game_number"] == 0

    calendar = client.get("/api/calendar/2000")
    # Plain: verify expected outcome
    assert calendar.status_code == 200
    rows = calendar.json()
    # Plain: verify expected outcome
    assert rows
    first = rows[0]
    # Plain: verify expected outcome
    assert "start_day" in first
    assert "end_day" in first
    assert "start_date" not in first
    assert "end_date" not in first


def test_season_rollover_advances_year_and_prepares_next_calendar() -> None:
    """Finishing postseason II should roll to the next year with a new calendar and games."""
    reset_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        state.current_phase = "postseason_ii"
        state.phase_day = 1
        for tournament in db.scalars(
            select(Tournament).where(
                Tournament.season == 2000,
                Tournament.phase == "postseason_ii",
            )
        ).all():
            tournament.status = "complete"
        db.commit()

        advance_next_event(db)
        db.commit()

        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        assert state.season == 2001
        assert state.current_phase == "offseason"
        assert state.current_date == date(2001, 1, 1)

        calendar_rows = db.scalars(select(SeasonCalendar).where(SeasonCalendar.season == 2001)).all()
        # Plain: verify expected outcome
        assert len(calendar_rows) == 11
        assert db.scalar(select(Game).where(Game.season == 2001).limit(1)) is not None
        assert (
            db.scalar(
                select(Tournament).where(
                    Tournament.season == 2001,
                    Tournament.type == "gac",
                )
            )
            is not None
        )
    finally:
        db.close()
        reset_database()


def test_reset_world_endpoint_reseeds_database() -> None:
    """Reset-world API should restore season 2000 offseason day 1."""
    seed_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        state.phase_day = 5
        db.commit()
    finally:
        db.close()

    client = TestClient(app)
    response = client.post("/api/sim/reset-world")
    # Plain: verify expected outcome
    assert response.status_code == 200
    assert response.json()["success"] is True

    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        assert state.phase_day == 1
        assert state.season == 2000
        assert state.current_phase == "offseason"
    finally:
        db.close()


def test_sim_advance_days_endpoint() -> None:
    """Advance-days API should step the calendar and simulate games."""
    # Force a clean world: bare seed_database() is a repair no-op when already
    # seeded, so leftover phase/day from earlier tests can flake this assertion.
    reset_database()
    client = TestClient(app)

    start = client.get("/api/season/state").json()
    # Plain: verify expected outcome
    assert start["current_phase"] == "offseason"
    assert start["phase_day"] == 1

    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        state.current_phase = "league"
        state.phase_day = 1
        db.commit()
    finally:
        db.close()

    # sync=True is belt-and-suspenders with OOTP_SIM_SYNC=1 from conftest.
    response = client.post("/api/sim/advance-days", json={"days": 3, "sync": True})
    # Plain: verify expected outcome
    assert response.status_code == 200
    payload = response.json()
    # Plain: verify expected outcome
    assert payload["steps_advanced"] == 3
    assert payload["steps_requested"] == 3
    assert payload["phase"] == "league"
    assert payload["phase_day"] == 4

    state = client.get("/api/season/state").json()
    # Plain: verify expected outcome
    assert state["phase_day"] == 4
    assert state["game_number"] > 0


def test_season_calendar_milestone_targets() -> None:
    """Milestone helpers should compute halfway, day-before-end, and end targets."""
    reset_database()
    db = SessionLocal()
    try:
        spans, total = _build_season_calendar_spans(db, 2000)
        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        assert total > 100
        assert _milestone_target_global("halfway", total) == (total + 1) // 2
        assert _milestone_target_global("day_before_end", total) == max(1, total - 1)
        assert _milestone_target_global("end", total) == total
        assert _state_global_day(state, spans) == 1
    finally:
        db.close()


def test_bulk_advance_stores_simulation_result() -> None:
    """Bulk advance should persist a simulation result record."""
    reset_database()
    client = TestClient(app)

    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        state.current_phase = "offseason"
        state.phase_day = 1
        db.commit()
    finally:
        db.close()

    response = client.post("/api/sim/advance-days", json={"days": 1})
    # Plain: verify expected outcome
    assert response.status_code == 200

    db = SessionLocal()
    try:
        latest = db.scalar(select(SimulationResult).order_by(SimulationResult.id.desc()))
        # Plain: verify expected outcome
        assert latest is not None
        assert latest.result_type == "bulk_advance"
        assert latest.payload["steps_advanced"] == 1
        assert latest.payload["phase"] is not None
    finally:
        db.close()


def test_is_at_current_phase_end_for_league() -> None:
    """League phase end should require final regular-season games on the last league day."""
    reset_database()
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        state.current_phase = "league"
        state.phase_day = 1
        db.commit()
        db.refresh(state)
        # Plain: verify expected outcome
        assert not _is_at_current_phase_end(db, state)

        league_end_day = compute_league_phase_end_day(db, 2000)
        state.phase_day = league_end_day
        for game in db.query(Game).filter(Game.season == 2000, Game.game_type == "regular").all():
            game.status = "final"
        db.commit()
        db.refresh(state)
        # Plain: verify expected outcome
        assert _is_at_current_phase_end(db, state)
    finally:
        db.close()


def test_league_phase_end_ignores_stale_calendar_row() -> None:
    """League end day should follow computed schedule, not a stale calendar row."""
    reset_database()
    db = SessionLocal()
    try:
        row = db.scalar(
            select(SeasonCalendar).where(
                SeasonCalendar.season == 2000,
                SeasonCalendar.phase == "league",
            )
        )
        # Plain: verify expected outcome
        assert row is not None
        row.end_day = 1
        db.commit()

        expected = compute_league_phase_end_day(db, 2000)
        # Plain: verify expected outcome
        assert expected > 1

        spans, _ = _build_season_calendar_spans(db, 2000)
        league_span = next(span for span in spans if span["phase"] == "league")
        # Plain: verify expected outcome
        assert league_span["end_day"] == expected

        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        state.current_phase = "league"
        state.phase_day = 1
        db.commit()
        db.refresh(state)
        # Plain: verify expected outcome
        assert not _is_at_current_phase_end(db, state)
    finally:
        db.close()


def test_sim_to_season_milestone_end_stops_at_league_boundary() -> None:
    """Sim to season end at league boundary should not advance into postseason."""
    reset_database()
    client = TestClient(app)

    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        league_end_day = compute_league_phase_end_day(db, 2000)
        state.current_phase = "league"
        state.phase_day = league_end_day
        for game in db.query(Game).filter(Game.season == 2000, Game.game_type == "regular").all():
            game.status = "final"
        db.commit()
    finally:
        db.close()

    response = client.post("/api/sim/to-season-milestone", json={"milestone": "end"})
    # Plain: verify expected outcome
    assert response.status_code == 200
    payload = response.json()
    # Plain: verify expected outcome
    assert payload["phase"] == "league"
    assert payload["season"] == 2000
    assert payload["phase_day"] == league_end_day
    assert payload["steps_advanced"] == 0

    repeat = client.post("/api/sim/to-season-milestone", json={"milestone": "end"})
    # Plain: verify expected outcome
    assert repeat.status_code == 200
    assert repeat.json()["steps_advanced"] == 0


def test_sim_to_season_milestone_end_completes_league_without_postseason() -> None:
    """Sim to end from league day 1 should finish the league phase."""
    reset_database()
    client = TestClient(app)

    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        league_end_day = compute_league_phase_end_day(db, 2000)
        state.current_phase = "league"
        state.phase_day = 1
        db.commit()
    finally:
        db.close()

    response = client.post("/api/sim/to-season-milestone", json={"milestone": "end"})
    # Plain: verify expected outcome
    assert response.status_code == 200
    payload = response.json()
    # Plain: verify expected outcome
    assert payload["phase"] == "league"
    assert payload["season"] == 2000
    assert payload["phase_day"] >= league_end_day
    assert payload["steps_advanced"] > 0


def test_sim_to_season_milestone_halfway() -> None:
    """Sim to halfway milestone should advance to the midpoint of the season calendar."""
    reset_database()
    client = TestClient(app)

    db = SessionLocal()
    try:
        spans, total = _build_season_calendar_spans(db, 2000)
        state = db.get(CurrentSeasonState, 1)
        # Plain: verify expected outcome
        assert state is not None
        state.current_phase = "league"
        state.phase_day = 1
        target_global = _milestone_target_global("halfway", total)
        db.commit()
    finally:
        db.close()

    response = client.post("/api/sim/to-season-milestone", json={"milestone": "halfway"})
    # Plain: verify expected outcome
    assert response.status_code == 200
    payload = response.json()
    # Plain: verify expected outcome
    assert payload["milestone"] == "halfway"
    assert payload["steps_advanced"] > 0
    assert payload["target_global_day"] == target_global

    repeat = client.post("/api/sim/to-season-milestone", json={"milestone": "halfway"})
    # Plain: verify expected outcome
    assert repeat.status_code == 200
    assert repeat.json()["steps_advanced"] == 0


def test_sim_next_day_uses_calendar_step() -> None:
    """Next-day sim should follow the calendar into the next phase."""
    reset_database()
    client = TestClient(app)

    response = client.post("/api/sim/next-day")
    # Plain: verify expected outcome
    assert response.status_code == 200
    payload = response.json()
    # Plain: verify expected outcome
    assert payload["phase"] == "offseason"

    state = client.get("/api/season/state").json()
    # Plain: verify expected outcome
    assert state["current_phase"] == "intl_phase_i"
    assert state["phase_day"] == 1


def test_league_standings_qualifier_zones() -> None:
    """Standings should expose qualification zones for playoff, top_n, and wildcard rules."""
    seed_database()
    db = SessionLocal()
    try:
        esl = db.scalar(select(League).where(League.abbreviation == "ESL"))
        # Plain: verify expected outcome
        assert esl is not None
        east_division = db.scalar(
            select(LeagueDivision).where(
                LeagueDivision.league_id == esl.id,
                LeagueDivision.name == "East",
            )
        )
        # Plain: verify expected outcome
        assert east_division is not None
        db.add_all(
            [
                RelegationRule(
                    from_league_id=esl.id,
                    from_division_id=east_division.id,
                    to_league_id=esl.id,
                    rule_type="playoff",
                    spots=1,
                ),
                RelegationRule(
                    from_league_id=esl.id,
                    from_division_id=east_division.id,
                    to_league_id=esl.id,
                    rule_type="top_n",
                    spots=1,
                ),
                RelegationRule(
                    from_league_id=esl.id,
                    to_league_id=esl.id,
                    rule_type="wildcard",
                    spots=2,
                ),
            ]
        )
        db.commit()
        esl_id = esl.id
    finally:
        db.close()

    client = TestClient(app)

    rules = client.get(f"/api/leagues/{esl_id}/relegation-rules")
    # Plain: verify expected outcome
    assert rules.status_code == 200
    rule_types = {rule["rule_type"] for rule in rules.json()}
    # Plain: verify expected outcome
    assert "playoff" in rule_types
    assert "wildcard" in rule_types
    assert "top_n" in rule_types

    standings = client.get(f"/api/leagues/{esl_id}/standings")
    # Plain: verify expected outcome
    assert standings.status_code == 200
    rows = standings.json()
    # Plain: verify expected outcome
    assert rows
    assert all("qualifications" in row for row in rows)
    assert all("qualifier_zones" in row for row in rows)

    east_rows = [row for row in rows if row["division_name"] == "East"]
    leader = east_rows[0]
    # Plain: verify expected outcome
    assert leader["division_standing"] == 1
    assert any(item["rule_type"] == "playoff" for item in leader["qualifications"])
    assert any(item["rule_type"] == "top_n" for item in leader["qualifications"])


def test_league_standings_advancement_markers() -> None:
    """Standings should show x for clinched playoff teams and wc for wildcard positions."""
    seed_database()
    db = SessionLocal()
    try:
        esl = db.scalar(select(League).where(League.abbreviation == "ESL"))
        # Plain: verify expected outcome
        assert esl is not None
        east_division = db.scalar(
            select(LeagueDivision).where(
                LeagueDivision.league_id == esl.id,
                LeagueDivision.name == "East",
            )
        )
        west_division = db.scalar(
            select(LeagueDivision).where(
                LeagueDivision.league_id == esl.id,
                LeagueDivision.name == "West",
            )
        )
        # Plain: verify expected outcome
        assert east_division is not None and west_division is not None

        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == esl.id,
                Tournament.type == "postseason_i",
                Tournament.season == 2000,
            )
        )
        # Plain: verify expected outcome
        assert tournament is not None
        assert tournament.entry_config

        teams = list(db.scalars(select(Team).where(Team.league_id == esl.id).order_by(Team.id)).all())
        team_by_nick = {team.nick_name: team for team in teams}

        for team in teams:
            team.wins, team.losses = 50, 112
        team_by_nick["Bears"].wins, team_by_nick["Bears"].losses = 100, 62
        team_by_nick["Rippers"].wins, team_by_nick["Rippers"].losses = 98, 64
        team_by_nick["Leafs"].wins, team_by_nick["Leafs"].losses = 95, 67
        team_by_nick["Chat Noir"].wins, team_by_nick["Chat Noir"].losses = 93, 69

        for team in teams:
            db.add(
                TeamSeasonHistory(
                    team_id=team.id,
                    season=2000,
                    league_id=esl.id,
                    division_id=team.division_id,
                    wins=team.wins,
                    losses=team.losses,
                )
            )
        db.commit()
        esl_id = esl.id

        markers = compute_advancement_markers(db, esl, teams, 2000)
        # Plain: verify expected outcome
        assert markers[team_by_nick["Bears"].id] == ["x"]
        assert markers[team_by_nick["Rippers"].id] == ["x"]
        assert markers[team_by_nick["Leafs"].id] == ["wc"]
        assert markers[team_by_nick["Chat Noir"].id] == ["wc"]
    finally:
        db.close()

    client = TestClient(app)
    standings = client.get(f"/api/leagues/{esl_id}/standings")
    # Plain: verify expected outcome
    assert standings.status_code == 200
    rows = standings.json()
    # Plain: verify expected outcome
    assert rows
    assert all("advancement_markers" in row for row in rows)

    by_id = {row["id"]: row for row in rows}
    # Plain: verify expected outcome
    assert by_id[team_by_nick["Bears"].id]["advancement_markers"] == ["x"]
    assert by_id[team_by_nick["Rippers"].id]["advancement_markers"] == ["x"]
    assert by_id[team_by_nick["Leafs"].id]["advancement_markers"] == ["wc"]
    assert by_id[team_by_nick["Chat Noir"].id]["advancement_markers"] == ["wc"]
    # SIM-369: live X/WC club-name spot markers from the same preview.
    assert by_id[team_by_nick["Bears"].id]["spot_marker"] == "X"
    assert by_id[team_by_nick["Rippers"].id]["spot_marker"] == "X"
    assert by_id[team_by_nick["Leafs"].id]["spot_marker"] == "WC"
    assert by_id[team_by_nick["Chat Noir"].id]["spot_marker"] == "WC"

    # SIM-369 UAT: all-leagues /api/standings (By League) must also include spot_marker.
    global_standings = client.get("/api/standings?season=2000")
    assert global_standings.status_code == 200
    global_by_id = {row["id"]: row for row in global_standings.json()}
    assert global_by_id[team_by_nick["Bears"].id]["spot_marker"] == "X"
    assert global_by_id[team_by_nick["Rippers"].id]["spot_marker"] == "X"
    assert global_by_id[team_by_nick["Leafs"].id]["spot_marker"] == "WC"
    assert global_by_id[team_by_nick["Chat Noir"].id]["spot_marker"] == "WC"


def test_resolve_spot_marker_prefers_primary_over_wildcard() -> None:
    """SIM-369: primary playoff markers beat WC; quals fill in without entry_config."""
    from backend.standings_zones import resolve_spot_marker

    assert resolve_spot_marker(["x", "wc"]) == "X"
    assert resolve_spot_marker(["wc"]) == "WC"
    assert resolve_spot_marker(["z"]) == "X"
    assert resolve_spot_marker(["v"]) == "X"
    assert resolve_spot_marker([], wildcard_group="direct_playoff") == "X"
    assert resolve_spot_marker([], wildcard_group="wildcard") == "WC"
    assert (
        resolve_spot_marker(qualifications=[{"rule_type": "playoff", "direct_playoff": True}])
        == "X"
    )
    assert (
        resolve_spot_marker(qualifications=[{"rule_type": "wildcard", "wildcard_slot": True}])
        == "WC"
    )
    assert resolve_spot_marker(qualifications=[{"rule_type": "top_n"}]) is None
    assert resolve_spot_marker() is None


# ---------------------------------------------------------------------------
# Bracket series and tournament API
# ---------------------------------------------------------------------------

def test_round_series_length_reads_round_config() -> None:
    """Series length helper should read per-round game counts from bracket config."""
    config = {
        "default_games": 1,
        "rounds": [{"round": 1, "games": 3}, {"round": 2, "games": 7}],
        "matchups_by_round": {"3": 5},
    }
    # Plain: verify expected outcome
    assert _round_series_length(config, 1) == 3
    assert _round_series_length(config, 2) == 7
    assert _round_series_length(config, 3) == 5
    assert _round_series_length(config, 4) == 1


def test_single_elim_bracket_best_of_advances_after_series() -> None:
    """Single-elim best-of series should schedule extra games until a round winner emerges."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.query(Team).limit(4).all()
        tournament = Tournament(
            name="Bracket Test",
            type="international",
            season=2000,
            phase="postseason",
            status="active",
            stage_count=1,
            is_recurring=False,
        )
        db.add(tournament)
        db.flush()
        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Final Four",
            format="single_elim",
            config={
                "rounds": [
                    {"round": 1, "games": 3},
                    {"round": 2, "games": 1},
                ]
            },
            status="pending",
            current_bracket_round=1,
        )
        db.add(stage)
        db.flush()
        for seed, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()

        initialize_stage(db, stage.id)
        db.commit()
        db.refresh(stage)

        round_one_games = db.query(TournamentGame).filter(TournamentGame.stage_id == stage.id, TournamentGame.round_number == 1).all()
        # Plain: verify expected outcome
        assert len(round_one_games) == 2
        assert all(game.series_game_number == 1 for game in round_one_games)

        first_pass = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        # Plain: verify expected outcome
        assert first_pass["round_complete"] is False
        assert stage.status == "in_progress"
        assert db.query(TournamentGame).filter(TournamentGame.stage_id == stage.id, TournamentGame.round_number == 1).count() == 4

        while not _bracket_round_complete(db, stage, 1):
            simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            db.refresh(stage)

        round_two_games = db.query(TournamentGame).filter(TournamentGame.stage_id == stage.id, TournamentGame.round_number == 2).all()
        # Plain: verify expected outcome
        assert len(round_two_games) == 1
        assert round_two_games[0].series_game_number is None

        while stage.status != "complete":
            simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            db.refresh(stage)

        champion = db.query(TournamentEntry).filter(TournamentEntry.stage_id == stage.id, TournamentEntry.status == "champion").one()
        # Plain: verify expected outcome
        assert champion.team_id in {team.id for team in teams}
    finally:
        db.close()


def test_delete_tournament_endpoint_removes_tournament_and_games() -> None:
    """Deleting a tournament should remove its stages and games."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.query(Team).limit(2).all()
        tournament = Tournament(
            name="Delete Me",
            type="international",
            season=2000,
            phase="postseason",
            status="active",
            stage_count=1,
            is_recurring=False,
        )
        db.add(tournament)
        db.flush()
        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Final",
            format="single_elim",
            config={"rounds": [{"round": 1, "games": 1}]},
            status="pending",
            current_bracket_round=1,
        )
        db.add(stage)
        db.flush()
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
        db.commit()
        tournament_id = tournament.id
    finally:
        db.close()

    client = TestClient(app)
    response = client.delete(f"/api/tournaments/{tournament_id}")
    # Plain: verify expected outcome
    assert response.status_code == 200
    assert response.json()["deleted_id"] == tournament_id

    db = SessionLocal()
    try:
        # Plain: verify expected outcome
        assert db.get(Tournament, tournament_id) is None
        assert db.query(TournamentStage).filter(TournamentStage.tournament_id == tournament_id).count() == 0
        assert db.query(TournamentGame).join(TournamentStage).filter(TournamentStage.tournament_id == tournament_id).count() == 0
    finally:
        db.close()


def test_delete_tournaments_bulk_keeps_named_tournaments() -> None:
    """Bulk delete should keep only tournaments on the keep list."""
    seed_database()
    client = TestClient(app)
    before = client.get("/api/tournaments")
    # Plain: verify expected outcome
    assert before.status_code == 200
    extra_ids = [
        row["id"]
        for row in before.json()
        if row["name"] in {"Delete Bulk A", "Delete Bulk B"}
    ]
    if len(extra_ids) < 2:
        for name in ("Delete Bulk A", "Delete Bulk B"):
            created = client.post(
                "/api/tournaments",
                json={
                    "name": name,
                    "type": "international",
                    "season": 2000,
                    "phase": "postseason",
                    "stages": [{"stage_number": 1, "name": "Stage 1", "format": "single_elim", "config": {"rounds": [{"round": 1, "games": 1}]}}],
                },
            )
            # Plain: verify expected outcome
            assert created.status_code == 200

    response = client.request(
        "DELETE",
        "/api/tournaments/bulk",
        json={"keep_names": ["Global Assembly of Champions"]},
    )
    # Plain: verify expected outcome
    assert response.status_code == 200
    payload = response.json()
    # Plain: verify expected outcome
    assert payload["success"] is True
    assert payload["deleted_ids"]

    after = client.get("/api/tournaments")
    # Plain: verify expected outcome
    assert after.status_code == 200
    names = {row["name"] for row in after.json()}
    # Plain: verify expected outcome
    assert names == {"Global Assembly of Champions"}


def test_list_tournaments_sorted_by_season_desc_then_phase_chrono() -> None:
    """Tournament list should sort by season descending then phase chronology."""
    seed_database()
    client = TestClient(app)
    stage_payload = {
        "stage_number": 1,
        "name": "Stage 1",
        "format": "single_elim",
        "config": {"rounds": [{"round": 1, "games": 1}]},
    }
    specs = [
        ("Order Check GAC", 2026, "gac"),
        ("Order Check League", 2026, "league"),
        ("Order Check Intl I", 2026, "intl_phase_i"),
        ("Order Check Postseason I", 2025, "postseason_i"),
        ("Order Check Intl II", 2025, "intl_phase_ii"),
    ]
    for name, season, phase in specs:
        response = client.post(
            "/api/tournaments",
            json={
                "name": name,
                "type": "international",
                "season": season,
                "phase": phase,
                "stages": [stage_payload],
            },
        )
        # Plain: verify expected outcome
        assert response.status_code == 200

    response = client.get("/api/tournaments")
    # Plain: verify expected outcome
    assert response.status_code == 200
    order_check_rows = [row for row in response.json() if row["name"].startswith("Order Check ")]
    # Plain: verify expected outcome
    assert [row["name"] for row in order_check_rows] == [
        "Order Check Intl I",
        "Order Check League",
        "Order Check GAC",
        "Order Check Intl II",
        "Order Check Postseason I",
    ]


def test_seed_includes_league_playoffs_and_gac() -> None:
    """Seed data should include GAC, eight league playoffs, and sixteen qualifier spots."""
    seed_database()
    db = SessionLocal()
    try:
        gac = db.query(Tournament).filter(Tournament.abbreviation == "GAC").first()
        # Plain: verify expected outcome
        assert gac is not None
        assert gac.type == "gac"
        assert gac.phase == "postseason_ii"
        assert gac.is_recurring is True

        playoffs = db.query(Tournament).filter(Tournament.type == "postseason_i").all()
        # Plain: verify expected outcome
        assert len(playoffs) == 8
        assert {row.abbreviation for row in playoffs} == {
            "PBLP",
            "TALP",
            "ESLP",
            "ABCP",
            "BFAP",
            "NABLP",
            "CCAAP",
            "LSABP",
        }
        assert all(row.is_recurring is True for row in playoffs)
        assert all(row.recurrence_years == 1 for row in playoffs)

        qualifier_count = db.query(QualifierSpot).filter(QualifierSpot.target_tournament_id == gac.id).count()
        # Plain: verify expected outcome
        assert qualifier_count == 16
    finally:
        db.close()


def test_assemble_gac_does_not_create_missing_tournament() -> None:
    """Assembling GAC for a missing season should not create a new tournament."""
    seed_database()
    db = SessionLocal()
    try:
        result = assemble_gac_tournament(db, 2099)
        # Plain: verify expected outcome
        assert result is None
        assert db.query(Tournament).filter(Tournament.season == 2099, Tournament.phase == "gac").count() == 0
    finally:
        db.close()


def test_create_postseason_tournament_with_league_and_qualifier_spots() -> None:
    """Creating playoffs with qualifier spots should link to the target championship."""
    seed_database()
    _clean_orphan_tournament_stages()
    client = TestClient(app)
    leagues = client.get("/api/leagues")
    # Plain: verify expected outcome
    assert leagues.status_code == 200
    league_id = leagues.json()[0]["id"]

    target = client.post(
        "/api/tournaments",
        json={
            "name": "Target Championship",
            "type": "international",
            "season": 2000,
            "phase": "gac",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Final",
                    "format": "single_elim",
                    "config": {"rounds": [{"round": 1, "games": 1}]},
                }
            ],
        },
    )
    # Plain: verify expected outcome
    assert target.status_code == 200
    target_id = target.json()["id"]

    response = client.post(
        "/api/tournaments",
        json={
            "name": "Test League Playoffs",
            "type": "postseason_i",
            "season": 2000,
            "phase": "postseason_i",
            "league_id": league_id,
            "entry_config": {
                "rules": [
                    {"scope": "league", "selection": "top_n", "spots": 4},
                ],
                "seeding": {"order": "league_standing", "bracket": "standard"},
            },
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Final",
                    "format": "single_elim",
                    "config": {"rounds": [{"round": 1, "games": 1}]},
                }
            ],
            "qualifier_spots": [
                {
                    "target_tournament_id": target_id,
                    "target_season": 2000,
                    "qualifier_type": "tournament_winner",
                    "spots": 1,
                    "notes": "Playoff champion berth",
                }
            ],
        },
    )
    # Plain: verify expected outcome
    assert response.status_code == 200
    payload = response.json()
    # Plain: verify expected outcome
    assert payload["league_id"] == league_id
    assert payload["entry_config"]["rules"][0]["spots"] == 4
    assert payload["is_recurring"] is True
    assert payload["recurrence_years"] == 1

    db = SessionLocal()
    try:
        spot = (
            db.query(QualifierSpot)
            .filter(QualifierSpot.notes == "Playoff champion berth")
            .one()
        )
        # Plain: verify expected outcome
        assert spot.target_tournament_id == target_id
    finally:
        db.close()


def test_patch_tournament_updates_metadata() -> None:
    """PATCH tournament should update name, type, league, logo, and recurrence fields."""
    seed_database()
    _clean_orphan_tournament_stages()
    client = TestClient(app)
    leagues = client.get("/api/leagues")
    # Plain: verify expected outcome
    assert leagues.status_code == 200
    league_id = leagues.json()[0]["id"]

    created = client.post(
        "/api/tournaments",
        json={
            "name": "Patch Target Cup",
            "type": "international",
            "season": 2000,
            "phase": "intl_phase_i",
            "status": "upcoming",
            "is_recurring": False,
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Final",
                    "format": "single_elim",
                    "config": {"rounds": [{"round": 1, "games": 1}]},
                }
            ],
        },
    )
    # Plain: verify expected outcome
    assert created.status_code == 200
    tournament_id = created.json()["id"]

    response = client.patch(
        f"/api/tournaments/{tournament_id}",
        json={
            "name": "Patch Target Cup (Updated)",
            "type": "postseason_i",
            "team_source": "club",
            "season": 2001,
            "phase": "postseason_i",
            "league_id": league_id,
            "logo_path": "logos/tournaments/patch-target.png",
            "status": "active",
            "is_recurring": True,
            "recurrence_years": 3,
        },
    )
    # Plain: verify expected outcome
    assert response.status_code == 200
    payload = response.json()
    # Plain: verify expected outcome
    assert payload["name"] == "Patch Target Cup (Updated)"
    assert payload["type"] == "postseason_i"
    assert payload["team_source"] == "club"
    assert payload["season"] == 2001
    assert payload["phase"] == "postseason_i"
    assert payload["league_id"] == league_id
    assert payload["stored_logo_path"] == "logos/tournaments/patch-target.png"
    assert payload["status"] == "active"
    assert payload["is_recurring"] is True
    assert payload["recurrence_years"] == 3

    db = SessionLocal()
    try:
        stored = db.get(Tournament, tournament_id)
        # Plain: verify expected outcome
        assert stored is not None
        assert stored.name == "Patch Target Cup (Updated)"
        assert stored.stage_count == 1
    finally:
        db.close()


def test_patch_tournament_returns_404_for_missing_id() -> None:
    """PATCH on a missing tournament id should return 404."""
    seed_database()
    client = TestClient(app)
    response = client.patch(
        "/api/tournaments/999999",
        json={"name": "Missing", "type": "international", "season": 2000, "phase": "intl_phase_i"},
    )
    # Plain: verify expected outcome
    assert response.status_code == 404


def test_patch_tournament_validates_postseason_league() -> None:
    """Postseason tournaments patched without a league should return 400."""
    seed_database()
    _clean_orphan_tournament_stages()
    client = TestClient(app)

    created = client.post(
        "/api/tournaments",
        json={
            "name": "Needs League",
            "type": "international",
            "season": 2000,
            "phase": "intl_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Final",
                    "format": "single_elim",
                    "config": {"rounds": [{"round": 1, "games": 1}]},
                }
            ],
        },
    )
    # Plain: verify expected outcome
    assert created.status_code == 200
    tournament_id = created.json()["id"]

    response = client.patch(
        f"/api/tournaments/{tournament_id}",
        json={
            "name": "Needs League",
            "type": "postseason_i",
            "season": 2000,
            "phase": "postseason_i",
            "league_id": None,
        },
    )
    # Plain: verify expected outcome
    assert response.status_code == 400
    assert "league_id" in response.json()["detail"]


def test_postseason_wildcard_seeding_by_league_standing() -> None:
    """Wildcards with better records seed above weaker division winners."""
    seed_database()
    _clean_orphan_tournament_stages()

    db = SessionLocal()
    created_division = None
    original_team_state: list[tuple[int, int | None, int, int]] = []
    try:
        league_id = 1
        divisions = (
            db.query(LeagueDivision)
            .filter(LeagueDivision.league_id == league_id)
            .order_by(LeagueDivision.id)
            .all()
        )
        div1_id, div2_id = divisions[0].id, divisions[1].id
        if len(divisions) >= 3:
            div3_id = divisions[2].id
        else:
            created_division = LeagueDivision(
                league_id=league_id,
                subleague_id=divisions[0].subleague_id,
                name="__test_playoff_wildcard_central__",
            )
            db.add(created_division)
            db.flush()
            div3_id = created_division.id

        teams = (
            db.query(Team)
            .filter(Team.league_id == league_id)
            .order_by(Team.id)
            .all()
        )
        original_team_state = [(team.id, team.division_id, team.wins, team.losses) for team in teams]
        for index, team in enumerate(teams):
            if index < 4:
                team.division_id = div1_id
            elif index < 7:
                team.division_id = div2_id
            else:
                team.division_id = div3_id

        # League ranks: D1W(100), WC1(95), WC2(93), D3W(82), D2W(78), ...
        teams[0].wins, teams[0].losses = 100, 62
        teams[1].wins, teams[1].losses = 95, 67
        teams[2].wins, teams[2].losses = 60, 102
        teams[3].wins, teams[3].losses = 55, 107
        teams[4].wins, teams[4].losses = 93, 69
        teams[5].wins, teams[5].losses = 70, 92
        teams[6].wins, teams[6].losses = 78, 84
        teams[7].wins, teams[7].losses = 82, 80
        teams[8].wins, teams[8].losses = 75, 87
        teams[9].wins, teams[9].losses = 72, 90
        db.commit()

        d1_winner, wc1, wc2 = teams[0], teams[1], teams[4]
        d2_winner, d3_winner = teams[6], teams[7]

        from backend.creation import create_tournament_from_payload

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "League Standing Seed Test",
                "type": "postseason_i",
                "season": 2099,
                "phase": "postseason_i",
                "league_id": league_id,
                "entry_config": {
                    "rules": [
                        {"scope": "division", "scope_id": div1_id, "selection": "top_n", "spots": 1},
                        {"scope": "division", "scope_id": div2_id, "selection": "top_n", "spots": 1},
                        {"scope": "division", "scope_id": div3_id, "selection": "top_n", "spots": 1},
                        {"scope": "league", "selection": "wildcard", "after": 3, "spots": 2},
                    ],
                    "seeding": {"order": "league_standing", "bracket": "standard"},
                },
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final",
                        "format": "single_elim",
                        "config": {"rounds": [{"round": 1, "games": 1}]},
                    }
                ],
            },
        )
        resolved = resolve_entry_config_teams(db, tournament)
        # Plain: verify expected outcome
        assert len(resolved) == 5

        seed_by_team_id = {team.id: seed for team, seed in resolved}
        # Plain: verify expected outcome
        assert seed_by_team_id[d1_winner.id] == 1
        assert seed_by_team_id[wc1.id] == 2
        assert seed_by_team_id[wc2.id] == 3
        assert seed_by_team_id[d3_winner.id] == 4
        assert seed_by_team_id[d2_winner.id] == 5
        assert seed_by_team_id[wc1.id] < seed_by_team_id[d3_winner.id]
        assert seed_by_team_id[wc2.id] < seed_by_team_id[d3_winner.id]
    finally:
        from backend.creation import delete_tournament

        for tournament in db.scalars(
            select(Tournament).where(Tournament.name == "League Standing Seed Test")
        ).all():
            delete_tournament(db, tournament.id)
        if created_division is not None:
            for team in db.query(Team).filter(Team.division_id == created_division.id).all():
                team.division_id = div2_id
        for team_id, division_id, wins, losses in original_team_state:
            team = db.get(Team, team_id)
            if team is None:
                continue
            team.division_id = division_id
            team.wins = wins
            team.losses = losses
        if created_division is not None:
            db.delete(created_division)
        db.query(LeagueDivision).filter(LeagueDivision.name == "Playoff Test Central").delete(
            synchronize_session=False
        )
        from backend.seed import repair_team_divisions_from_seed

        repair_team_divisions_from_seed(db)
        db.commit()
        db.close()


def test_assemble_postseason_entries_from_league_standings() -> None:
    """Postseason assembly should enroll division leaders and wildcards with seeds."""
    seed_database()
    _clean_orphan_tournament_stages()
    client = TestClient(app)
    leagues = client.get("/api/leagues")
    league_id = leagues.json()[0]["id"]
    divisions = client.get(f"/api/leagues/{league_id}/divisions").json()["divisions"]
    division_id = divisions[0]["id"]

    db = SessionLocal()
    try:
        teams = db.query(Team).filter(Team.division_id == division_id).all()
        for index, team in enumerate(teams):
            team.wins = 90 - index
            team.losses = index
        db.commit()
    finally:
        db.close()

    from backend.creation import create_tournament_from_payload

    db = SessionLocal()
    try:
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Division Playoffs Test",
                "type": "postseason_i",
                "season": 2098,
                "phase": "postseason_i",
                "league_id": league_id,
                "entry_config": {
                    "rules": [
                        {"scope": "division", "scope_id": division_id, "selection": "top_n", "spots": 2},
                        {"scope": "league", "selection": "wildcard", "after": 2, "spots": 1},
                    ],
                    "seeding": {"order": "league_standing", "bracket": "standard"},
                },
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final",
                        "format": "single_elim",
                        "config": {"rounds": [{"round": 1, "games": 1}]},
                    }
                ],
            },
        )
        resolved = resolve_entry_config_teams(db, tournament)
        # Plain: verify expected outcome
        assert len(resolved) == 3

        assemble_postseason_entries(db, tournament)
        db.commit()
        entries = db.query(TournamentEntry).filter(TournamentEntry.tournament_id == tournament.id).all()
        # Plain: verify expected outcome
        assert len(entries) == 3
        assert {entry.seed for entry in entries} == {1, 2, 3}
        assert tournament.status == "in_progress"
    finally:
        db.close()


def test_postseason_ii_multi_league_entries() -> None:
    """Postseason II should pull one top team from each listed league."""
    seed_database()
    _clean_orphan_tournament_stages()

    db = SessionLocal()
    try:
        leagues = db.scalars(select(League).order_by(League.id)).all()
        # Plain: verify expected outcome
        assert len(leagues) >= 2
        league_a_id, league_b_id = leagues[0].id, leagues[1].id

        team_a = db.scalar(select(Team).where(Team.league_id == league_a_id))
        team_b = db.scalar(select(Team).where(Team.league_id == league_b_id))
        # Plain: verify expected outcome
        assert team_a is not None and team_b is not None
        for team in db.scalars(select(Team).where(Team.league_id == league_a_id)).all():
            team.wins, team.losses = (95, 67) if team.id == team_a.id else (50, 112)
        for team in db.scalars(select(Team).where(Team.league_id == league_b_id)).all():
            team.wins, team.losses = (88, 74) if team.id == team_b.id else (45, 117)
        db.commit()

        from backend.creation import create_tournament_from_payload

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Cross-League Cup",
                "type": "postseason_ii",
                "season": 2097,
                "phase": "postseason_ii",
                "entry_config": {
                    "league_ids": [league_a_id, league_b_id],
                    "rules": [
                        {"league_id": league_a_id, "scope": "league", "selection": "top_n", "spots": 1},
                        {"league_id": league_b_id, "scope": "league", "selection": "top_n", "spots": 1},
                    ],
                    "seeding": {"order": "league_standing", "bracket": "standard"},
                },
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final",
                        "format": "single_elim",
                        "config": {"rounds": [{"round": 1, "games": 1}]},
                    }
                ],
            },
        )
        # Plain: verify expected outcome
        assert tournament.league_id is None
        resolved = resolve_entry_config_teams(db, tournament)
        # Plain: verify expected outcome
        assert len(resolved) == 2
        assert resolved[0][0].id == team_a.id
        assert resolved[1][0].id == team_b.id

        assemble_postseason_entries(db, tournament)
        db.commit()
        entries = db.query(TournamentEntry).filter(TournamentEntry.tournament_id == tournament.id).all()
        # Plain: verify expected outcome
        assert len(entries) == 2
    finally:
        db.close()


def test_league_cup_multi_league_entries() -> None:
    """SIM-371: league cups can attach multiple leagues the same way as Postseason II."""
    seed_database()
    _clean_orphan_tournament_stages()

    db = SessionLocal()
    try:
        leagues = db.scalars(select(League).order_by(League.id)).all()
        assert len(leagues) >= 2
        league_a_id, league_b_id = leagues[0].id, leagues[1].id

        team_a = db.scalar(select(Team).where(Team.league_id == league_a_id))
        team_b = db.scalar(select(Team).where(Team.league_id == league_b_id))
        assert team_a is not None and team_b is not None
        for team in db.scalars(select(Team).where(Team.league_id == league_a_id)).all():
            team.wins, team.losses = (95, 67) if team.id == team_a.id else (50, 112)
        for team in db.scalars(select(Team).where(Team.league_id == league_b_id)).all():
            team.wins, team.losses = (88, 74) if team.id == team_b.id else (45, 117)
        db.commit()

        from backend.creation import create_tournament_from_payload

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Americas Top N Cup",
                "type": "league_cup",
                "team_source": "club",
                "season": 2098,
                "phase": "preseason_phase_i",
                "entry_config": {
                    "league_ids": [league_a_id, league_b_id],
                    "rules": [
                        {"league_id": league_a_id, "scope": "league", "selection": "top_n", "spots": 1},
                        {"league_id": league_b_id, "scope": "league", "selection": "top_n", "spots": 1},
                    ],
                    "seeding": {"order": "league_standing", "bracket": "standard"},
                },
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final",
                        "format": "single_elim",
                        "config": {"rounds": [{"round": 1, "games": 1}]},
                    }
                ],
            },
        )
        assert tournament.type == "league_cup"
        assert tournament.league_id is None
        assert (tournament.entry_config or {}).get("league_ids") == [league_a_id, league_b_id]
        resolved = resolve_entry_config_teams(db, tournament)
        assert len(resolved) == 2
        assert {team.id for team, _seed in resolved} == {team_a.id, team_b.id}

        assemble_postseason_entries(db, tournament)
        db.commit()
        entries = db.query(TournamentEntry).filter(TournamentEntry.tournament_id == tournament.id).all()
        assert len(entries) == 2
    finally:
        db.close()

