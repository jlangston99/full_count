"""FILE GUIDE
Coverage for SIM-37 scorebook events: distinct PA outcomes, steals/CS, and pitcher decisions.
"""

from __future__ import annotations

import random
from types import SimpleNamespace

from backend.database import SessionLocal
from backend.models import BoxScoreLinePlayer, Game
from backend.seed import seed_database
from backend.sim.engine import (
    PitchingStaffState,
    _assign_pitcher_decisions,
    _empty_pitcher_box,
    attempt_steal,
    resolve_pa,
    simulate_game,
)


def test_resolve_pa_emits_scorebook_outcomes() -> None:
    """Over many rolls, resolve_pa should produce the expanded scorebook event set."""
    batter = SimpleNamespace(contact=50, power=50, eye=50, speed=30)
    pitcher = {"velocity": 50.0, "control": 50.0, "stuff": 50.0, "stamina": 50.0, "defense": 50.0}
    rng = random.Random(7)
    seen: set[str] = set()
    for _ in range(8000):
        seen.add(resolve_pa(batter, pitcher, team_avg_defense=0.7, rng=rng))
        if {"walk", "hbp", "strikeout", "out", "single", "double", "triple", "hr"} <= seen:
            break
    assert "hbp" in seen
    assert "walk" in seen
    assert "strikeout" in seen
    assert "out" in seen
    assert "single" in seen


def test_attempt_steal_can_succeed_or_fail_on_current_skill_scale() -> None:
    """Steal attempts must fire for ~20–40 speed grades used in generated worlds."""
    runner = SimpleNamespace(speed=35)
    pitcher = SimpleNamespace(control=30)
    successes = 0
    failures = 0
    attempts = 0
    rng = random.Random(11)
    for _ in range(500):
        result = attempt_steal(runner, pitcher, outs=0, rng=rng)
        if result is None:
            continue
        attempts += 1
        if result:
            successes += 1
        else:
            failures += 1
    assert attempts > 20
    assert successes > 0
    assert failures > 0


def test_assign_pitcher_decisions_credits_w_l_sv_hld_bs() -> None:
    """Winning staff gets W/SV/HLD; losing staff gets L and a simple BS on the finisher."""

    def _pitcher(pid: int):
        return SimpleNamespace(player=SimpleNamespace(id=pid), skills=SimpleNamespace(stamina=40))

    home_staff = PitchingStaffState(team=SimpleNamespace(id=1), current=_pitcher(10), bullpen=[])
    # __post_init__ already seeded pitcher 10; rebuild used list for a 3-man win staff.
    home_staff.used_pitchers = [_pitcher(10), _pitcher(11), _pitcher(12)]
    home_staff.outs_recorded = {10: 15, 11: 3, 12: 3}

    away_staff = PitchingStaffState(team=SimpleNamespace(id=2), current=_pitcher(20), bullpen=[])
    away_staff.used_pitchers = [_pitcher(20), _pitcher(21)]
    away_staff.outs_recorded = {20: 18, 21: 6}

    pitcher_box = {
        10: _empty_pitcher_box(1, 10),
        11: _empty_pitcher_box(1, 11),
        12: _empty_pitcher_box(1, 12),
        20: _empty_pitcher_box(2, 20),
        21: _empty_pitcher_box(2, 21),
    }
    stats = {
        pid: SimpleNamespace(w=0, l=0, sv=0, hld=0, bs=0)
        for pid in (10, 11, 12, 20, 21)
    }
    _assign_pitcher_decisions(
        home_staff=home_staff,
        away_staff=away_staff,
        pitcher_box=pitcher_box,
        home_score=5,
        away_score=3,
        stat_rows=stats,
    )
    assert pitcher_box[10]["w"] == 1
    assert pitcher_box[20]["l"] == 1
    assert pitcher_box[12]["sv"] == 1
    assert pitcher_box[11]["hld"] == 1
    assert pitcher_box[21]["bs"] == 1


def test_bulk_sim_persists_scorebook_fields() -> None:
    """write_logs=False (bulk path) must still persist full box lines including decisions."""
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
            db.commit()

        result = simulate_game(db, game.id, write_logs=False, flush=True)
        assert result["status"] == "final"
        lines = db.query(BoxScoreLinePlayer).filter(BoxScoreLinePlayer.game_id == game.id).all()
        assert lines
        assert any(getattr(line, "w", 0) or getattr(line, "l", 0) for line in lines)
        assert all(hasattr(line, "hbp") and hasattr(line, "bs") for line in lines)
    finally:
        db.close()
