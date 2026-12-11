"""SIM-274: parallel tournament sim must not INSERT player_tournament_stats on readonly snapshot."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from sqlalchemy import delete, func, select

from backend.database import SessionLocal, get_active_db_path, rebind_engine
from backend.models import Game, PlayerTournamentStats, Team, Tournament
from backend.seed import seed_database
from backend.sim.engine import (
    apply_simulated_game_outcome,
    ensure_season_skills_and_stats,
    simulate_game,
)
from backend.sim.parallel_day import _snapshot_via_vacuum


def _club_teams_with_rosters(db) -> tuple[Team, Team]:
    teams = list(
        db.scalars(select(Team).where(Team.league_id.isnot(None)).order_by(Team.id).limit(8)).all()
    )
    usable: list[Team] = []
    for team in teams:
        from backend.roster_utils import active_players_for_team

        if len(active_players_for_team(db, team)) >= 15:
            usable.append(team)
        if len(usable) >= 2:
            break
    assert len(usable) >= 2, "need two club teams with full rosters"
    return usable[0], usable[1]


def _make_tournament_game(db, *, season: int | None = None) -> Game:
    home, away = _club_teams_with_rosters(db)
    season = season or 2000
    tournament = Tournament(
        name="SIM-274 Cup",
        abbreviation="S274",
        season=season,
        type="playoffs",
        phase="postseason",
        status="in_progress",
        team_source="club",
    )
    db.add(tournament)
    db.flush()
    game = Game(
        season=season,
        date=date(season, 10, 1),
        home_team_id=home.id,
        away_team_id=away.id,
        tournament_id=tournament.id,
        game_type="tournament",
        status="scheduled",
        home_score=0,
        away_score=0,
    )
    db.add(game)
    db.flush()
    # Ensure no prior tournament stats for this tournament (first appearance path).
    db.execute(delete(PlayerTournamentStats).where(PlayerTournamentStats.tournament_id == tournament.id))
    db.commit()
    db.refresh(game)
    return game


def test_persist_false_skips_tournament_stat_insert_on_readonly_snapshot(tmp_path, monkeypatch) -> None:
    """Worker-style simulate_game(persist=False) on readonly VACUUM must not INSERT PTS."""
    seed_database()
    live = SessionLocal()
    try:
        game = _make_tournament_game(live)
        game_id = game.id
        tournament_id = game.tournament_id
        assert tournament_id is not None
        assert (
            live.scalar(
                select(func.count())
                .select_from(PlayerTournamentStats)
                .where(PlayerTournamentStats.tournament_id == tournament_id)
            )
            or 0
        ) == 0

        snapshot = _snapshot_via_vacuum(live)
    finally:
        live.close()

    previous = get_active_db_path()
    monkeypatch.setenv("OOTP_SIM_WORKER_READONLY", "1")
    try:
        rebind_engine(snapshot, readonly=True)
        db = SessionLocal()
        try:
            outcome = simulate_game(
                db,
                game_id,
                write_logs=False,
                flush=False,
                persist=False,
            )
        finally:
            db.close()
    finally:
        monkeypatch.delenv("OOTP_SIM_WORKER_READONLY", raising=False)
        rebind_engine(memory=True, checkpoint=False)
        if previous is not None and Path(previous).exists():
            rebind_engine(previous)

    assert outcome["status"] == "final"
    assert outcome.get("tournament_id") == tournament_id
    assert outcome.get("stat_deltas")
    assert "nt_locks" in outcome

    # Live DB still has no tournament stats until parent apply.
    parent = SessionLocal()
    try:
        assert (
            parent.scalar(
                select(func.count())
                .select_from(PlayerTournamentStats)
                .where(PlayerTournamentStats.tournament_id == tournament_id)
            )
            or 0
        ) == 0
        game = parent.get(Game, game_id)
        assert game is not None and game.status == "scheduled"
        apply_simulated_game_outcome(parent, game, outcome, flush=True)
        parent.commit()

        rows = list(
            parent.scalars(
                select(PlayerTournamentStats).where(PlayerTournamentStats.tournament_id == tournament_id)
            ).all()
        )
        assert rows, "parent apply must create player_tournament_stats rows"
        # At least one counting delta should have landed.
        assert any(
            (row.pa or 0) > 0 or (row.ab or 0) > 0 or float(row.ip or 0) > 0 or (row.gs or 0) > 0
            for row in rows
        )
        parent.refresh(game)
        assert game.status == "final"
    finally:
        parent.close()
        try:
            snapshot.unlink(missing_ok=True)
        except OSError:
            pass


def test_persist_true_still_creates_tournament_stat_rows() -> None:
    """Sequential persist=True path still creates PlayerTournamentStats in-engine."""
    seed_database()
    db = SessionLocal()
    try:
        game = _make_tournament_game(db)
        tournament_id = game.tournament_id
        assert tournament_id is not None
        simulate_game(db, game.id, write_logs=False, flush=True, persist=True)
        db.commit()
        count = (
            db.scalar(
                select(func.count())
                .select_from(PlayerTournamentStats)
                .where(PlayerTournamentStats.tournament_id == tournament_id)
            )
            or 0
        )
        assert count > 0
    finally:
        db.close()


def test_ensure_season_skills_and_stats_no_flush_when_readonly(monkeypatch) -> None:
    """Worker lineup path must not INSERT/flush player_skills or player_season_stats."""
    seed_database()
    monkeypatch.setenv("OOTP_SIM_WORKER_READONLY", "1")
    db = SessionLocal()
    try:
        # Use a high fake season so rows are missing; stubs must stay in-memory.
        fake_season = 9099
        team = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(1)).first()
        assert team is not None
        from backend.roster_utils import active_players_for_team

        players = active_players_for_team(db, team)[:3]
        assert players
        player_ids = [p.id for p in players]

        skills, stats = ensure_season_skills_and_stats(
            db, player_ids, fake_season, team_id=team.id
        )
        assert set(skills) == set(player_ids)
        assert set(stats) == set(player_ids)

        # Nothing persisted for the fake season.
        from backend.models import PlayerSeasonStats, PlayerSkills

        assert (
            db.scalar(
                select(func.count())
                .select_from(PlayerSkills)
                .where(PlayerSkills.season == fake_season, PlayerSkills.player_id.in_(player_ids))
            )
            or 0
        ) == 0
        assert (
            db.scalar(
                select(func.count())
                .select_from(PlayerSeasonStats)
                .where(
                    PlayerSeasonStats.season == fake_season,
                    PlayerSeasonStats.player_id.in_(player_ids),
                )
            )
            or 0
        ) == 0
    finally:
        db.close()
        monkeypatch.delenv("OOTP_SIM_WORKER_READONLY", raising=False)
        assert os.environ.get("OOTP_SIM_WORKER_READONLY") != "1"
