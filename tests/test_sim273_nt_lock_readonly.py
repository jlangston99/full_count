"""SIM-273: parallel NT sim must not write nt_locked_nation_id on a readonly snapshot."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from sqlalchemy import select

from backend.database import SessionLocal, get_active_db_path, rebind_engine
from backend.models import Game, League, Nation, Player, PlayerSeasonStats, PlayerSkills, Team
from backend.seed import seed_database
from backend.sim.engine import apply_simulated_game_outcome, build_lineup, simulate_game
from backend.sim.national_entries import get_or_create_national_team
from backend.sim.parallel_day import _snapshot_via_vacuum


def _dual_national_usa_pool(db, *, usa: Nation, mexico: Nation) -> tuple[Team, list[Player]]:
    usa_team = get_or_create_national_team(db, usa)
    created: list[Player] = []
    for index, position in enumerate(
        ["C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "DH", "SP", "SP", "RP", "CL"]
    ):
        is_pitcher = position in {"SP", "RP", "CL"}
        player = Player(
            name=f"SIM273 Dual {index}",
            team_id=None,
            nation_id=mexico.id,
            secondary_nation_id=usa.id,
            nt_locked_nation_id=None,
            position=position,
            age=25,
            debut_age=20,
            peak_age=29,
            bats="R",
            throws="R",
            is_active=True,
            max_pot=99,
        )
        db.add(player)
        db.flush()
        db.add(
            PlayerSkills(
                player_id=player.id,
                season=2000,
                contact=None if is_pitcher else 99,
                power=None if is_pitcher else 99,
                eye=None if is_pitcher else 99,
                speed=None if is_pitcher else 99,
                velocity=99 if is_pitcher else None,
                control=99 if is_pitcher else None,
                stuff=99 if is_pitcher else None,
                stamina=99 if is_pitcher else None,
                defense=99,
                overall=99,
            )
        )
        db.add(PlayerSeasonStats(player_id=player.id, season=2000, team_id=None, ops=2.0, ops_plus=300))
        created.append(player)
    db.flush()
    return usa_team, created


def _test_league(db, name: str, abbreviation: str) -> League:
    league = League(
        name=name,
        abbreviation=abbreviation,
        region="World",
        type="test",
        level="None",
        uses_dh=True,
        max_teams_per_division=4,
    )
    db.add(league)
    db.flush()
    return league


def _private_nt_pool(db) -> tuple[Team, list[Player], Nation]:
    """Eligible pool is only the players we create, so first call-up is deterministic."""
    nation = Nation(name="SIM273land", abbreviation="S73", continent="Test", region="TEST")
    db.add(nation)
    db.flush()
    mexico = db.scalar(select(Nation).where(Nation.name == "Mexico"))
    assert mexico is not None
    return (*_dual_national_usa_pool(db, usa=nation, mexico=mexico), nation)


def test_build_lineup_skips_nt_flush_when_worker_readonly(monkeypatch) -> None:
    seed_database()
    monkeypatch.setenv("OOTP_SIM_WORKER_READONLY", "1")
    db = SessionLocal()
    try:
        team, created, nation = _private_nt_pool(db)
        league = _test_league(db, "SIM273 NT League", "S273")
        nt_locks: list[list[int]] = []

        from unittest.mock import patch
        from sqlalchemy.orm import Session

        orig_flush = Session.flush

        def _guarded_flush(self, *args, **kwargs):
            if self is db:
                raise AssertionError("worker NT lineup must not flush (SIM-273)")
            return orig_flush(self, *args, **kwargs)

        with patch.object(Session, "flush", _guarded_flush):
            build_lineup(
                db,
                team,
                league,
                2000,
                None,
                flush_nt_locks=False,
                nt_locks=nt_locks,
            )

        created_ids = {player.id for player in created}
        assert nt_locks, "worker path should report first call-up locks for the parent"
        assert all(nation_id == nation.id for _pid, nation_id in nt_locks)
        assert {pid for pid, _nation_id in nt_locks} <= created_ids
        for player in created:
            db.refresh(player)
            assert player.nt_locked_nation_id is None
    finally:
        db.rollback()
        db.close()
        monkeypatch.delenv("OOTP_SIM_WORKER_READONLY", raising=False)


def test_build_lineup_still_flushes_nt_locks_sequentially() -> None:
    seed_database()
    assert os.environ.get("OOTP_SIM_WORKER_READONLY") != "1"
    db = SessionLocal()
    try:
        mexico = db.scalar(select(Nation).where(Nation.name == "Mexico"))
        usa = db.scalar(select(Nation).where(Nation.name == "USA"))
        assert mexico is not None and usa is not None
        usa_team, created = _dual_national_usa_pool(db, usa=usa, mexico=mexico)
        league = _test_league(db, "SIM273 Seq League", "S273S")

        build_lineup(db, usa_team, league, 2000, None)
        db.flush()

        locked = [player for player in created if player.nt_locked_nation_id == usa.id]
        assert locked, "sequential NT lineup must lock selected dual nationals"
    finally:
        db.rollback()
        db.close()


def test_apply_simulated_game_outcome_applies_nt_locks() -> None:
    seed_database()
    db = SessionLocal()
    try:
        mexico = db.scalar(select(Nation).where(Nation.name == "Mexico"))
        usa = db.scalar(select(Nation).where(Nation.name == "USA"))
        assert mexico is not None and usa is not None

        player = Player(
            name="SIM273 Apply Lock",
            team_id=None,
            nation_id=mexico.id,
            secondary_nation_id=usa.id,
            nt_locked_nation_id=None,
            position="CF",
            age=24,
            debut_age=20,
            peak_age=28,
            bats="R",
            throws="R",
            is_active=True,
            max_pot=80,
        )
        db.add(player)
        db.flush()

        home = get_or_create_national_team(db, usa)
        away = get_or_create_national_team(db, mexico)
        game = Game(
            season=2000,
            date=date(2000, 3, 10),
            home_team_id=home.id,
            away_team_id=away.id,
            home_score=0,
            away_score=0,
            status="scheduled",
            game_type="tournament",
            league_id=None,
        )
        db.add(game)
        db.flush()

        outcome = {
            "home_score": 3,
            "away_score": 1,
            "batter_box": {},
            "pitcher_box": {},
            "stat_deltas": {},
            "inning_scores": {"home": [0, 1, 2], "away": [1, 0, 0]},
            "nt_locks": [[player.id, usa.id]],
        }
        apply_simulated_game_outcome(db, game, outcome, flush=True)
        db.refresh(player)
        assert player.nt_locked_nation_id == usa.id
        assert game.status == "final"
    finally:
        db.rollback()
        db.close()


def test_club_lineup_does_not_emit_nt_locks() -> None:
    seed_database()
    db = SessionLocal()
    try:
        player = db.scalar(select(Player).where(Player.team_id.is_not(None)))
        assert player is not None and player.team_id is not None
        team = db.get(Team, player.team_id)
        assert team is not None and team.league_id is not None
        league = db.get(League, team.league_id)
        assert league is not None

        nt_locks: list[list[int]] = []
        build_lineup(db, team, league, 2000, date(2000, 4, 3), nt_locks=nt_locks)
        assert nt_locks == []
    finally:
        db.rollback()
        db.close()


def test_worker_persist_false_readonly_snapshot_completes(monkeypatch) -> None:
    """Worker-style persist=False on readonly VACUUM with unlocked NT roster; parent apply locks."""
    seed_database()
    live = SessionLocal()
    try:
        mexico = live.scalar(select(Nation).where(Nation.name == "Mexico"))
        usa = live.scalar(select(Nation).where(Nation.name == "USA"))
        assert mexico is not None and usa is not None
        usa_team, created = _dual_national_usa_pool(live, usa=usa, mexico=mexico)
        mexico_team = get_or_create_national_team(live, mexico)
        game = Game(
            season=2000,
            date=date(2000, 3, 11),
            home_team_id=usa_team.id,
            away_team_id=mexico_team.id,
            home_score=0,
            away_score=0,
            status="scheduled",
            game_type="tournament",
            league_id=None,
        )
        live.add(game)
        live.commit()
        game_id = game.id
        created_ids = [player.id for player in created]
        usa_id = usa.id
        snapshot = _snapshot_via_vacuum(live)
    finally:
        live.close()

    previous = get_active_db_path()
    monkeypatch.setenv("OOTP_SIM_WORKER_READONLY", "1")
    try:
        rebind_engine(snapshot, readonly=True)
        worker_db = SessionLocal()
        try:
            outcome = simulate_game(
                worker_db,
                game_id,
                write_logs=False,
                flush=False,
                persist=False,
            )
        finally:
            worker_db.close()
    finally:
        monkeypatch.delenv("OOTP_SIM_WORKER_READONLY", raising=False)
        rebind_engine(memory=True, checkpoint=False)
        if previous is not None and Path(previous).exists():
            rebind_engine(previous)

    assert outcome["status"] == "final"
    assert outcome.get("nt_locks"), "worker outcome must carry NT locks for the parent"

    parent = SessionLocal()
    try:
        game = parent.get(Game, game_id)
        assert game is not None and game.status == "scheduled"
        apply_simulated_game_outcome(parent, game, outcome, flush=True)
        parent.commit()

        locked_ids = {int(pair[0]) for pair in outcome["nt_locks"] if int(pair[1]) == usa_id}
        assert locked_ids
        for player_id in locked_ids:
            player = parent.get(Player, player_id)
            assert player is not None
            assert player.nt_locked_nation_id == usa_id
        # created_ids kept so the dual nationals used for locking are still reachable.
        assert created_ids
    finally:
        parent.close()
        try:
            snapshot.unlink(missing_ok=True)
        except OSError:
            pass
