"""SIM-310: club players on a World Cup roster cannot start, then return without a signing."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import (
    Game,
    GameLog,
    League,
    Nation,
    Player,
    Team,
    Tournament,
    TournamentEntry,
    TournamentStage,
    TransactionLog,
)
from backend.roster_fill import TARGET_ROSTER_SHAPE
from backend.sim.engine import build_lineup, simulate_game
from backend.sim.nt_duty import exclude_on_nt_duty, is_on_nt_duty

SEASON = 2099


def test_exclude_on_nt_duty_drops_callups_and_falls_back() -> None:
    home = SimpleNamespace(nt_duty_nation_id=None, name="Home")
    away = SimpleNamespace(nt_duty_nation_id=4, name="Away")
    assert exclude_on_nt_duty([home, away]) == [home]
    assert exclude_on_nt_duty([away]) == [away]


def _nation(db, name: str) -> Nation:
    row = Nation(name=name, abbreviation=name[:3].upper(), baseball_quality=5, population=1_000_000)
    db.add(row)
    db.flush()
    return row


def _player(db, *, team: Team | None, nation: Nation, position: str, name: str) -> Player:
    row = Player(
        name=name,
        team_id=team.id if team is not None else None,
        nation_id=nation.id,
        position=position,
        age=27,
        debut_age=22,
        peak_age=29,
        bats="R",
        throws="R",
        is_active=True,
        player_status="pro",
    )
    db.add(row)
    db.flush()
    return row


def _roster(db, team: Team, nation: Nation, prefix: str) -> list[Player]:
    return [
        _player(db, team=team, nation=nation, position=position, name=f"{prefix} {position} {index}")
        for index, position in enumerate(TARGET_ROSTER_SHAPE)
    ]


def _appearances(lineup, staff) -> set[int]:
    ids = {entry.player.id for entry in lineup}
    ids.add(staff.current.player.id)
    ids.update(entry.player.id for entry in staff.bullpen)
    ids.update(entry.player.id for entry in staff.bench)
    return ids


def test_world_cup_roster_blocks_club_start_then_returns_without_signing() -> None:
    token = uuid4().hex[:8]
    duty_name = f"Duty Land {token}"
    other_name = f"Other Land {token}"
    db = SessionLocal()
    try:
        duty = _nation(db, duty_name)
        other = _nation(db, other_name)
        league = League(
            name=f"Duty League {token}",
            abbreviation=f"D{token[:4]}".upper(),
            region="WORLD",
            type="Club",
            level="Pro",
            uses_dh=True,
            regulation_innings=1,
            tie_after_inning=1,
            tied_game_result="tie",
        )
        db.add(league)
        db.flush()
        club = Team(
            name=f"Duty Club {token}",
            nick_name="Nine",
            abbreviation=f"C{token[:3]}".upper(),
            league_id=league.id,
            country=other_name,
            city="Home City",
        )
        away = Team(
            name=f"Road Club {token}",
            nick_name="Road",
            abbreviation=f"R{token[:3]}".upper(),
            league_id=league.id,
            country=other_name,
            city="Road City",
        )
        national = Team(
            name=duty_name,
            nick_name="",
            abbreviation=f"N{token[:3]}".upper(),
            league_id=None,
            country=duty_name,
        )
        db.add_all([club, away, national])
        db.flush()

        _roster(db, club, other, "Club")
        _roster(db, away, other, "Road")
        ace = _player(db, team=club, nation=duty, position="SS", name=f"Ace Tanaka {token}")
        unsigned = _player(db, team=None, nation=duty, position="CF", name=f"Unsigned {token}")

        tournament = Tournament(
            name="World Cup",
            abbreviation="WC",
            type="international",
            team_source="national",
            season=SEASON,
            phase="intl_phase_i",
            status="in_progress",
            stage_count=1,
        )
        db.add(tournament)
        db.flush()
        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Groups",
            format="pool_play",
            status="in_progress",
        )
        db.add(stage)
        db.flush()
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=national.id,
                seed=1,
                status="active",
            )
        )
        db.flush()

        lineup, staff = build_lineup(db, club, league, SEASON, date(2099, 6, 1))
        assert ace.id not in _appearances(lineup, staff)
        assert ace.injury_days_remaining == 0
        assert is_on_nt_duty(ace)
        assert ace.nt_duty_status == f"with {duty_name}"
        assert ace.team_id == club.id
        assert not is_on_nt_duty(unsigned)

        callups = db.scalars(
            select(TransactionLog).where(
                TransactionLog.player_id == ace.id,
                TransactionLog.event_type == "call_up",
            )
        ).all()
        assert len(callups) == 1
        assert f"with {duty_name}" in callups[0].headline
        assert callups[0].team_id == club.id
        assert "salary" not in (callups[0].payload or {})

        build_lineup(db, club, league, SEASON, date(2099, 6, 2))
        callups_again = db.scalars(
            select(TransactionLog).where(
                TransactionLog.player_id == ace.id,
                TransactionLog.event_type == "call_up",
            )
        ).all()
        assert len(callups_again) == 1

        game = Game(
            league_id=league.id,
            home_team_id=club.id,
            away_team_id=away.id,
            date=date(2099, 6, 1),
            season=SEASON,
            status="scheduled",
            game_type="regular",
        )
        db.add(game)
        db.flush()
        simulate_game(db, game.id, write_logs=True)
        db.refresh(game)
        notes = (game.inning_scores or {}).get("availability_notes") or []
        assert any(ace.name in note and f"with {duty_name}" in note for note in notes)
        logs = db.scalars(select(GameLog).where(GameLog.game_id == game.id)).all()
        assert any(ace.name in (row.event_text or "") and f"with {duty_name}" in (row.event_text or "") for row in logs)

        tournament.status = "complete"
        db.flush()
        lineup_back, staff_back = build_lineup(db, club, league, SEASON, date(2099, 6, 3))
        db.refresh(ace)
        assert ace.team_id == club.id
        assert not is_on_nt_duty(ace)
        assert ace.nt_duty_status is None
        assert ace.id in _appearances(lineup_back, staff_back)

        moves = db.scalars(select(TransactionLog).where(TransactionLog.player_id == ace.id)).all()
        assert any(row.event_type == "nt_return" for row in moves)
        assert all(row.event_type not in {"sign", "fa_sign", "free_agent"} for row in moves)
        assert not any("free agent" in (row.headline or "").lower() for row in moves)
    finally:
        db.close()


def test_youth_tournament_does_not_call_up_club_players() -> None:
    token = uuid4().hex[:8]
    duty_name = f"Youth Land {token}"
    db = SessionLocal()
    try:
        duty = _nation(db, duty_name)
        league = League(
            name=f"Youth League {token}",
            abbreviation=f"Y{token[:4]}".upper(),
            region="WORLD",
            type="Club",
            level="Pro",
            uses_dh=True,
        )
        db.add(league)
        db.flush()
        club = Team(
            name=f"Youth Club {token}",
            nick_name="Youth",
            abbreviation=f"Y{token[:3]}".upper(),
            league_id=league.id,
            country=duty_name,
            city="Youth City",
        )
        national = Team(
            name=duty_name,
            nick_name="",
            abbreviation=f"V{token[:3]}".upper(),
            league_id=None,
            country=duty_name,
        )
        db.add_all([club, national])
        db.flush()
        _roster(db, club, duty, "Youth")
        tournament = Tournament(
            name=f"U18 Cup {token}",
            abbreviation="U18",
            type="international",
            team_source="national",
            season=SEASON,
            phase="intl_phase_i",
            status="in_progress",
            stage_count=1,
            age_band="u18",
            age_year=18,
        )
        db.add(tournament)
        db.flush()
        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Groups",
            format="pool_play",
            status="in_progress",
        )
        db.add(stage)
        db.flush()
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=national.id,
                status="active",
            )
        )
        db.flush()
        lineup, staff = build_lineup(db, club, league, SEASON, date(2099, 7, 1))
        flagged = [player for player in db.scalars(select(Player).where(Player.team_id == club.id)) if is_on_nt_duty(player)]
        assert flagged == []
        assert len(_appearances(lineup, staff)) >= 9
    finally:
        db.close()
