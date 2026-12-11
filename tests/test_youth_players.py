"""SIM-229 younger players — age-15 intake, amateur pool, flat 15–18, cap 60, no U15."""

from __future__ import annotations

import random

import pytest
from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import Nation, Player, PlayerSeasonStats, PlayerSkills
from backend.names_parser import get_name_generator
from backend.sim.career_curve import (
    MAX_PLAYER_AGE,
    MIN_PLAYER_AGE,
    PRE_DRAFT_MAX_AGE,
    amateurs_per_age_year,
    youth_event_max_age,
    youth_events_for_age,
)
from backend.sim.development import (
    DECLINE_SHAPES,
    GROWTH_SHAPES,
    _create_player_with_skills,
    develop_player,
    run_development_pass,
)
from backend.sim.youth_players import (
    amateur_directory_rows,
    amateurs_for_youth_event,
    backfill_amateur_pools,
    run_youth_intake,
)


def _hitter(*, age: int, peak_age: int = 29) -> Player:
    return Player(
        name="Youth Curve",
        position="SS",
        age=age,
        debut_age=MIN_PLAYER_AGE,
        peak_age=peak_age,
        bats="R",
        throws="R",
        is_active=True,
        is_two_way=False,
        max_pot=70,
        player_status="amateur",
        growth_shape="steady",
        decline_shape="mid",
    )


def _skills() -> PlayerSkills:
    return PlayerSkills(
        player_id=0,
        season=2000,
        contact=30,
        power=30,
        eye=30,
        speed=30,
        velocity=None,
        control=None,
        stuff=None,
        stamina=None,
        defense=30,
        overall=30,
    )


def test_pool_size_stays_between_30_and_80() -> None:
    assert amateurs_per_age_year(population=0, baseball_quality=0) == 30
    assert amateurs_per_age_year(population=1_000_000, baseball_quality=0) == 30
    assert amateurs_per_age_year(population=1_000_000_000, baseball_quality=0) == 80
    for pop, quality in ((500_000, 1), (12_000_000, 4), (80_000_000, 6), (400_000_000, 2)):
        size = amateurs_per_age_year(population=pop, baseball_quality=quality)
        assert 30 <= size <= 80


def test_no_u15_event_and_u18_is_the_youngest() -> None:
    with pytest.raises(ValueError, match="U18"):
        youth_event_max_age("U15")
    assert youth_event_max_age("U18") == 18
    assert youth_event_max_age("u21") == 21
    assert youth_events_for_age(15) == ["U18", "U21"]
    assert "U15" not in youth_events_for_age(15)
    assert youth_events_for_age(19) == ["U21"]
    assert youth_events_for_age(22) == []


def test_ages_15_through_18_barely_move() -> None:
    player = _hitter(age=16)
    skills = _skills()
    contact_deltas = []
    for seed in range(40):
        developed = develop_player(player, skills, 16, random.Random(seed), pt_multiplier=1.0)
        for name in ("contact", "power", "eye", "speed", "defense"):
            delta = (developed[name] or 0) - 30
            assert abs(delta) <= 1
        contact_deltas.append((developed["contact"] or 0) - 30)
    assert abs(sum(contact_deltas) / len(contact_deltas)) < 0.5


def test_create_refuses_age_under_15() -> None:
    db = SessionLocal()
    try:
        with pytest.raises(ValueError, match="15"):
            _create_player_with_skills(
                db,
                name="Too Young",
                team_id=None,
                nation_id=None,
                secondary_nation_id=None,
                position="SS",
                age=14,
                debut_age=14,
                peak_age=28,
                bats="R",
                throws="R",
                is_two_way=False,
                max_pot=40,
                season=2000,
                skills={"contact": 25, "power": 25, "eye": 25, "speed": 25, "defense": 25, "overall": 25},
                player_status="amateur",
                write_season_stats=False,
            )
    finally:
        db.rollback()
        db.close()


def _insert_real_nations(db, limit: int = 1) -> list[Nation]:
    generator = get_name_generator()
    generator.ensure_loaded()
    profiles = sorted(generator.nations.values(), key=lambda item: item.name)[:limit]
    rows = []
    for profile in profiles:
        existing = db.scalar(select(Nation).where(Nation.name == profile.name))
        if existing is not None:
            rows.append(existing)
            continue
        row = Nation(
            name=profile.name,
            abbreviation=(profile.abbreviation or "YY")[:12],
            population=8_000_000,
            baseball_quality=3,
        )
        db.add(row)
        rows.append(row)
    db.flush()
    return rows


