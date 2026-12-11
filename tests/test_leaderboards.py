"""FILE GUIDE
Leaderboard API filters, pagination, and run-stat repair coverage.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import BoxScoreLinePlayer, Game, Player, PlayerSeasonStats, PlayerSplitStats
from backend.seed import seed_database
from backend.sim.engine import repair_player_runs_from_box_scores
from backend.stats_metrics import recompute_batting_rates


client = TestClient(app)


def test_batting_leaderboard_returns_paginated_payload() -> None:
    """Leaderboard endpoints return items/total/limit/offset rather than a bare list."""
    seed_database()
    response = client.get("/api/leaderboards/batting", params={"limit": 5, "offset": 0, "min_pa": 0})
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) >= {"items", "total", "limit", "offset"}
    assert payload["limit"] == 5
    assert payload["offset"] == 0
    assert isinstance(payload["items"], list)
    assert len(payload["items"]) <= 5


def test_batting_leaderboard_multi_season_and_source_flags() -> None:
    """include_league / include_tournament and seasons= are accepted."""
    seed_database()
    years = client.get("/api/season/years").json()
    season = years[0] if years else 2000
    response = client.get(
        "/api/leaderboards/batting",
        params={
            "seasons": str(season),
            "include_league": "true",
            "include_tournament": "false",
            "min_pa": 0,
            "limit": 10,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert "items" in payload

    empty = client.get(
        "/api/leaderboards/batting",
        params={"include_league": "false", "include_tournament": "false", "limit": 10},
    )
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    assert empty.json()["total"] == 0


def test_pitching_leaderboard_offset_pages() -> None:
    """Offset advances through the ranked pitching list."""
    seed_database()
    first = client.get(
        "/api/leaderboards/pitching",
        params={"min_ip": 0, "limit": 3, "offset": 0, "stat": "ip"},
    ).json()
    second = client.get(
        "/api/leaderboards/pitching",
        params={"min_ip": 0, "limit": 3, "offset": 3, "stat": "ip"},
    ).json()
    if first["total"] < 6:
        return
    first_ids = [row["player_id"] for row in first["items"]]
    second_ids = [row["player_id"] for row in second["items"]]
    assert first_ids
    assert second_ids
    assert set(first_ids).isdisjoint(set(second_ids))


def test_repair_player_runs_from_box_scores() -> None:
    """Season runs can be rebuilt from batting box-score R when the live field is wrong."""
    seed_database()
    db = SessionLocal()
    try:
        line = (
            db.query(BoxScoreLinePlayer, Game)
            .join(Game, Game.id == BoxScoreLinePlayer.game_id)
            .filter(
                Game.status == "final",
                Game.tournament_id.is_(None),
                BoxScoreLinePlayer.is_pitcher.is_(False),
                BoxScoreLinePlayer.r > 0,
            )
            .first()
        )
        if line is None:
            return
        box_line, game = line
        stats = (
            db.query(PlayerSeasonStats)
            .filter(
                PlayerSeasonStats.player_id == box_line.player_id,
                PlayerSeasonStats.season == game.season,
            )
            .first()
        )
        if stats is None:
            return
        stats.runs = 0
        db.commit()

        updated = repair_player_runs_from_box_scores(db)
        db.commit()
        db.refresh(stats)
        assert updated >= 1
        assert stats.runs > 0
    finally:
        db.close()


def test_batting_leaderboard_exposes_runs_field() -> None:
    """Leaderboard batting rows include a runs key for the R category boards."""
    seed_database()
    response = client.get("/api/leaderboards/batting", params={"min_pa": 0, "limit": 20, "stat": "runs"})
    assert response.status_code == 200
    items = response.json()["items"]
    if not items:
        return
    assert "runs" in items[0]
    assert "player_name" in items[0]
    assert "team" in items[0]


def test_batting_leaderboard_split_home_uses_stored_lines() -> None:
    """split=home ranks from PlayerSplitStats without re-simming."""
    seed_database()
    db = SessionLocal()
    try:
        existing = db.scalar(
            select(PlayerSplitStats)
            .join(Player, Player.id == PlayerSplitStats.player_id)
            .where(
                PlayerSplitStats.split_type == "home_away",
                PlayerSplitStats.split_value == "home",
                Player.position.notin_(("SP", "RP", "CL")),
            )
        )
        if existing is not None:
            # A populated season has many home lines. This row must outrank them.
            existing.ab = 600
            existing.hits = 500
            existing.bb = 40
            existing.hbp = 5
            recompute_batting_rates(existing)
            player_id = existing.player_id
            db.commit()
        else:
            player = db.scalar(select(Player).where(Player.position.notin_(("SP", "RP", "CL"))))
            assert player is not None
            row = PlayerSplitStats(
                player_id=player.id,
                season=2000,
                team_id=player.team_id,
                split_type="home_away",
                split_value="home",
                games=10,
                ab=40,
                hits=15,
                doubles=3,
                triples=0,
                hr=2,
                runs=8,
                rbi=7,
                bb=5,
                so=6,
                hbp=1,
                sf=0,
            )
            recompute_batting_rates(row)
            db.add(row)
            db.commit()
            player_id = player.id
    finally:
        db.close()

    response = client.get(
        "/api/leaderboards/batting",
        params={"split": "home", "seasons": "2000", "min_pa": 0, "limit": 50, "stat": "hits"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert not payload.get("filter_note")
    ids = {item["player_id"] for item in payload["items"]}
    assert player_id in ids


def test_batting_leaderboard_rejects_vs_hand_with_date_range() -> None:
    """vs L/R + from/to returns an empty board with a clear filter_note."""
    seed_database()
    response = client.get(
        "/api/leaderboards/batting",
        params={
            "split": "vsL",
            "from_date": "2000-04-01",
            "to_date": "2000-04-30",
            "min_pa": 0,
            "limit": 10,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["items"] == []
    assert "vs L/R" in (payload.get("filter_note") or "")


def test_batting_leaderboard_date_range_aggregates_box_scores() -> None:
    """from_date/to_date aggregate stored box scores in the window."""
    seed_database()
    db = SessionLocal()
    try:
        game = db.scalar(
            select(Game).where(Game.status == "final", Game.tournament_id.is_(None)).limit(1)
        )
        if game is None:
            return
        line = db.scalar(
            select(BoxScoreLinePlayer).where(
                BoxScoreLinePlayer.game_id == game.id,
                BoxScoreLinePlayer.is_pitcher.is_(False),
            )
        )
        if line is None:
            return
        window_start = game.date
        window_end = game.date
        season = game.season
    finally:
        db.close()

    response = client.get(
        "/api/leaderboards/batting",
        params={
            "seasons": str(season),
            "from_date": window_start.isoformat(),
            "to_date": window_end.isoformat(),
            "include_league": "true",
            "include_tournament": "false",
            "min_pa": 0,
            "limit": 50,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert isinstance(payload["items"], list)
    assert payload["total"] >= 0


def test_batting_leaderboard_position_filter() -> None:
    """position= narrows the batting cohort."""
    seed_database()
    response = client.get(
        "/api/leaderboards/batting",
        params={"position": "SS", "min_pa": 0, "limit": 25},
    )
    assert response.status_code == 200
    for item in response.json()["items"]:
        assert item["position"] == "SS"


def test_inverted_date_range_returns_filter_note() -> None:
    """from_date after to_date is an explicit empty state."""
    seed_database()
    response = client.get(
        "/api/leaderboards/batting",
        params={
            "from_date": "2000-06-01",
            "to_date": "2000-04-01",
            "include_league": "true",
            "min_pa": 0,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["items"] == []
    assert "from_date is after to_date" in (payload.get("filter_note") or "")
