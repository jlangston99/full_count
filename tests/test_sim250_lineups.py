"""SIM-250: daily lineups, platoon, pitching changes, and box order/positions."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from backend.database import SessionLocal
from backend.models import BoxScoreLinePlayer, Game, GameLog, League, Team
from backend.seed import seed_database
from backend.sim import manager_ai
from backend.sim.engine import PitchingStaffState, build_lineup, simulate_game


def _league_and_team(db):
    league = db.query(League).first()
    assert league is not None
    team = db.query(Team).filter(Team.league_id == league.id).first()
    assert team is not None
    return league, team


def test_platoon_bonus_prefers_opposite_hand() -> None:
    assert manager_ai.platoon_bonus("L", "R") > manager_ai.platoon_bonus("R", "R")
    assert manager_ai.platoon_bonus("S", "L") > 0


def test_build_lineup_assigns_order_and_positions() -> None:
    seed_database()
    db = SessionLocal()
    try:
        league, team = _league_and_team(db)
        lineup, staff = build_lineup(db, team, league, 2000, date(2000, 4, 3))
        assert len(lineup) == 9
        orders = [entry.batting_order for entry in lineup]
        assert orders == list(range(1, 10))
        positions = [entry.defensive_position for entry in lineup]
        assert all(positions)
        if league.uses_dh:
            assert "DH" in positions or any(entry.player.position == "DH" for entry in lineup)
        assert staff.current.player.position in {"SP", "RP", "CL"}
        assert staff.bullpen
    finally:
        db.close()


def test_build_lineup_varies_by_date_and_platoon() -> None:
    seed_database()
    db = SessionLocal()
    try:
        league, team = _league_and_team(db)
        day_a = date(2000, 4, 5)
        day_b = date(2000, 4, 12)
        lineup_a, _ = build_lineup(db, team, league, 2000, day_a, opponent_throws="R")
        lineup_b, _ = build_lineup(db, team, league, 2000, day_b, opponent_throws="R")
        lineup_l, _ = build_lineup(db, team, league, 2000, day_a, opponent_throws="L")
        ids_a = [entry.player.id for entry in lineup_a]
        ids_b = [entry.player.id for entry in lineup_b]
        ids_l = [entry.player.id for entry in lineup_l]
        hands_a = [entry.player.bats for entry in lineup_a]
        hands_l = [entry.player.bats for entry in lineup_l]
        assert ids_a != ids_b or ids_a != ids_l or hands_a != hands_l
    finally:
        db.close()


def test_should_hook_pitcher_on_high_workload() -> None:
    starter = SimpleNamespace(
        player=SimpleNamespace(id=1, position="SP", name="Starter"),
        skills=SimpleNamespace(stamina=40, overall=50),
    )
    reliever = SimpleNamespace(
        player=SimpleNamespace(id=2, position="CL", name="Closer"),
        skills=SimpleNamespace(stamina=30, overall=55),
    )
    staff = PitchingStaffState(team=SimpleNamespace(id=10), current=starter, bullpen=[reliever])
    staff.outs_recorded[1] = 18
    staff.hits_allowed[1] = 8
    staff.walks_allowed[1] = 4
    staff.runs_allowed[1] = 5
    should, early = manager_ai.should_hook_pitcher(staff, 6, -2)
    assert should is True
    assert early is True


def test_simulate_game_records_lineup_box_and_can_change_pitchers() -> None:
    seed_database()
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.status == "scheduled").first()
        if game is None:
            game = db.query(Game).first()
            assert game is not None
            game.status = "scheduled"
            game.home_score = 0
            game.away_score = 0
            game.inning_scores = None
            db.query(BoxScoreLinePlayer).filter(BoxScoreLinePlayer.game_id == game.id).delete()
            db.query(GameLog).filter(GameLog.game_id == game.id).delete()
            db.commit()

        result = simulate_game(db, game.id, write_logs=True, flush=True)
        assert result["status"] == "final"

        batters = (
            db.query(BoxScoreLinePlayer)
            .filter(BoxScoreLinePlayer.game_id == game.id, BoxScoreLinePlayer.is_pitcher.is_(False))
            .all()
        )
        assert batters
        assert any(getattr(line, "batting_order", 0) for line in batters)
        assert any(getattr(line, "defensive_position", "") for line in batters)

        pitchers = (
            db.query(BoxScoreLinePlayer)
            .filter(BoxScoreLinePlayer.game_id == game.id, BoxScoreLinePlayer.is_pitcher.is_(True))
            .all()
        )
        assert pitchers
        assert any(getattr(line, "entered_inning", 0) for line in pitchers)

        logs = db.query(GameLog).filter(GameLog.game_id == game.id).all()
        assert logs
        if len(pitchers) > 2:
            assert any("pitching change" in (log.event_text or "").lower() for log in logs)
    finally:
        db.close()
