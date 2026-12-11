"""SIM-275 phase 3 soak: readonly persist=False for club + NT + tournament, then parent apply."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.exc import OperationalError

from backend.database import SessionLocal, get_active_db_path, rebind_engine
from backend.models import (
    Game,
    Nation,
    Player,
    PlayerSeasonStats,
    PlayerSkills,
    PlayerTournamentStats,
    Team,
    Tournament,
)
from backend.seed import seed_database
from backend.sim.engine import apply_simulated_game_outcome, simulate_game
from backend.sim.national_entries import get_or_create_national_team
from backend.sim.parallel_day import _snapshot_via_vacuum
from backend.roster_utils import active_players_for_team


def _club_teams_with_rosters(db) -> tuple[Team, Team]:
    teams = list(
        db.scalars(select(Team).where(Team.league_id.isnot(None)).order_by(Team.id).limit(12)).all()
    )
    usable: list[Team] = []
    for team in teams:
        if len(active_players_for_team(db, team)) >= 15:
            usable.append(team)
        if len(usable) >= 2:
            break
    assert len(usable) >= 2, "need two club teams with full rosters"
    return usable[0], usable[1]


def _strip_season_stats(db, players: list[Player], season: int) -> list[int]:
    """Delete season skills/stats so worker must stub and parent must create."""
    ids = [p.id for p in players]
    if not ids:
        return []
    db.execute(delete(PlayerSeasonStats).where(PlayerSeasonStats.player_id.in_(ids), PlayerSeasonStats.season == season))
    db.execute(delete(PlayerSkills).where(PlayerSkills.player_id.in_(ids), PlayerSkills.season == season))
    # Keep a prior-season skills row so stubs can copy grades (realistic missing-row path).
    for player in players:
        prior = db.scalar(
            select(PlayerSkills)
            .where(PlayerSkills.player_id == player.id, PlayerSkills.season < season)
            .order_by(PlayerSkills.season.desc())
            .limit(1)
        )
        if prior is not None:
            continue
        is_pitcher = player.position in {"SP", "RP", "CL"}
        db.add(
            PlayerSkills(
                player_id=player.id,
                season=season - 1,
                contact=None if is_pitcher else 70,
                power=None if is_pitcher else 70,
                eye=None if is_pitcher else 70,
                speed=None if is_pitcher else 70,
                velocity=70 if is_pitcher else None,
                control=70 if is_pitcher else None,
                stuff=70 if is_pitcher else None,
                stamina=70 if is_pitcher else None,
                defense=70,
                overall=70,
            )
        )
    db.flush()
    return ids


def _worker_simulate_then_parent_apply(
    monkeypatch,
    *,
    game_id: int,
    assert_outcome=None,
) -> dict:
    live = SessionLocal()
    try:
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
    assert outcome.get("stat_deltas")
    if assert_outcome is not None:
        assert_outcome(outcome)

    parent = SessionLocal()
    try:
        game = parent.get(Game, game_id)
        assert game is not None and game.status == "scheduled"
        apply_simulated_game_outcome(parent, game, outcome, flush=True)
        parent.commit()
        parent.refresh(game)
        assert game.status == "final"
        return outcome
    finally:
        parent.close()
        try:
            snapshot.unlink(missing_ok=True)
        except OSError:
            pass


def test_soak_club_missing_season_stats_readonly(monkeypatch) -> None:
    """Club regular game: missing season rows on snapshot → worker stubs → parent creates."""
    seed_database()
    season = 2000
    live = SessionLocal()
    try:
        home, away = _club_teams_with_rosters(live)
        home_players = active_players_for_team(live, home)[:12]
        away_players = active_players_for_team(live, away)[:12]
        stripped = _strip_season_stats(live, home_players + away_players, season)
        assert stripped
        game = Game(
            season=season,
            date=date(season, 6, 15),
            home_team_id=home.id,
            away_team_id=away.id,
            league_id=home.league_id,
            game_type="regular",
            status="scheduled",
            home_score=0,
            away_score=0,
        )
        live.add(game)
        live.commit()
        game_id = game.id
        stripped_ids = stripped
    finally:
        live.close()

    try:
        outcome = _worker_simulate_then_parent_apply(monkeypatch, game_id=game_id)
    except OperationalError as exc:
        raise AssertionError(f"club soak raised OperationalError: {exc}") from exc

    parent = SessionLocal()
    try:
        rows = list(
            parent.scalars(
                select(PlayerSeasonStats).where(
                    PlayerSeasonStats.season == season,
                    PlayerSeasonStats.player_id.in_(stripped_ids),
                )
            ).all()
        )
        assert rows, "parent apply must create missing player_season_stats"
        # At least one counting delta should have landed on a previously-missing row.
        delta_pids = {int(pid) for pid in outcome["stat_deltas"]}
        assert any(row.player_id in delta_pids and ((row.pa or 0) > 0 or (row.gs or 0) > 0 or float(row.ip or 0) > 0) for row in rows)
    finally:
        parent.close()


def test_soak_nt_missing_season_stats_readonly(monkeypatch) -> None:
    """NT game with unlocked dual nationals + missing season rows → locks + stats on parent."""
    seed_database()
    season = 2000
    live = SessionLocal()
    try:
        mexico = live.scalar(select(Nation).where(Nation.name == "Mexico"))
        usa = live.scalar(select(Nation).where(Nation.name == "USA"))
        assert mexico is not None and usa is not None
        usa_team = get_or_create_national_team(live, usa)
        mexico_team = get_or_create_national_team(live, mexico)

        created: list[Player] = []
        for index, position in enumerate(
            ["C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "DH", "SP", "SP", "RP", "CL"]
        ):
            is_pitcher = position in {"SP", "RP", "CL"}
            player = Player(
                name=f"SIM275 NT Dual {index}",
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
            live.add(player)
            live.flush()
            live.add(
                PlayerSkills(
                    player_id=player.id,
                    season=season - 1,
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
            created.append(player)
        live.flush()
        # Explicitly no season=2000 skills/stats for these dual nationals.
        created_ids = [p.id for p in created]
        live.execute(
            delete(PlayerSeasonStats).where(
                PlayerSeasonStats.player_id.in_(created_ids),
                PlayerSeasonStats.season == season,
            )
        )
        live.execute(
            delete(PlayerSkills).where(
                PlayerSkills.player_id.in_(created_ids),
                PlayerSkills.season == season,
            )
        )

        game = Game(
            season=season,
            date=date(season, 3, 12),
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
        usa_id = usa.id
    finally:
        live.close()

    def _check_locks(outcome: dict) -> None:
        assert outcome.get("nt_locks"), "NT soak must emit locks for parent"

    try:
        outcome = _worker_simulate_then_parent_apply(
            monkeypatch, game_id=game_id, assert_outcome=_check_locks
        )
    except OperationalError as exc:
        raise AssertionError(f"NT soak raised OperationalError: {exc}") from exc

    parent = SessionLocal()
    try:
        locked_ids = {int(pair[0]) for pair in outcome["nt_locks"] if int(pair[1]) == usa_id}
        assert locked_ids
        for player_id in locked_ids:
            player = parent.get(Player, player_id)
            assert player is not None
            assert player.nt_locked_nation_id == usa_id
        # Parent created season stats for at least the locked dual nationals who appeared.
        count = (
            parent.scalar(
                select(func.count())
                .select_from(PlayerSeasonStats)
                .where(
                    PlayerSeasonStats.season == season,
                    PlayerSeasonStats.player_id.in_(list(locked_ids)),
                )
            )
            or 0
        )
        assert count > 0
    finally:
        parent.close()


def test_soak_tournament_missing_pts_readonly(monkeypatch) -> None:
    """Tournament game with zero PTS rows + stripped season stubs → parent creates PTS."""
    seed_database()
    season = 2000
    live = SessionLocal()
    try:
        home, away = _club_teams_with_rosters(live)
        # Strip season rows so lineup stubs also exercise ensure_season no-write.
        stripped = _strip_season_stats(
            live,
            active_players_for_team(live, home)[:10] + active_players_for_team(live, away)[:10],
            season,
        )
        tournament = Tournament(
            name="SIM-275 Soak Cup",
            abbreviation="S275",
            season=season,
            type="playoffs",
            phase="postseason",
            status="in_progress",
            team_source="club",
        )
        live.add(tournament)
        live.flush()
        game = Game(
            season=season,
            date=date(season, 10, 5),
            home_team_id=home.id,
            away_team_id=away.id,
            tournament_id=tournament.id,
            game_type="tournament",
            status="scheduled",
            home_score=0,
            away_score=0,
        )
        live.add(game)
        live.execute(
            delete(PlayerTournamentStats).where(PlayerTournamentStats.tournament_id == tournament.id)
        )
        live.commit()
        game_id = game.id
        tournament_id = tournament.id
        assert stripped
    finally:
        live.close()

    def _check_tournament(outcome: dict) -> None:
        assert outcome.get("tournament_id") == tournament_id

    try:
        outcome = _worker_simulate_then_parent_apply(
            monkeypatch,
            game_id=game_id,
            assert_outcome=_check_tournament,
        )
    except OperationalError as exc:
        raise AssertionError(f"tournament soak raised OperationalError: {exc}") from exc

    parent = SessionLocal()
    try:
        rows = list(
            parent.scalars(
                select(PlayerTournamentStats).where(
                    PlayerTournamentStats.tournament_id == tournament_id
                )
            ).all()
        )
        assert rows, "parent apply must create player_tournament_stats"
        assert any(
            (row.pa or 0) > 0 or (row.ab or 0) > 0 or float(row.ip or 0) > 0 or (row.gs or 0) > 0
            for row in rows
        )
    finally:
        parent.close()
