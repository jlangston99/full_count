"""SIM-240: Hall of Fame — eligibility wait, formula induction, API, player plaque."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from backend.database import SessionLocal, engine, init_db
from backend.enums import SeasonAwardType
from backend.hall_of_fame import (
    HOF_CONFIG,
    HOF_FORMULA_DOCS,
    is_eligible,
    run_hall_of_fame_induction,
    score_player,
)
from backend.main import app
from backend.models import (
    Base,
    HallOfFameInductee,
    Player,
    PlayerSeasonStats,
    SeasonAward,
    SimulationResult,
    Team,
)


client = TestClient(app)


def _wipe() -> None:
    init_db()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        Base.metadata.drop_all(bind=conn)
        conn.execute(text("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(bind=engine)
    from backend.database import _ensure_schema_upgrades

    _ensure_schema_upgrades()


def test_eligibility_wait_years() -> None:
    wait = int(HOF_CONFIG["wait_years"])
    assert is_eligible(retired_season=None, class_season=2010) is False
    assert is_eligible(retired_season=2005, class_season=2005 + wait - 1) is False
    assert is_eligible(retired_season=2005, class_season=2005 + wait) is True


def test_great_career_inducts_after_wait() -> None:
    _wipe()
    with SessionLocal() as db:
        team = Team(
            name="Cooperstown",
            nick_name="Legends",
            abbreviation="COP",
            city="Cooperstown",
            country="USA",
        )
        db.add(team)
        db.flush()

        great = Player(
            name="Slugger Legend",
            team_id=team.id,
            position="1B",
            age=42,
            debut_age=22,
            peak_age=28,
            bats="R",
            throws="R",
            is_active=False,
            retired_season=2000,
        )
        scrub = Player(
            name="Bench Warmer",
            team_id=team.id,
            position="OF",
            age=38,
            debut_age=24,
            peak_age=28,
            bats="R",
            throws="R",
            is_active=False,
            retired_season=2000,
        )
        db.add_all([great, scrub])
        db.flush()

        # Synthetic great career — clears min_points without awards.
        for season in range(1990, 2000):
            db.add(
                PlayerSeasonStats(
                    player_id=great.id,
                    season=season,
                    team_id=team.id,
                    games=150,
                    pa=600,
                    ab=540,
                    hits=180,
                    hr=35,
                    rbi=110,
                    sb=5,
                    ops_plus=140,
                )
            )
            db.add(
                PlayerSeasonStats(
                    player_id=scrub.id,
                    season=season,
                    team_id=team.id,
                    games=40,
                    pa=80,
                    ab=70,
                    hits=15,
                    hr=1,
                    rbi=5,
                    sb=0,
                    ops_plus=70,
                )
            )

        db.add(
            SeasonAward(
                slot_key=f"league:1:1995:mvp:",
                league_id=None,
                tournament_id=None,
                season=1995,
                award_type=SeasonAwardType.MVP,
                position="",
                player_id=great.id,
                team_id=team.id,
                formula_snapshot={"score": 99},
            )
        )
        db.commit()
        great_id = great.id
        scrub_id = scrub.id

        points, snapshot = score_player(db, great)
        assert points >= float(HOF_CONFIG["min_points"])
        assert snapshot["components"]["awards"] >= 25
        scrub_points, _ = score_player(db, scrub)
        assert scrub_points < float(HOF_CONFIG["min_points"])

        wait = int(HOF_CONFIG["wait_years"])
        early = run_hall_of_fame_induction(db, class_season=2000 + wait - 1, announce=False)
        assert early["inducted"] == []
        assert early.get("skipped") is False or early["eligible_count"] == 0

        # Wipe any early empty class marker — induction stores nothing when empty.
        assert db.scalar(select(HallOfFameInductee).limit(1)) is None

        result = run_hall_of_fame_induction(db, class_season=2000 + wait, announce=True)
        db.commit()
        assert result["skipped"] is False
        inducted_ids = {row["player_id"] for row in result["inducted"]}
        assert great_id in inducted_ids
        assert scrub_id not in inducted_ids

        news = db.scalars(
            select(SimulationResult).where(SimulationResult.result_type == "hall_of_fame")
        ).all()
        assert news

    index = client.get("/api/hof")
    assert index.status_code == 200, index.text
    body = index.json()
    assert body["rule"]["label"] == HOF_FORMULA_DOCS["label"]
    assert body["count"] >= 1
    assert any(row["player_id"] == great_id for row in body["inductees"])

    rule = client.get("/api/hof/rule")
    assert rule.status_code == 200
    assert "score" in rule.json()["rule"]

    plaque = client.get(f"/api/hof/players/{great_id}")
    assert plaque.status_code == 200, plaque.text
    plaque_body = plaque.json()
    assert plaque_body["class_season"] == 2000 + wait
    assert plaque_body["plaque"]["career_line"]["hr"] >= 300
    assert plaque_body["plaque"]["clubs"]
    assert any(a["award_type"] == SeasonAwardType.MVP for a in plaque_body["plaque"]["awards"])

    player = client.get(f"/api/players/{great_id}")
    assert player.status_code == 200
    assert player.json()["hall_of_fame"]["player_id"] == great_id

    missing = client.get(f"/api/hof/players/{scrub_id}")
    assert missing.status_code == 404

    # Idempotent: second run for same class is skipped.
    with SessionLocal() as db:
        again = run_hall_of_fame_induction(db, class_season=2000 + wait, announce=False)
        assert again["skipped"] is True
        assert again["reason"] == "already_run"


def test_active_player_not_eligible() -> None:
    _wipe()
    with SessionLocal() as db:
        player = Player(
            name="Still Playing",
            position="CF",
            age=30,
            debut_age=21,
            peak_age=28,
            bats="R",
            throws="R",
            is_active=True,
            retired_season=None,
        )
        db.add(player)
        db.flush()
        for season in range(1995, 2005):
            db.add(
                PlayerSeasonStats(
                    player_id=player.id,
                    season=season,
                    games=150,
                    pa=600,
                    hits=200,
                    hr=40,
                    rbi=120,
                    ops_plus=150,
                )
            )
        db.commit()
        result = run_hall_of_fame_induction(db, class_season=2010, announce=False)
        db.commit()
        assert result["inducted"] == []
        assert db.scalar(select(HallOfFameInductee).limit(1)) is None


def test_later_class_reads_existing_inductee_ids() -> None:
    """Selecting HallOfFameInductee.player_id yields ints, not rows (offseason crash)."""
    _wipe()
    with SessionLocal() as db:
        player = Player(
            name="Already In",
            position="1B",
            age=45,
            debut_age=21,
            peak_age=28,
            bats="L",
            throws="L",
            is_active=False,
            retired_season=1995,
        )
        db.add(player)
        db.flush()
        db.add(
            HallOfFameInductee(
                player_id=player.id,
                class_season=2001,
                points=200.0,
                formula_snapshot={"score": 200},
            )
        )
        db.commit()
        player_id = player.id

        result = run_hall_of_fame_induction(db, class_season=2007, announce=False)
        db.commit()
        assert result["skipped"] is False
        ids = list(db.scalars(select(HallOfFameInductee.player_id)).all())
        assert ids.count(player_id) == 1
