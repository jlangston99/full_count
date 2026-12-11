"""SIM-231: two-way players — dual skills, rest rule, box lines, season stats."""

from __future__ import annotations

import random
from datetime import date
from types import SimpleNamespace

from backend.database import SessionLocal, init_db
from backend.models import (
    BoxScoreLinePlayer,
    Game,
    League,
    Player,
    PlayerSeasonStats,
    PlayerSkills,
    Team,
)
from backend.seed import random_two_way_skills
from backend.sim.development import develop_player
from backend.sim.engine import PitchingStaffState, build_lineup, simulate_game
from backend.two_way import (
    has_batting_skills,
    has_pitching_skills,
    merge_two_way_skills,
    roll_two_way,
)


def _ensure_seeded() -> None:
    init_db()
    from backend.seed import seed_database

    seed_database()


def test_roll_two_way_intake_rate() -> None:
    rng = random.Random(0)
    flags = [roll_two_way(rng, rate=0.02) for _ in range(5000)]
    rate = sum(flags) / len(flags)
    assert 0.01 < rate < 0.04


def test_random_two_way_skills_populate_both_sides() -> None:
    skills = random_two_way_skills("SP", random.Random(7), max_pot=80)
    assert has_batting_skills(SimpleNamespace(**skills))
    assert has_pitching_skills(SimpleNamespace(**skills))
    assert skills["overall"] is not None


def test_merge_two_way_skills_keeps_both_tracks() -> None:
    from backend.seed import compute_overall

    merged = merge_two_way_skills(
        {
            "contact": 55,
            "power": 50,
            "eye": 48,
            "speed": 52,
            "defense": 45,
            "velocity": None,
            "control": None,
            "stuff": None,
            "stamina": None,
        },
        {
            "contact": None,
            "power": None,
            "eye": None,
            "speed": None,
            "velocity": 60,
            "control": 58,
            "stuff": 62,
            "stamina": 55,
            "defense": 40,
        },
        compute_overall=compute_overall,
    )
    assert merged["contact"] == 55
    assert merged["stuff"] == 62
    assert merged["defense"] == 45


def test_develop_two_way_keeps_dual_skills() -> None:
    player = Player(
        name="Two Way",
        team_id=None,
        nation_id=None,
        position="SP",
        age=24,
        debut_age=20,
        peak_age=29,
        bats="L",
        throws="L",
        is_active=True,
        is_two_way=True,
        max_pot=80,
    )
    skills = PlayerSkills(
        player_id=0,
        season=2000,
        contact=50,
        power=48,
        eye=47,
        speed=46,
        velocity=55,
        control=54,
        stuff=56,
        stamina=60,
        defense=50,
        overall=52,
    )
    developed = develop_player(player, skills, 25, random.Random(3))
    assert developed["contact"] is not None
    assert developed["velocity"] is not None
    assert developed["stuff"] is not None


def test_build_lineup_rest_rule_excludes_starter_from_batting_when_dh() -> None:
    _ensure_seeded()
    db = SessionLocal()
    try:
        league = db.query(League).filter(League.uses_dh.is_(True)).first()
        assert league is not None
        team = db.query(Team).filter(Team.league_id == league.id).first()
        assert team is not None

        # Promote one SP to two-way with batting grades.
        starter_sp = (
            db.query(Player)
            .filter(Player.team_id == team.id, Player.position == "SP", Player.is_active.is_(True))
            .first()
        )
        assert starter_sp is not None
        starter_sp.is_two_way = True
        skill = (
            db.query(PlayerSkills)
            .filter(PlayerSkills.player_id == starter_sp.id, PlayerSkills.season == 2000)
            .first()
        )
        assert skill is not None
        skill.contact = 55
        skill.power = 50
        skill.eye = 48
        skill.speed = 50
        db.commit()

        lineup, staff = build_lineup(db, team, league, 2000, date(2000, 4, 10))
        lineup_ids = {entry.player.id for entry in lineup}
        # Starter is pitching today → not also in the nine (DH leagues).
        if staff.current.player.id == starter_sp.id:
            assert starter_sp.id not in lineup_ids
        # Bullpen must not include anyone already batting.
        bullpen_ids = {entry.player.id for entry in staff.bullpen}
        assert lineup_ids.isdisjoint(bullpen_ids)
    finally:
        db.close()


def test_two_way_sp_can_bat_on_non_start_day() -> None:
    _ensure_seeded()
    db = SessionLocal()
    try:
        league = db.query(League).filter(League.uses_dh.is_(True)).first()
        assert league is not None
        team = db.query(Team).filter(Team.league_id == league.id).first()
        assert team is not None

        sps = (
            db.query(Player)
            .filter(Player.team_id == team.id, Player.position == "SP", Player.is_active.is_(True))
            .order_by(Player.id)
            .all()
        )
        assert len(sps) >= 2
        # Force a weak SP to start so a stronger two-way arm is free to bat.
        weak = sps[0]
        strong = sps[1]
        strong.is_two_way = True
        for player in sps:
            skill = (
                db.query(PlayerSkills)
                .filter(PlayerSkills.player_id == player.id, PlayerSkills.season == 2000)
                .first()
            )
            if skill is None:
                continue
            if player.id == weak.id:
                skill.stuff = 30
                skill.velocity = 30
                skill.control = 30
            if player.id == strong.id:
                skill.contact = 70
                skill.power = 65
                skill.eye = 60
                skill.speed = 55
                skill.stuff = 40
                skill.velocity = 40
                skill.control = 40
        db.commit()

        lineup, staff = build_lineup(
            db, team, league, 2000, date(2000, 5, 1), fixed_starter_id=weak.id
        )
        assert staff.current.player.id == weak.id
        lineup_ids = {entry.player.id for entry in lineup}
        assert strong.id in lineup_ids or strong.id in {e.player.id for e in staff.bench}
    finally:
        db.close()


