"""SIM-291 Development 3.0 — injury, in-season bump, per-skill potential, age bands."""

from __future__ import annotations

import random
import time
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.database import Base
from backend.models import Player, PlayerSeasonStats, PlayerSkills, TransactionLog, WorldMeta
from backend.sim.development import (
    IN_SEASON_BUMP_POINTS,
    apply_in_season_bumps,
    assign_development_profile,
    develop_player,
    injury_extra_decline,
    injury_pt_factor,
    maybe_monthly_in_season_bumps,
)
from backend.sim.injuries import il_days_by_player
from tests.test_development_v2 import _hitter, _hitter_skills


def _skill_sum(developed: dict) -> int:
    return sum(value for key, value in developed.items() if key != "overall" and value is not None)


def test_injury_factor_shrinks_and_starts_at_one() -> None:
    assert injury_pt_factor(0) == 1.0
    assert injury_pt_factor(60) < injury_pt_factor(30) < 1.0
    assert injury_pt_factor(400) == injury_pt_factor(120)
    assert injury_pt_factor(120) < 0.6
    assert injury_extra_decline(0) == 0.0
    assert injury_extra_decline(10) == 0.0
    assert 0 < injury_extra_decline(90) <= 0.12


def test_il_season_develops_worse_than_same_healthy_season() -> None:
    player = _hitter(age=23, peak_age=29)
    skills = _hitter_skills(contact=48, power=48, eye=48, speed=48, defense=48, overall=48)
    healthy = 0
    injured = 0
    for seed in range(60):
        healthy += _skill_sum(
            develop_player(player, skills, 24, random.Random(seed), pt_multiplier=1.5, il_days=0)
        )
        injured += _skill_sum(
            develop_player(player, skills, 24, random.Random(seed), pt_multiplier=1.5, il_days=100)
        )
    assert injured < healthy


def test_youth_band_is_near_flat_versus_growth_band() -> None:
    youth = _hitter(age=16, peak_age=28)
    youth.debut_age = 15
    grown = _hitter(age=22, peak_age=28)
    skills = _hitter_skills()
    youth_move = 0
    grown_move = 0
    for seed in range(40):
        young = develop_player(youth, skills, 16, random.Random(seed), pt_multiplier=1.5)
        older = develop_player(grown, skills, 22, random.Random(seed), pt_multiplier=1.5)
        youth_move += abs((young["overall"] or 0) - (skills.overall or 0))
        grown_move += abs((older["overall"] or 0) - (skills.overall or 0))
    assert youth_move * 2 < grown_move


def test_growth_and_decline_shapes_diverge() -> None:
    skills = _hitter_skills(contact=45, power=45, eye=45, speed=45, defense=45, overall=45)
    early = _hitter(age=19, peak_age=30)
    late = _hitter(age=19, peak_age=30)
    early.growth_shape = "early"
    late.growth_shape = "late"
    early_sum = 0
    late_sum = 0
    for seed in range(50):
        early_sum += _skill_sum(develop_player(early, skills, 19, random.Random(seed), pt_multiplier=1.2))
        late_sum += _skill_sum(develop_player(late, skills, 19, random.Random(seed), pt_multiplier=1.2))
    assert early_sum > late_sum

    steady = _hitter(age=36, peak_age=29)
    steep = _hitter(age=36, peak_age=29)
    steady.decline_shape = "steady"
    steep.decline_shape = "steep"
    old_skills = _hitter_skills(contact=60, power=60, eye=58, speed=50, defense=55, overall=56)
    steady_sum = 0
    steep_sum = 0
    for seed in range(40):
        steady_sum += _skill_sum(develop_player(steady, old_skills, 36, random.Random(seed)))
        steep_sum += _skill_sum(develop_player(steep, old_skills, 36, random.Random(seed)))
    assert steep_sum < steady_sum


def test_per_skill_potential_caps_below_max_pot() -> None:
    player = _hitter(age=22, peak_age=29, max_pot=80)
    player.skill_pot = {"contact": 42, "power": 70, "eye": 70, "speed": 70, "defense": 70}
    skills = _hitter_skills(contact=40, power=40, eye=40, speed=40, defense=40, overall=40)
    for seed in range(25):
        developed = develop_player(player, skills, 23, random.Random(seed), pt_multiplier=1.5)
        assert developed["contact"] <= 42
        assert developed["power"] <= 70


