"""SIM-314: large season, tournament, and Big XII slates use one simulate_games_batch."""

from __future__ import annotations

import os
from datetime import date, timedelta

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import (
    BoxScoreLinePlayer,
    CurrentSeasonState,
    Game,
    GamePlayArchive,
    Team,
    TournamentGame,
    TournamentGroup,
    TournamentStage,
)
from backend.seed import reset_database, seed_database
from backend.sim.calendar import large_slate_batch, large_slate_batch_kwargs, simulate_next_day
from backend.sim.engine import simulate_games_batch
from backend.sim.parallel_day import _MIN_GAMES_FOR_PARALLEL, day_worker_count
from backend.sim.tournament_engine import simulate_pool_stage


def test_parallel_floor_stays_eight_and_large_slates_opt_into_batch(monkeypatch) -> None:
    """Do not lower the 8-game floor. A 6-game round stays sequential; a full table does not."""
    monkeypatch.delenv("OOTP_SIM_DAY_WORKERS", raising=False)
    assert _MIN_GAMES_FOR_PARALLEL == 8
    assert day_worker_count(6) == 1
    assert day_worker_count(7) == 1
    cpus = os.cpu_count() or 1
    if cpus > 1:
        assert day_worker_count(66) > 1
        assert day_worker_count(132) > 1

    assert large_slate_batch_kwargs("next_round")["pool"] is False
    assert large_slate_batch_kwargs("next_round")["league"] is None
    assert large_slate_batch_kwargs("end_stage")["pool"] is True
    assert large_slate_batch_kwargs("end_tournament")["pool"] is True
    assert large_slate_batch_kwargs("end_season") == {
        "pool": False,
        "league": "rest",
        "date_cap": None,
    }
    assert large_slate_batch_kwargs("midseason")["league"] == "midseason"
    assert large_slate_batch_kwargs(full_season=True)["league"] == "rest"


def _twelve_team_table(db, *, games_per_pair: int, name: str):
    teams = list(
        db.scalars(select(Team).where(Team.league_id.isnot(None)).order_by(Team.id).limit(12)).all()
    )
    assert len(teams) == 12
    tournament = create_tournament_from_payload(
        db,
        {
            "name": name,
            "abbreviation": name[:6],
            "type": "international",
            "team_source": "club",
            "season": 2000,
            "phase": "preseason_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Table",
                    "format": "round_robin",
                    "config": {
                        "groups": [{"name": "Table"}],
                        "games_per_pair": games_per_pair,
                    },
                    "groups": [{"name": "Table"}],
                }
            ],
        },
    )
    stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
    assert stage is not None
    group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
    assert group is not None
    from backend.models import TournamentEntry

    for seed, team in enumerate(teams, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                group_id=group.id,
                team_id=team.id,
                seed=seed,
                status="active",
            )
        )
    db.flush()
    return stage


def _finalizing_batch(calls: list[int]):
    def fake_batch(db, games, rng=None, *, write_logs=True, flush=True, cache=None):  # noqa: ARG001
        calls.append(len(games))
        for game in games:
            game.status = "final"
            game.home_score = 4
            game.away_score = 2
        db.flush()
        return [{"game_id": game.id, "status": "final"} for game in games]

    return fake_batch


def test_large_round_robin_slate_is_one_batch_including_six_game_rounds(monkeypatch) -> None:
    """A 12-team table batches every remaining round, including rounds of only 6 games."""
    reset_database()
    seed_database()
    calls: list[int] = []
    monkeypatch.setattr(
        "backend.sim.tournament_engine.simulate_games_batch",
        _finalizing_batch(calls),
    )
    db = SessionLocal()
    try:
        one_round = _twelve_team_table(db, games_per_pair=1, name="Six Game Rounds")
        payload = simulate_pool_stage(db, one_round.id, write_logs=False)
        assert calls == [6]
        assert payload.get("batched_slate") is not True
        later = db.scalars(
            select(TournamentGame).where(
                TournamentGame.stage_id == one_round.id,
                TournamentGame.round_number > 1,
            )
        ).all()
        assert later == []

        six_game_rounds = _twelve_team_table(db, games_per_pair=1, name="Full Six Game Slate")
        db.info["batch_pool_slate"] = True
        payload = simulate_pool_stage(db, six_game_rounds.id, write_logs=False)
        assert calls == [6, 66]
        assert payload["batched_slate"] is True
        assert payload["games"] == 66
        assert payload["status"] == "complete"
        db.refresh(six_game_rounds)
        assert six_game_rounds.status == "complete"
        rounds = {
            row.round_number
            for row in db.scalars(
                select(TournamentGame).where(TournamentGame.stage_id == six_game_rounds.id)
            ).all()
        }
        assert rounds == set(range(1, 12))

        double_rr = _twelve_team_table(db, games_per_pair=2, name="Big XII Table")
        payload = simulate_pool_stage(db, double_rr.id, write_logs=False)
        assert calls == [6, 66, 132]
        assert payload["games"] == 132
        assert payload["batched_slate"] is True
        assert payload["status"] == "complete"
    finally:
        db.close()


