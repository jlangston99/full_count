"""SIM-235: player milestones — detect, persist, news wire, player page, no dupes."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select, text

from backend.database import SessionLocal, engine, init_db
from backend.enums import MilestoneType
from backend.milestones import detect_game_milestones, detect_season_milestones_for_league
from backend.models import (
    Base,
    BoxScoreLinePlayer,
    Game,
    League,
    Player,
    PlayerMilestone,
    PlayerSeasonStats,
    SimulationResult,
    Team,
)
from fastapi.testclient import TestClient

from backend.main import app


def _wipe() -> None:
    init_db()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        Base.metadata.drop_all(bind=conn)
        conn.execute(text("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(bind=engine)
    from backend.database import _ensure_schema_upgrades

    _ensure_schema_upgrades()


def _seed_game_world(db):
    league = League(
        name="Milestone League",
        abbreviation="MSL",
        region="Europe",
        type="Club",
        level="1",
    )
    db.add(league)
    db.flush()
    home = Team(
        name="Alpha",
        nick_name="Aces",
        abbreviation="ALA",
        country="Germany",
        city="Berlin",
        league_id=league.id,
    )
    away = Team(
        name="Beta",
        nick_name="Bats",
        abbreviation="BET",
        country="Germany",
        city="Munich",
        league_id=league.id,
    )
    db.add_all([home, away])
    db.flush()
    pitcher = Player(
        name="Ace Arm",
        team_id=home.id,
        position="SP",
        age=28,
        debut_age=21,
        peak_age=29,
        bats="R",
        throws="R",
    )
    slugger = Player(
        name="Slugger One",
        team_id=home.id,
        position="1B",
        age=27,
        debut_age=22,
        peak_age=28,
        bats="R",
        throws="R",
    )
    db.add_all([pitcher, slugger])
    db.flush()
    game = Game(
        season=2000,
        date=date(2000, 4, 1),
        home_team_id=home.id,
        away_team_id=away.id,
        league_id=league.id,
        game_type="regular",
        status="final",
        home_score=3,
        away_score=0,
    )
    db.add(game)
    db.flush()
    db.commit()
    return league, home, away, pitcher, slugger, game


def test_no_hitter_persists_wire_and_dedupes() -> None:
    _wipe()
    db = SessionLocal()
    pitcher_id = None
    game_id = None
    try:
        _league, home, _away, pitcher, _slugger, game = _seed_game_world(db)
        pitcher_id = pitcher.id
        game_id = game.id
        db.add(
            BoxScoreLinePlayer(
                game_id=game.id,
                team_id=home.id,
                player_id=pitcher.id,
                is_pitcher=True,
                h=0,
                bb=1,
                so=12,
                ip=9.0,
                er=0,
                gs=1,
                w=1,
            )
        )
        db.add(
            PlayerSeasonStats(
                player_id=pitcher.id,
                season=2000,
                team_id=home.id,
                games=1,
                gs=1,
                ip=9.0,
                w=1,
                so=12,
                h=0,
                bb=1,
                er=0,
            )
        )
        db.commit()

        created = detect_game_milestones(db, game)
        db.commit()
        assert len(created) == 1
        assert created[0].milestone_type == MilestoneType.NO_HITTER

        rows = db.scalars(select(PlayerMilestone).where(PlayerMilestone.player_id == pitcher.id)).all()
        assert len(rows) == 1

        wires = db.scalars(select(SimulationResult).where(SimulationResult.result_type == "milestone")).all()
        assert len(wires) == 1
        assert "no-hitter" in wires[0].headline.lower()
        highlights = wires[0].payload.get("highlights") or []
        assert highlights[0].get("player_id") == pitcher.id
        assert highlights[0].get("game_id") == game.id

        # Replay must not spam.
        again = detect_game_milestones(db, game)
        db.commit()
        assert again == []
        assert db.scalars(select(PlayerMilestone)).all().__len__() == 1
        assert db.scalars(select(SimulationResult).where(SimulationResult.result_type == "milestone")).all().__len__() == 1
    finally:
        db.close()

    client = TestClient(app)
    listed = client.get(f"/api/players/{pitcher_id}/milestones")
    assert listed.status_code == 200
    body = listed.json()
    assert len(body) == 1
    assert body[0]["milestone_type"] == MilestoneType.NO_HITTER

    profile = client.get(f"/api/players/{pitcher_id}")
    assert profile.status_code == 200
    assert len(profile.json().get("milestones") or []) == 1

    news = client.get("/api/news?limit=20")
    assert news.status_code == 200
    milestone_items = [item for item in news.json() if item.get("type") == "milestone"]
    assert milestone_items
    assert milestone_items[0].get("player_id") == pitcher_id
    assert milestone_items[0].get("game_id") == game_id


def test_cycle_and_perfect_game() -> None:
    _wipe()
    db = SessionLocal()
    try:
        _league, home, _away, pitcher, slugger, game = _seed_game_world(db)
        db.add(
            BoxScoreLinePlayer(
                game_id=game.id,
                team_id=home.id,
                player_id=slugger.id,
                is_pitcher=False,
                ab=5,
                h=4,
                doubles=1,
                triples=1,
                hr=1,
                rbi=3,
            )
        )
        db.add(
            BoxScoreLinePlayer(
                game_id=game.id,
                team_id=home.id,
                player_id=pitcher.id,
                is_pitcher=True,
                h=0,
                bb=0,
                so=15,
                ip=9.0,
                er=0,
                gs=1,
                w=1,
            )
        )
        db.commit()

        created = detect_game_milestones(db, game)
        db.commit()
        types = {row.milestone_type for row in created}
        assert MilestoneType.CYCLE in types
        assert MilestoneType.PERFECT_GAME in types
        assert MilestoneType.NO_HITTER not in types
    finally:
        db.close()


def test_three_hr_and_twenty_k() -> None:
    _wipe()
    db = SessionLocal()
    try:
        _league, home, _away, pitcher, slugger, game = _seed_game_world(db)
        db.add(
            BoxScoreLinePlayer(
                game_id=game.id,
                team_id=home.id,
                player_id=slugger.id,
                is_pitcher=False,
                ab=5,
                h=3,
                hr=3,
                rbi=5,
            )
        )
        db.add(
            BoxScoreLinePlayer(
                game_id=game.id,
                team_id=home.id,
                player_id=pitcher.id,
                is_pitcher=True,
                h=4,
                bb=2,
                so=20,
                ip=9.0,
                er=1,
                gs=1,
                w=1,
            )
        )
        db.commit()
        types = {row.milestone_type for row in detect_game_milestones(db, game)}
        db.commit()
        assert MilestoneType.THREE_HR_GAME in types
        assert MilestoneType.TWENTY_K_GAME in types
    finally:
        db.close()


def test_career_300_hr_crossing() -> None:
    _wipe()
    db = SessionLocal()
    try:
        _league, home, _away, _pitcher, slugger, game = _seed_game_world(db)
        db.add(
            PlayerSeasonStats(
                player_id=slugger.id,
                season=1999,
                team_id=home.id,
                games=140,
                pa=600,
                ab=550,
                hits=160,
                hr=298,
            )
        )
        db.add(
            PlayerSeasonStats(
                player_id=slugger.id,
                season=2000,
                team_id=home.id,
                games=1,
                pa=4,
                ab=4,
                hits=2,
                hr=2,
            )
        )
        db.add(
            BoxScoreLinePlayer(
                game_id=game.id,
                team_id=home.id,
                player_id=slugger.id,
                is_pitcher=False,
                ab=4,
                h=2,
                hr=2,
            )
        )
        db.commit()
        created = detect_game_milestones(db, game)
        db.commit()
        assert any(row.milestone_type == MilestoneType.CAREER_300_HR for row in created)
        assert created[0].payload.get("career_hr") == 300
    finally:
        db.close()


def test_batting_triple_crown_at_season_end() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league, home, away, _pitcher, slugger, _game = _seed_game_world(db)
        other = Player(
            name="Other Guy",
            team_id=away.id,
            position="OF",
            age=26,
            debut_age=22,
            peak_age=28,
            bats="L",
            throws="L",
        )
        db.add(other)
        db.flush()
        db.add_all(
            [
                PlayerSeasonStats(
                    player_id=slugger.id,
                    season=2000,
                    team_id=home.id,
                    games=20,
                    pa=80,
                    ab=70,
                    hits=30,
                    hr=12,
                    rbi=40,
                    avg=0.429,
                ),
                PlayerSeasonStats(
                    player_id=other.id,
                    season=2000,
                    team_id=away.id,
                    games=20,
                    pa=80,
                    ab=70,
                    hits=20,
                    hr=8,
                    rbi=25,
                    avg=0.286,
                ),
            ]
        )
        db.commit()
        created = detect_season_milestones_for_league(db, league_id=league.id, season=2000)
        db.commit()
        assert len(created) == 1
        assert created[0].milestone_type == MilestoneType.BATTING_TRIPLE_CROWN
        assert created[0].player_id == slugger.id

        # Dedupe on second season-end pass.
        assert detect_season_milestones_for_league(db, league_id=league.id, season=2000) == []
    finally:
        db.close()