def test_assign_profile_keeps_potential_between_current_and_max() -> None:
    player = _hitter(age=24, peak_age=29, max_pot=60)
    player.id = 17
    skills = _hitter_skills(contact=50, power=44, eye=41, speed=48, defense=46)
    assign_development_profile(player, skills)
    assert player.growth_shape in {"early", "steady", "late"}
    assert player.decline_shape in {"steady", "mid", "steep"}
    assert player.skill_pot["contact"] >= 50
    assert player.skill_pot["contact"] <= 60
    again = dict(player.skill_pot)
    assign_development_profile(player, skills)
    assert player.skill_pot == again


def _memory_db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)()


def _player(db, *, age=21, debut_age=21, contact=40) -> Player:
    player = Player(
        name="Bump Test",
        team_id=None,
        nation_id=None,
        position="CF",
        age=age,
        debut_age=debut_age,
        peak_age=28,
        bats="R",
        throws="R",
        is_active=True,
        max_pot=80,
        skill_pot={"contact": 70, "power": 70, "eye": 70, "speed": 70, "defense": 70},
    )
    db.add(player)
    db.flush()
    db.add(
        PlayerSkills(
            player_id=player.id,
            season=2001,
            contact=contact,
            power=40,
            eye=40,
            speed=40,
            defense=40,
            overall=40,
        )
    )
    return player


def test_il_days_come_from_injury_transactions() -> None:
    db = _memory_db()
    player = _player(db)
    db.add(
        TransactionLog(
            season=2001,
            event_type="injury",
            headline="IL",
            player_id=player.id,
            payload={"days": 28},
        )
    )
    db.add(
        TransactionLog(
            season=2001,
            event_type="injury",
            headline="IL again",
            player_id=player.id,
            payload={"days": 12},
        )
    )
    db.add(
        TransactionLog(
            season=2000,
            event_type="injury",
            headline="old",
            player_id=player.id,
            payload={"days": 40},
        )
    )
    db.flush()
    assert il_days_by_player(db, 2001, player.id)[player.id] == 40
    db.close()


def test_in_season_bump_is_capped_at_one_point_once() -> None:
    db = _memory_db()
    callup = _player(db, age=21, debut_age=21, contact=40)
    db.add(PlayerSeasonStats(player_id=callup.id, season=2001, team_id=None, pa=45, ip=0))
    veteran = _player(db, age=30, debut_age=22, contact=50)
    db.add(PlayerSeasonStats(player_id=veteran.id, season=2001, team_id=None, pa=80, ip=0))
    db.flush()

    first = apply_in_season_bumps(db, 2001)
    assert first["bumped"] == 1
    skills = db.query(PlayerSkills).filter_by(player_id=callup.id).one()
    assert skills.contact == 40 + IN_SEASON_BUMP_POINTS
    raised = [skills.contact, skills.power, skills.eye, skills.speed, skills.defense]
    assert sum(value - 40 for value in raised) == IN_SEASON_BUMP_POINTS

    second = apply_in_season_bumps(db, 2001)
    assert second["bumped"] == 0
    db.refresh(skills)
    assert skills.contact == 41
    db.close()


def test_heavy_playing_time_also_bumps_once() -> None:
    db = _memory_db()
    veteran = _player(db, age=30, debut_age=22, contact=44)
    db.add(PlayerSeasonStats(player_id=veteran.id, season=2001, team_id=None, pa=220, ip=0))
    db.flush()
    summary = apply_in_season_bumps(db, 2001)
    assert summary["bumped"] == 1
    db.close()


def test_monthly_bump_skips_roster_scan_inside_the_same_month(monkeypatch) -> None:
    """SIM-41: a league day in a month already stamped must not scan players."""
    db = _memory_db()
    db.add(WorldMeta(id=1, name="Test", kind="save", dev_bump_stamp="2001-06"))
    db.flush()
    called: list[int] = []
    monkeypatch.setattr(
        "backend.sim.development.apply_in_season_bumps",
        lambda *args, **kwargs: called.append(1),
    )
    skipped = maybe_monthly_in_season_bumps(db, 2001, date(2001, 6, 18))
    assert skipped["reason"] == "already_this_month"
    assert called == []

    started = time.perf_counter()
    for _ in range(300):
        maybe_monthly_in_season_bumps(db, 2001, date(2001, 6, 19))
    elapsed = time.perf_counter() - started
    assert elapsed < 0.5
    assert called == []
    db.close()
