"""SIM-238: storylines — pennant race, streaks, API, season/tournament close."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select, text
from fastapi.testclient import TestClient

from backend.database import SessionLocal, engine, init_db
from backend.enums import StorylineStatus, StorylineType
from backend.main import app
from backend.models import (
    Base,
    Game,
    League,
    Player,
    PlayerSeasonStats,
    Storyline,
    Team,
    Tournament,
    TournamentEntry,
    TournamentStage,
)
from backend.sim.relegation import process_season_end
from backend.storylines import (
    close_season_storylines,
    close_tournament_storylines,
    list_storylines,
    update_storylines_after_league_day,
    update_tournament_run_storylines,
)


def _wipe() -> None:
    init_db()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        Base.metadata.drop_all(bind=conn)
        conn.execute(text("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(bind=engine)
    from backend.database import _ensure_schema_upgrades

    _ensure_schema_upgrades()


def _seed_pennant_league(db):
    league = League(
        name="Story League",
        abbreviation="STL",
        region="Europe",
        type="Club",
        level="1",
    )
    db.add(league)
    db.flush()
    alpha = Team(
        name="Alpha",
        nick_name="Aces",
        abbreviation="ALA",
        country="Germany",
        city="Berlin",
        league_id=league.id,
        wins=12,
        losses=8,
    )
    beta = Team(
        name="Beta",
        nick_name="Bats",
        abbreviation="BET",
        country="Germany",
        city="Munich",
        league_id=league.id,
        wins=11,
        losses=9,
    )
    gamma = Team(
        name="Gamma",
        nick_name="Goats",
        abbreviation="GAM",
        country="Germany",
        city="Hamburg",
        league_id=league.id,
        wins=5,
        losses=15,
    )
    db.add_all([alpha, beta, gamma])
    db.flush()
    games = []
    for index in range(5):
        game = Game(
            season=2000,
            date=date(2000, 4, 1 + index),
            home_team_id=alpha.id,
            away_team_id=beta.id,
            league_id=league.id,
            game_type="regular",
            status="final",
            home_score=4,
            away_score=2,
        )
        db.add(game)
        games.append(game)
    db.flush()
    return league, alpha, beta, games


def test_pennant_race_opens_with_cited_games_and_closes_at_season_end() -> None:
    _wipe()
    with SessionLocal() as db:
        league, alpha, beta, games = _seed_pennant_league(db)
        payloads = update_storylines_after_league_day(
            db,
            season=2000,
            game_date=date(2000, 4, 5),
            phase_day=5,
            day_games=games[-1:],
        )
        db.commit()

        active = [p for p in payloads if p["storyline_type"] == StorylineType.PENNANT_RACE]
        assert active, "expected an active pennant race storyline"
        story = db.scalar(
            select(Storyline).where(Storyline.storyline_type == StorylineType.PENNANT_RACE)
        )
        assert story is not None
        assert story.status == StorylineStatus.ACTIVE
        assert story.season == 2000
        assert league.id in {
            (story.entity_refs or {}).get("league_id"),
        }
        assert alpha.id in (story.entity_refs or {}).get("team_ids", [])
        assert beta.id in (story.entity_refs or {}).get("team_ids", [])
        updates = story.updates or []
        assert updates
        latest = updates[-1]
        assert latest.get("game_ids"), "recap should cite real game ids"
        assert games[-1].id in latest["game_ids"]
        assert "pennant" in (latest.get("body") or "").lower() or "race" in (
            latest.get("body") or ""
        ).lower()

        closed = close_season_storylines(db, 2000)
        db.commit()
        assert closed >= 1
        db.refresh(story)
        assert story.status == StorylineStatus.CLOSED
        assert story.closed_at is not None


def test_win_streak_storyline_opens_after_five_wins() -> None:
    _wipe()
    with SessionLocal() as db:
        league = League(
            name="Streak League",
            abbreviation="SKL",
            region="Europe",
            type="Club",
            level="1",
        )
        db.add(league)
        db.flush()
        hot = Team(
            name="Hot",
            nick_name="Hands",
            abbreviation="HOT",
            country="Spain",
            city="Madrid",
            league_id=league.id,
            wins=5,
            losses=0,
        )
        cold = Team(
            name="Cold",
            nick_name="Cuts",
            abbreviation="CLD",
            country="Spain",
            city="Seville",
            league_id=league.id,
            wins=0,
            losses=5,
        )
        db.add_all([hot, cold])
        db.flush()
        day_games = []
        for index in range(5):
            game = Game(
                season=2000,
                date=date(2000, 5, 1 + index),
                home_team_id=hot.id,
                away_team_id=cold.id,
                league_id=league.id,
                game_type="regular",
                status="final",
                home_score=3,
                away_score=1,
            )
            db.add(game)
            day_games.append(game)
        db.flush()

        update_storylines_after_league_day(
            db,
            season=2000,
            game_date=date(2000, 5, 5),
            phase_day=5,
            day_games=day_games[-1:],
        )
        db.commit()

        story = db.scalar(
            select(Storyline).where(Storyline.storyline_type == StorylineType.WIN_STREAK)
        )
        assert story is not None
        assert story.status == StorylineStatus.ACTIVE
        assert (story.entity_refs or {}).get("team_id") == hot.id
        assert (story.updates or [])[-1].get("game_ids")


def test_award_chase_cites_players() -> None:
    _wipe()
    with SessionLocal() as db:
        league = League(
            name="Chase League",
            abbreviation="CHL",
            region="Europe",
            type="Club",
            level="1",
        )
        db.add(league)
        db.flush()
        t1 = Team(
            name="One",
            nick_name="Ones",
            abbreviation="ONE",
            country="Italy",
            city="Rome",
            league_id=league.id,
            wins=10,
            losses=10,
        )
        t2 = Team(
            name="Two",
            nick_name="Twos",
            abbreviation="TWO",
            country="Italy",
            city="Milan",
            league_id=league.id,
            wins=10,
            losses=10,
        )
        db.add_all([t1, t2])
        db.flush()
        p1 = Player(
            name="Slug A",
            team_id=t1.id,
            position="1B",
            age=28,
            debut_age=21,
            peak_age=29,
            bats="R",
            throws="R",
        )
        p2 = Player(
            name="Slug B",
            team_id=t2.id,
            position="OF",
            age=27,
            debut_age=22,
            peak_age=28,
            bats="L",
            throws="R",
        )
        db.add_all([p1, p2])
        db.flush()
        db.add_all(
            [
                PlayerSeasonStats(
                    player_id=p1.id,
                    season=2000,
                    team_id=t1.id,
                    ab=80,
                    hr=12,
                    rbi=30,
                    avg=0.300,
                ),
                PlayerSeasonStats(
                    player_id=p2.id,
                    season=2000,
                    team_id=t2.id,
                    ab=78,
                    hr=11,
                    rbi=28,
                    avg=0.290,
                ),
            ]
        )
        db.flush()

        update_storylines_after_league_day(
            db,
            season=2000,
            game_date=date(2000, 6, 1),
            phase_day=20,
            day_games=[],
        )
        db.commit()

        story = db.scalar(
            select(Storyline).where(Storyline.storyline_type == StorylineType.AWARD_CHASE)
        )
        assert story is not None
        latest = (story.updates or [])[-1]
        assert p1.id in (latest.get("player_ids") or [])
        assert "Slug A" in (latest.get("body") or "")


def test_tournament_run_closes_when_tournament_completes() -> None:
    _wipe()
    with SessionLocal() as db:
        tournament = Tournament(
            name="Cup Story",
            abbreviation="CS",
            season=2000,
            type="international",
            phase="intl_phase_i",
            status="in_progress",
            team_source="club",
        )
        db.add(tournament)
        db.flush()
        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Finals",
            format="single_elim",
            status="in_progress",
        )
        db.add(stage)
        db.flush()
        team = Team(
            name="Cinderella",
            nick_name="Slippers",
            abbreviation="CIN",
            country="France",
            city="Lyon",
        )
        foe = Team(
            name="Foe",
            nick_name="Fiends",
            abbreviation="FOE",
            country="France",
            city="Paris",
        )
        db.add_all([team, foe])
        db.flush()
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=team.id,
                status="active",
            )
        )
        for index in range(3):
            db.add(
                Game(
                    season=2000,
                    date=date(2000, 7, 1 + index),
                    home_team_id=team.id,
                    away_team_id=foe.id,
                    tournament_id=tournament.id,
                    game_type="tournament",
                    status="final",
                    home_score=5,
                    away_score=1,
                )
            )
        db.flush()

        update_tournament_run_storylines(db, tournament=tournament, phase_day=3)
        db.commit()
        story = db.scalar(
            select(Storyline).where(Storyline.storyline_type == StorylineType.TOURNAMENT_RUN)
        )
        assert story is not None
        assert story.status == StorylineStatus.ACTIVE
        assert (story.updates or [])[-1].get("game_ids")

        tournament.status = "complete"
        close_tournament_storylines(db, tournament.id)
        db.commit()
        db.refresh(story)
        assert story.status == StorylineStatus.CLOSED


def test_tournament_run_skipped_when_bracket_still_wide() -> None:
    _wipe()
    with SessionLocal() as db:
        tournament = Tournament(
            name="Wide Cup",
            abbreviation="WC",
            season=2000,
            type="international",
            phase="intl_phase_i",
            status="in_progress",
            team_source="club",
        )
        db.add(tournament)
        db.flush()
        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=1,
            name="Groups",
            format="single_elim",
            status="in_progress",
        )
        db.add(stage)
        db.flush()
        teams = []
        for index in range(12):
            team = Team(
                name=f"Club {index}",
                nick_name="FC",
                abbreviation=f"C{index}",
                country="France",
                city="Lyon",
            )
            db.add(team)
            teams.append(team)
        db.flush()
        for team in teams:
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    status="active",
                )
            )
            for _ in range(3):
                db.add(
                    Game(
                        season=2000,
                        date=date(2000, 7, 1),
                        home_team_id=team.id,
                        away_team_id=teams[0].id,
                        tournament_id=tournament.id,
                        game_type="tournament",
                        status="final",
                        home_score=5,
                        away_score=1,
                    )
                )
        db.flush()

        update_tournament_run_storylines(db, tournament=tournament, phase_day=1)
        db.commit()
        assert db.scalar(select(Storyline).where(Storyline.storyline_type == StorylineType.TOURNAMENT_RUN)) is None


def test_storylines_api_and_news_feed() -> None:
    _wipe()
    with SessionLocal() as db:
        league, alpha, _beta, games = _seed_pennant_league(db)
        update_storylines_after_league_day(
            db,
            season=2000,
            game_date=date(2000, 4, 5),
            phase_day=5,
            day_games=games[-1:],
        )
        db.commit()

    client = TestClient(app)
    listed = client.get("/api/storylines?status=active&season=2000")
    assert listed.status_code == 200
    body = listed.json()
    assert body["count"] >= 1
    assert body["storylines"][0]["status"] == "active"
    assert body["storylines"][0].get("latest_update")

    news = client.get("/api/news?limit=50")
    assert news.status_code == 200
    storyline_items = [item for item in news.json() if str(item.get("type", "")).startswith("storyline_")]
    assert storyline_items, "active storylines should surface in /api/news"
    assert any(item.get("storyline_type") == "pennant_race" for item in storyline_items)
    assert storyline_items[0].get("detail")
    _ = league, alpha


def test_process_season_end_closes_storylines() -> None:
    _wipe()
    with SessionLocal() as db:
        from backend.models import CurrentSeasonState

        db.add(
            CurrentSeasonState(
                id=1,
                season=2000,
                current_phase="offseason",
                phase_day=1,
                current_date=date(2000, 11, 1),
            )
        )
        league, _alpha, _beta, games = _seed_pennant_league(db)
        update_storylines_after_league_day(
            db,
            season=2000,
            game_date=date(2000, 4, 5),
            phase_day=5,
            day_games=games[-1:],
        )
        db.commit()

        active_before = list_storylines(db, season=2000, status=StorylineStatus.ACTIVE)
        assert active_before

        result = process_season_end(2000, db)
        db.commit()
        assert result.get("storylines_closed", 0) >= 1
        remaining = list_storylines(db, season=2000, status=StorylineStatus.ACTIVE)
        assert remaining == []
        _ = league