def test_intake_is_age_15_unsigned_and_idempotent(monkeypatch) -> None:
    monkeypatch.setattr(
        "backend.sim.youth_players.amateurs_per_age_year",
        lambda **kwargs: 4,
    )
    db = SessionLocal()
    try:
        nations = _insert_real_nations(db, limit=2)
        first = run_youth_intake(db, 2000, random.Random(229))
        assert first["created"] == 8
        players = db.scalars(select(Player).where(Player.player_status == "amateur")).all()
        assert len(players) == 8
        nation_ids = {nation.id for nation in nations}
        for player in players:
            assert player.age == MIN_PLAYER_AGE
            assert player.age >= MIN_PLAYER_AGE
            assert player.team_id is None
            assert player.player_status == "amateur"
            assert player.is_active is True
            assert player.nation_id in nation_ids
            assert player.debut_age == MIN_PLAYER_AGE
            assert player.growth_shape in GROWTH_SHAPES
            assert player.decline_shape in DECLINE_SHAPES
            assert db.scalar(
                select(PlayerSeasonStats.id).where(PlayerSeasonStats.player_id == player.id)
            ) is None
        by_nation: dict[int, int] = {}
        for player in players:
            by_nation[player.nation_id] = by_nation.get(player.nation_id, 0) + 1
        assert set(by_nation) == nation_ids
        assert all(count == 4 for count in by_nation.values())
        second = run_youth_intake(db, 2000, random.Random(230))
        assert second["created"] == 0
    finally:
        db.rollback()
        db.close()


def test_backfill_covers_pre_draft_window_and_u18_pool(monkeypatch) -> None:
    monkeypatch.setattr(
        "backend.sim.youth_players.amateurs_per_age_year",
        lambda **kwargs: 2,
    )
    db = SessionLocal()
    try:
        nation = _insert_real_nations(db, limit=1)[0]
        summary = backfill_amateur_pools(db, 2000, random.Random(7))
        assert summary["created"] == 2 * (PRE_DRAFT_MAX_AGE - MIN_PLAYER_AGE + 1)
        ages = {
            age: 0
            for age in range(MIN_PLAYER_AGE, PRE_DRAFT_MAX_AGE + 1)
        }
        for player in db.scalars(select(Player).where(Player.nation_id == nation.id)).all():
            assert player.team_id is None
            assert player.player_status == "amateur"
            assert player.age >= MIN_PLAYER_AGE
            ages[player.age] += 1
        assert ages == {age: 2 for age in range(15, 21)}
        u18 = amateurs_for_youth_event(db, "U18")
        u21 = amateurs_for_youth_event(db, "U21")
        assert {player.age for player in u18} <= {15, 16, 17, 18}
        assert 15 in {player.age for player in u18}
        assert 19 not in {player.age for player in u18}
        assert {player.age for player in u21} <= set(range(15, 22))
        with pytest.raises(ValueError, match="U15"):
            amateurs_for_youth_event(db, "U15")
        rows = amateur_directory_rows(db, nation_id=nation.id, age=15)
        assert rows
        assert all(row["team_id"] is None for row in rows)
        assert all("U15" not in row["youth_events"] for row in rows)
        assert all(row["overall"] is not None for row in rows)
        assert all(row["overall"] <= 45 for row in rows)
    finally:
        db.rollback()
        db.close()


def test_age_ceiling_is_60_even_when_retirement_is_postponed() -> None:
    db = SessionLocal()
    try:
        player = Player(
            name="Ceiling Test",
            position="DH",
            age=MAX_PLAYER_AGE,
            debut_age=21,
            peak_age=29,
            bats="R",
            throws="R",
            is_active=True,
            player_status="pro",
            retirement_postponed_until_season=9999,
            max_pot=50,
        )
        db.add(player)
        db.flush()
        db.add(
            PlayerSkills(
                player_id=player.id,
                season=2000,
                contact=40,
                power=40,
                eye=40,
                speed=40,
                defense=40,
                overall=40,
            )
        )
        db.flush()
        run_development_pass(db, 2000, random.Random(1), only_player_ids={player.id})
        assert player.age == MAX_PLAYER_AGE
        assert player.is_active is False
        assert player.retired_season == 2001
    finally:
        db.rollback()
        db.close()
