"""FILE GUIDE
SIM-507: cross-competition schedule endpoint — filters, series metadata,
empty days, upcoming Auto window, and strict season isolation.
Read-only; no schedule generation.
"""

from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import CurrentSeasonState, Game, TournamentGame
from backend.seed import seed_database


client = TestClient(app)


def _pick_league_game(db):
    return db.scalar(select(Game).where(Game.league_id.is_not(None)).order_by(Game.id))


def test_schedule_season_isolation_and_filters() -> None:
    seed_database()
    db = SessionLocal()
    try:
        game = _pick_league_game(db)
        assert game is not None
        season = int(game.season)
        other_season = season - 1
        db.add(
            Game(
                league_id=game.league_id,
                home_team_id=game.home_team_id,
                away_team_id=game.away_team_id,
                date=date(other_season, 4, 1),
                season=other_season,
                home_score=1,
                away_score=0,
                status="final",
                game_type="regular",
            )
        )
        db.commit()
        league_id = game.league_id
        team_id = game.home_team_id
        game_date = game.date.isoformat()
    finally:
        db.close()

    scoped = client.get(f"/api/schedule?season={season}&date={game_date}")
    assert scoped.status_code == 200
    body = scoped.json()
    assert body["season"] == season
    assert body["date"] == game_date
    assert body["games"]
    assert all(row["season"] == season for row in body["games"])
    assert other_season not in {row["season"] for row in body["games"]}

    league_filtered = client.get(
        f"/api/schedule?season={season}&date={game_date}&league_id={league_id}"
    )
    assert league_filtered.status_code == 200
    assert all(row["league_id"] == league_id for row in league_filtered.json()["games"])

    team_filtered = client.get(
        f"/api/schedule?season={season}&date={game_date}&team_id={team_id}"
    )
    assert team_filtered.status_code == 200
    for row in team_filtered.json()["games"]:
        home_id = (row.get("home_team") or {}).get("id")
        away_id = (row.get("away_team") or {}).get("id")
        assert team_id in {home_id, away_id}

    prior = client.get(f"/api/schedule?season={other_season}&date={other_season}-04-01")
    assert prior.status_code == 200
    prior_body = prior.json()
    assert prior_body["season"] == other_season
    assert all(row["season"] == other_season for row in prior_body["games"])
    assert all(row["date"] == f"{other_season}-04-01" for row in prior_body["games"])


def test_schedule_empty_day_and_series_metadata() -> None:
    seed_database()
    db = SessionLocal()
    try:
        game = _pick_league_game(db)
        assert game is not None
        season = int(game.season)
        league_id = game.league_id
        league_day = game.date.isoformat()
        empty_day = (game.date + timedelta(days=40)).isoformat()
        link = db.scalar(
            select(TournamentGame)
            .where(
                TournamentGame.bracket_slot.is_not(None),
                TournamentGame.series_game_number.is_not(None),
            )
            .order_by(TournamentGame.id)
        )
        series_game = db.get(Game, link.game_id) if link is not None else None
        series_payload = None
        if series_game is not None and link is not None:
            series_payload = {
                "game_id": series_game.id,
                "season": int(series_game.season),
                "date": series_game.date.isoformat(),
                "tournament_id": series_game.tournament_id,
                "stage_id": link.stage_id,
                "bracket_slot": link.bracket_slot,
                "series_game_number": link.series_game_number,
            }
    finally:
        db.close()

    empty = client.get(f"/api/schedule?season={season}&date={empty_day}")
    assert empty.status_code == 200
    empty_body = empty.json()
    assert empty_body["date"] == empty_day
    assert isinstance(empty_body["games"], list)
    if empty_day not in empty_body["available_dates"]:
        assert empty_body["games"] == []

    if series_payload is not None:
        query = (
            f"/api/schedule?season={series_payload['season']}&date={series_payload['date']}"
        )
        if series_payload["tournament_id"]:
            query += f"&tournament_id={series_payload['tournament_id']}"
        response = client.get(query)
        assert response.status_code == 200
        rows = response.json()["games"]
        matched = [row for row in rows if row["id"] == series_payload["game_id"]]
        assert matched
        row = matched[0]
        assert (
            row["series_id"]
            == f"stage:{series_payload['stage_id']}:slot:{series_payload['bracket_slot']}"
        )
        assert row["series_game_number"] == series_payload["series_game_number"]
        assert row["bracket_slot"] == series_payload["bracket_slot"]

    # Regular league games must not invent series ids.
    league_only = client.get(
        f"/api/schedule?season={season}&date={league_day}&league_id={league_id}"
    )
    assert league_only.status_code == 200
    for row in league_only.json()["games"]:
        if row.get("tournament_id"):
            continue
        assert row.get("series_id") is None


def test_schedule_auto_upcoming_includes_future_scheduled_league_games() -> None:
    seed_database()
    db = SessionLocal()
    try:
        game = _pick_league_game(db)
        assert game is not None
        season = int(game.season)
        league_id = game.league_id
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        # Put a scheduled league game on a quiet day at the sim clock so Auto
        # includes it without depending on the upcoming-window size cap.
        quiet_day = game.date + timedelta(days=90)
        state.season = season
        state.current_date = quiet_day
        future = Game(
            league_id=league_id,
            home_team_id=game.home_team_id,
            away_team_id=game.away_team_id,
            date=quiet_day,
            season=season,
            home_score=0,
            away_score=0,
            status="scheduled",
            game_type="regular",
        )
        db.add(future)
        db.commit()
        future_id = future.id
        future_day = quiet_day.isoformat()
        anchor = state.current_date.isoformat()
    finally:
        db.close()

    auto = client.get(f"/api/schedule?season={season}&league_id={league_id}")
    assert auto.status_code == 200
    body = auto.json()
    assert body["view_mode"] == "upcoming"
    assert body["date"] == anchor
    assert body["games"]
    assert all(row["date"] >= anchor for row in body["games"])
    assert any(row["id"] == future_id and row["status"] == "scheduled" for row in body["games"])

    day = client.get(f"/api/schedule?season={season}&date={future_day}&league_id={league_id}")
    assert day.status_code == 200
    day_body = day.json()
    assert day_body["view_mode"] == "day"
    assert day_body["date"] == future_day
    assert any(row["id"] == future_id for row in day_body["games"])