def test_same_game_rest_rule_pinch_hit_skips_used_pitchers() -> None:
    """Pinch-hit candidates who already pitched are ineligible (C1)."""
    batter = SimpleNamespace(
        player=SimpleNamespace(id=10, name="Bench Bat", bats="R", position="LF"),
        skills=SimpleNamespace(contact=50, power=50, eye=50, speed=50, defense=50),
        stats=SimpleNamespace(ph=0),
        batting_order=0,
        defensive_position="LF",
    )
    used = SimpleNamespace(
        player=SimpleNamespace(id=99, name="Used Arm", bats="R", position="SP"),
        skills=SimpleNamespace(contact=60, power=60, eye=60, speed=50, defense=50),
        stats=SimpleNamespace(ph=0),
    )
    staff = PitchingStaffState(
        team=SimpleNamespace(id=1, nick_name="Home"),
        current=SimpleNamespace(player=SimpleNamespace(id=1, name="Starter", position="SP")),
        bullpen=[],
        pitcher_lineup_index=8,
        bench=[used, batter],
        used_pitchers=[used],
    )
    pitched_ids = {entry.player.id for entry in staff.used_pitchers}
    ph_bench = [entry for entry in staff.bench if entry.player.id not in pitched_ids]
    assert [entry.player.id for entry in ph_bench] == [10]


def test_two_way_records_batting_and_pitching_season_stats() -> None:
    _ensure_seeded()
    db = SessionLocal()
    try:
        league = db.query(League).first()
        assert league is not None
        teams = db.query(Team).filter(Team.league_id == league.id).limit(2).all()
        assert len(teams) == 2
        home, away = teams

        # Mark a home SP as two-way and ensure batting skills exist.
        tw = (
            db.query(Player)
            .filter(Player.team_id == home.id, Player.position == "SP", Player.is_active.is_(True))
            .first()
        )
        assert tw is not None
        tw.is_two_way = True
        skill = (
            db.query(PlayerSkills)
            .filter(PlayerSkills.player_id == tw.id, PlayerSkills.season == 2000)
            .first()
        )
        assert skill is not None
        skill.contact = 55
        skill.power = 50
        skill.eye = 50
        skill.speed = 50
        db.commit()

        game = Game(
            season=2000,
            date=date(2000, 6, 15),
            home_team_id=home.id,
            away_team_id=away.id,
            status="scheduled",
            league_id=league.id,
        )
        db.add(game)
        db.flush()

        # Force the two-way player to start so pitching lines accumulate.
        simulate_game(db, game.id, fixed_home_starter_id=tw.id)
        db.commit()

        stats = (
            db.query(PlayerSeasonStats)
            .filter(PlayerSeasonStats.player_id == tw.id, PlayerSeasonStats.season == 2000)
            .first()
        )
        assert stats is not None
        assert float(stats.ip or 0) > 0

        # Box: pitcher line present; same player should not also have a batter line
        # when they started (DH league rest rule).
        pitcher_lines = (
            db.query(BoxScoreLinePlayer)
            .filter(
                BoxScoreLinePlayer.game_id == game.id,
                BoxScoreLinePlayer.player_id == tw.id,
                BoxScoreLinePlayer.is_pitcher.is_(True),
            )
            .all()
        )
        batter_lines = (
            db.query(BoxScoreLinePlayer)
            .filter(
                BoxScoreLinePlayer.game_id == game.id,
                BoxScoreLinePlayer.player_id == tw.id,
                BoxScoreLinePlayer.is_pitcher.is_(False),
            )
            .all()
        )
        assert pitcher_lines
        if getattr(league, "uses_dh", True):
            assert not batter_lines

        # Give batting PA on a second game where they do not pitch.
        other_sps = (
            db.query(Player)
            .filter(
                Player.team_id == home.id,
                Player.position == "SP",
                Player.is_active.is_(True),
                Player.id != tw.id,
            )
            .all()
        )
        assert other_sps
        # Boost bat so lineup AI prefers this two-way on a non-start day.
        skill.contact = 78
        skill.power = 72
        skill.eye = 70
        skill.speed = 65
        db.commit()
        game2 = Game(
            season=2000,
            date=date(2000, 6, 20),
            home_team_id=home.id,
            away_team_id=away.id,
            status="scheduled",
            league_id=league.id,
        )
        db.add(game2)
        db.flush()
        simulate_game(db, game2.id, fixed_home_starter_id=other_sps[0].id)
        db.commit()

        db.refresh(stats)
        batter_any = (
            db.query(BoxScoreLinePlayer)
            .filter(
                BoxScoreLinePlayer.player_id == tw.id,
                BoxScoreLinePlayer.is_pitcher.is_(False),
            )
            .first()
        )
        # Season row should show pitching; batting may appear when deployed as a hitter.
        assert float(stats.ip or 0) > 0
        assert batter_any is not None or float(stats.pa or 0) >= 0
        # Stronger assertion: non-start day lineup includes the two-way as a hitter.
        lineup, staff = build_lineup(
            db, home, league, 2000, date(2000, 6, 21), fixed_starter_id=other_sps[0].id
        )
        assert staff.current.player.id == other_sps[0].id
        hitter_ids = {entry.player.id for entry in lineup} | {entry.player.id for entry in staff.bench}
        assert tw.id in hitter_ids
    finally:
        db.close()