def test_small_league_days_chunk_into_one_slate_and_fat_days_stay_one_day(monkeypatch) -> None:
    """Rest-of-season chunks sub-floor days. A day that already clears the floor is not merged."""
    reset_database()
    seed_database()
    calls: list[list[date]] = []

    def fake_batch(db, games, rng=None, *, write_logs=True, flush=True, cache=None):  # noqa: ARG001
        calls.append(sorted({game.date for game in games}))
        for game in games:
            game.status = "final"
            game.home_score = 2
            game.away_score = 1
        db.flush()
        return [{"game_id": game.id, "status": "final"} for game in games]

    monkeypatch.setattr("backend.sim.calendar.simulate_games_batch", fake_batch)
    db = SessionLocal()
    try:
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        for game in db.scalars(
            select(Game).where(Game.game_type == "regular", Game.status == "scheduled")
        ).all():
            game.status = "final"
        teams = list(
            db.scalars(select(Team).where(Team.league_id.isnot(None)).order_by(Team.id).limit(4)).all()
        )
        assert len(teams) >= 4
        origin = date(2099, 6, 1)

        def add_game(day_offset: int, home: Team, away: Team) -> None:
            db.add(
                Game(
                    league_id=home.league_id,
                    home_team_id=home.id,
                    away_team_id=away.id,
                    date=origin + timedelta(days=day_offset),
                    season=state.season,
                    home_score=0,
                    away_score=0,
                    status="scheduled",
                    game_type="regular",
                )
            )

        for offset in range(3):
            add_game(offset, teams[0], teams[1])
            add_game(offset, teams[2], teams[3])
            add_game(offset, teams[0], teams[2])
        state.current_phase = "league"
        state.current_date = origin
        state.phase_day = 1
        state.paused_for_review = False
        db.flush()

        with large_slate_batch(db, league="rest"):
            simulate_next_day(db, bulk=True)
        assert len(calls) == 1
        assert calls[0] == [origin, origin + timedelta(days=1), origin + timedelta(days=2)]

        calls.clear()
        fat = origin + timedelta(days=10)
        for index in range(8):
            home = teams[index % 2]
            away = teams[2 + (index % 2)]
            add_game(10, home, away)
        add_game(11, teams[0], teams[1])
        state.current_date = fat
        db.flush()
        with large_slate_batch(db, league="rest"):
            simulate_next_day(db, bulk=True)
        assert calls == [[fat]]
    finally:
        db.close()


def test_simulate_games_batch_keeps_box_and_plate_appearances() -> None:
    """Batch sim still stores a box and a play-by-play archive. Never score-only."""
    reset_database()
    seed_database()
    db = SessionLocal()
    try:
        games = list(
            db.scalars(
                select(Game).where(Game.status == "scheduled", Game.game_type == "regular").limit(2)
            ).all()
        )
        assert len(games) == 2
        game_ids = [game.id for game in games]
        results = simulate_games_batch(db, games, write_logs=False, flush=True)
        assert len(results) == 2
        for game_id in game_ids:
            game = db.get(Game, game_id)
            assert game is not None
            assert game.status == "final"
            lines = list(
                db.scalars(select(BoxScoreLinePlayer).where(BoxScoreLinePlayer.game_id == game_id)).all()
            )
            assert lines
            plate_appearances = sum(int(line.ab or 0) + int(line.bb or 0) + int(line.hbp or 0) + int(line.sf or 0) for line in lines)
            assert plate_appearances > 0
            archive = db.get(GamePlayArchive, game_id)
            assert archive is not None
    finally:
        db.close()
