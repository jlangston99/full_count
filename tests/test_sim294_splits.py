"""SIM-294: season splits, competition filters, and fielding columns."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import Game, Player, PlayerSeasonStats, PlayerSplitStats, PlayerTournamentStats, Tournament
from backend.seed import seed_database
from backend.sim.engine import simulate_game


client = TestClient(app)


def _split_pa(rows: list[PlayerSplitStats], split_type: str, split_value: str) -> int:
    return sum(int(row.pa or 0) for row in rows if row.split_type == split_type and row.split_value == split_value)


def _split_allowed(rows: list[PlayerSplitStats], split_type: str, split_value: str, attr: str) -> int:
    return sum(int(getattr(row, attr) or 0) for row in rows if row.split_type == split_type and row.split_value == split_value)


def test_known_series_splits_do_not_double_count_pa_and_record_fielding() -> None:
    """Two league games: home+away PA equals the season line, and vs L+vs R equals it again.

    Adding both families would double-count. Pitching hits allowed follow the same rule.
    Fielding PO/A/DP are written only when the engine scores a chance.
    """
    seed_database()
    db = SessionLocal()
    try:
        games = list(
            db.scalars(
                select(Game)
                .where(Game.status != "final", Game.tournament_id.is_(None), Game.league_id.is_not(None))
                .limit(2)
            ).all()
        )
        assert len(games) == 2
        season = games[0].season
        for game in games:
            simulate_game(db, game.id, write_logs=False, flush=True)
        db.commit()

        season_rows = list(
            db.scalars(select(PlayerSeasonStats).where(PlayerSeasonStats.season == season)).all()
        )
        split_rows = list(db.scalars(select(PlayerSplitStats).where(PlayerSplitStats.season == season)).all())
        by_player: dict[int, list[PlayerSplitStats]] = {}
        for row in split_rows:
            by_player.setdefault(row.player_id, []).append(row)

        checked_pa = 0
        checked_pitching = 0
        for stats in season_rows:
            rows = by_player.get(stats.player_id, [])
            if int(stats.pa or 0) > 0:
                home_away = _split_pa(rows, "home_away", "home") + _split_pa(rows, "home_away", "away")
                vs_hand = _split_pa(rows, "vs_hand", "L") + _split_pa(rows, "vs_hand", "R")
                assert home_away == int(stats.pa)
                assert vs_hand == int(stats.pa)
                assert home_away + vs_hand == int(stats.pa) * 2
                checked_pa += 1
            if float(stats.ip or 0) > 0:
                home_hits = _split_allowed(rows, "home_away", "home", "h_allowed") + _split_allowed(
                    rows, "home_away", "away", "h_allowed"
                )
                hand_hits = _split_allowed(rows, "vs_hand", "L", "h_allowed") + _split_allowed(
                    rows, "vs_hand", "R", "h_allowed"
                )
                assert home_hits == int(stats.h or 0)
                assert hand_hits == int(stats.h or 0)
                checked_pitching += 1

        assert checked_pa > 0
        assert checked_pitching > 0
        recorded = [
            row
            for row in season_rows
            if row.putouts is not None or row.assists is not None or row.double_plays is not None
        ]
        assert recorded
        assert sum(int(row.putouts or 0) for row in recorded) > 0

        fielder_id = recorded[0].player_id
        pitcher_id = next(row.player_id for row in season_rows if float(row.ip or 0) > 0)
    finally:
        db.close()

    fielder = client.get(f"/api/players/{fielder_id}")
    assert fielder.status_code == 200
    career_row = next(row for row in fielder.json()["career_stats"] if row.get("putouts") is not None)
    assert career_row.get("league_id")
    assert career_row.get("league_name")
    assert career_row.get("team_abbreviation")

    pitcher = client.get(f"/api/players/{pitcher_id}")
    assert pitcher.status_code == 200
    body = pitcher.json()
    labels = {(row["split_type"], row["split_value"]) for row in body["split_stats"]}
    assert {"home_away", "vs_hand"} <= {item[0] for item in labels}
    assert any(float(row.get("ip") or 0) > 0 for row in body["split_stats"])


def test_leaderboard_filters_league_club_tournament_and_national_team() -> None:
    """split_competitions keeps club tournaments and national-team events in separate buckets."""
    seed_database()
    db = SessionLocal()
    try:
        stale_ids = list(
            db.scalars(select(Tournament.id).where(Tournament.abbreviation.in_(("C294", "N294")))).all()
        )
        if stale_ids:
            db.query(PlayerTournamentStats).filter(PlayerTournamentStats.tournament_id.in_(stale_ids)).delete(
                synchronize_session=False
            )
            db.query(Tournament).filter(Tournament.id.in_(stale_ids)).delete(synchronize_session=False)
            db.commit()
        player = db.scalar(select(Player).where(Player.position.notin_(["SP", "RP", "CL"])))
        assert player is not None
        club = Tournament(
            name="SIM294 Club Cup",
            abbreviation="C294",
            type="postseason",
            team_source="club",
            season=2099,
            phase="postseason",
            status="complete",
        )
        national = Tournament(
            name="SIM294 Classic",
            abbreviation="N294",
            type="international",
            team_source="national",
            season=2099,
            phase="summer",
            status="complete",
        )
        db.add_all([club, national])
        db.flush()
        db.add_all(
            [
                PlayerTournamentStats(
                    player_id=player.id,
                    tournament_id=club.id,
                    season=2099,
                    team_id=player.team_id,
                    pa=40,
                    ab=40,
                    hits=12,
                ),
                PlayerTournamentStats(
                    player_id=player.id,
                    tournament_id=national.id,
                    season=2099,
                    team_id=player.team_id,
                    pa=11,
                    ab=11,
                    hits=4,
                ),
            ]
        )
        db.commit()
        player_id = player.id
    finally:
        db.close()

    def pas(params: dict) -> int:
        response = client.get("/api/leaderboards/batting", params={"seasons": "2099", "min_pa": 1, "limit": 50, **params})
        assert response.status_code == 200
        rows = [row for row in response.json()["items"] if row["player_id"] == player_id]
        return int(rows[0]["pa"]) if rows else 0

    assert pas({"include_league": "false", "include_tournament": "true", "split_competitions": "true", "include_nt": "false"}) == 40
    assert pas({"include_league": "false", "include_tournament": "false", "split_competitions": "true", "include_nt": "true"}) == 11
    assert pas({"include_league": "false", "include_tournament": "true", "split_competitions": "true", "include_nt": "true"}) == 51
    assert pas({"include_league": "false", "include_tournament": "true"}) == 51
    assert pas({"include_league": "false", "include_tournament": "false", "include_nt": "true"}) == 0
