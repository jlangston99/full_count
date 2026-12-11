"""SIM-284: History archive lists tournaments for the selected season."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select, text

from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.models import (
    Base,
    Team,
    TeamSeasonHistory,
    Tournament,
    TournamentAlmanac,
    TournamentEntry,
    TournamentGame,
    TournamentStage,
    Game,
)
from backend.tournament_history import build_season_tournament_archive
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


def _add_final_game(db, *, stage: TournamentStage, season: int, round_number: int, home: Team, away: Team, home_score: int, away_score: int) -> None:
    game = Game(
        season=season,
        date=date(season, 7, round_number),
        home_team_id=home.id,
        away_team_id=away.id,
        home_score=home_score,
        away_score=away_score,
        status="final",
        league_id=None,
        tournament_id=stage.tournament_id,
        game_type="tournament",
    )
    db.add(game)
    db.flush()
    db.add(
        TournamentGame(
            stage_id=stage.id,
            game_id=game.id,
            round_number=round_number,
            bracket_slot=f"R{round_number}-{min(home.id, away.id)}-{max(home.id, away.id)}",
            home_team_id=home.id,
            away_team_id=away.id,
        )
    )


def _make_completed_tournament(
    db,
    *,
    season: int,
    name: str,
    champion: Team,
    runner_up: Team,
    with_almanac: bool = False,
) -> Tournament:
    tournament = Tournament(
        name=name,
        abbreviation="ARC",
        type="international",
        team_source="club",
        season=season,
        phase="intl_phase_i",
        status="complete",
        is_recurring=False,
    )
    db.add(tournament)
    db.flush()
    stage = TournamentStage(
        tournament_id=tournament.id,
        stage_number=1,
        name="Final",
        format="single_elim",
        status="complete",
        config={"team_count": 2},
    )
    db.add(stage)
    db.flush()
    for seed, team in enumerate((champion, runner_up), start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=team.id,
                seed=seed,
                status="champion" if team.id == champion.id else "eliminated",
            )
        )
    _add_final_game(
        db,
        stage=stage,
        season=season,
        round_number=1,
        home=champion,
        away=runner_up,
        home_score=5,
        away_score=2,
    )
    if with_almanac:
        db.add(TournamentAlmanac(tournament_id=tournament.id, payload={"name": name, "tournament_id": tournament.id}))
    return tournament


def test_history_tournaments_api_returns_completed_event_for_season() -> None:
    _wipe()
    db = SessionLocal()
    try:
        league = create_league_from_payload(
            db,
            {
                "name": "Archive League",
                "abbreviation": "ARL",
                "region": "Europe",
                "type": "Club",
                "level": "1",
                "schedule": {"config_type": "total_games", "total_games": 2},
                "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
                "teams": [
                    {"name": "Champs", "nick_name": "C", "abbreviation": "CHM", "country": "Germany", "city": "Berlin"},
                    {"name": "Runners", "nick_name": "R", "abbreviation": "RUN", "country": "Germany", "city": "Munich"},
                ],
            },
        )
        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        champion, runner_up = teams
        for team in teams:
            db.add(
                TeamSeasonHistory(
                    team_id=team.id,
                    season=2010,
                    league_id=league.id,
                    division_id=team.division_id,
                    wins=10,
                    losses=10,
                    final_standing=1 if team.id == champion.id else 2,
                    movement="stayed",
                )
            )
        cup = _make_completed_tournament(
            db,
            season=2010,
            name="Archive Cup",
            champion=champion,
            runner_up=runner_up,
            with_almanac=True,
        )
        db.commit()
        cup_id = cup.id
        champion_id = champion.id
        runner_id = runner_up.id
    finally:
        db.close()

    client = TestClient(app)
    response = client.get("/api/history/tournaments/2010")
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    row = body[0]
    assert row["tournament_id"] == cup_id
    assert row["name"] == "Archive Cup"
    assert row["in_progress"] is False
    assert row["champion"]["team_id"] == champion_id
    assert row["runner_up"]["team_id"] == runner_id
    assert row["almanac_path"] == f"/almanac/tournament/{cup_id}"

    standings = client.get("/api/history/standings/2010")
    assert standings.status_code == 200
    assert len(standings.json()) == 2


def test_history_tournaments_includes_in_progress_without_champion() -> None:
    _wipe()
    db = SessionLocal()
    try:
        tournament = Tournament(
            name="Live Cup",
            abbreviation="LVC",
            type="international",
            team_source="club",
            season=2026,
            phase="intl_phase_i",
            status="in_progress",
        )
        db.add(tournament)
        db.commit()
        tournament_id = tournament.id
    finally:
        db.close()

    client = TestClient(app)
    response = client.get("/api/history/tournaments/2026")
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["tournament_id"] == tournament_id
    assert body[0]["in_progress"] is True
    assert body[0]["champion"] is None
    assert body[0]["runner_up"] is None


def test_build_season_tournament_archive_skips_test_tournaments() -> None:
    _wipe()
    db = SessionLocal()
    try:
        db.add(
            Tournament(
                name="Test Cup",
                abbreviation="TST",
                type="international",
                team_source="club",
                season=2015,
                phase="intl_phase_i",
                status="complete",
            )
        )
        db.commit()
        rows = build_season_tournament_archive(db, 2015)
        assert rows == []
    finally:
        db.close()
