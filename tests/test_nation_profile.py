"""SIM-260: Nation almanac — profile Elo, YBY finishes, tournament almanac links."""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from backend.database import SessionLocal, engine, init_db
from backend.main import app
from backend.models import Base, Game, Nation, NationRating, Player, PlayerTournamentStats, Team, TournamentEntry
from backend.nation_ratings import rating_lookup
from backend.postseason_seed import create_tournament_from_payload
from backend.seed import seed_database
from backend.sim.tournament_entries import assemble_tournament_entries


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


def _seed_world_cup_for_nation() -> tuple[int, int, int]:
    """Seed DB, create a WC-labeled intl tournament, return (nation_id, team_id, tournament_id)."""
    seed_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        assert len(nations) >= 2
        home_nation, away_nation = nations[0], nations[1]
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "World Baseball Cup",
                "abbreviation": "WC",
                "type": "international",
                "team_source": "national",
                "season": 2099,
                "phase": "intl_phase_iii",
                "entry_config": {"nation_ids": [home_nation.id, away_nation.id]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final",
                        "format": "single_elim",
                        "config": {"rounds": [{"round": 1, "games": 1}]},
                    }
                ],
            },
        )
        assemble_tournament_entries(db, tournament)
        home = db.scalar(
            select(Team).where(Team.country == home_nation.name, Team.league_id.is_(None))
        )
        away = db.scalar(
            select(Team).where(Team.country == away_nation.name, Team.league_id.is_(None))
        )
        assert home is not None and away is not None

        # Mark champion on deepest stage entry for home nation.
        entry = db.scalar(
            select(TournamentEntry).where(
                TournamentEntry.tournament_id == tournament.id,
                TournamentEntry.team_id == home.id,
            )
        )
        assert entry is not None
        entry.status = "champion"

        db.add(
            Game(
                league_id=None,
                tournament_id=tournament.id,
                home_team_id=home.id,
                away_team_id=away.id,
                date=date.today(),
                season=tournament.season,
                home_score=5,
                away_score=2,
                status="final",
                game_type="tournament",
            )
        )

        # Ensure NationRating exists with a distinct Elo for assertion.
        rating = db.get(NationRating, home_nation.id)
        if rating is None:
            rating = NationRating(nation_id=home_nation.id, rating=1625.0, games_played=3, legacy_points=40)
            db.add(rating)
        else:
            rating.rating = 1625.0
            rating.games_played = 3
            rating.legacy_points = 40

        player = Player(
            name="Nation Star",
            team_id=home.id,
            position="CF",
            age=28,
            debut_age=20,
            peak_age=27,
            bats="R",
            throws="R",
            is_active=True,
            nation_id=home_nation.id,
        )
        db.add(player)
        db.flush()
        db.add(
            PlayerTournamentStats(
                player_id=player.id,
                tournament_id=tournament.id,
                season=tournament.season,
                team_id=home.id,
                games=7,
                pa=30,
                ab=28,
                hits=10,
            )
        )
        db.commit()
        return home_nation.id, home.id, tournament.id
    finally:
        db.close()


def test_nation_profile_shows_elo_matching_nation_rating() -> None:
    _wipe()
    nation_id, _team_id, _tournament_id = _seed_world_cup_for_nation()

    response = client.get(f"/api/nations/{nation_id}/profile")
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["nation_id"] == nation_id
    assert body["header"]["name"]
    assert "stat_boxes" in body
    assert body["ratings"]["elo_rating"] == 1625.0
    assert body["stat_boxes"]["elo"]["display"] == "1625"
    assert body["ratings"]["legacy_points"] == 40

    db = SessionLocal()
    try:
        rating = db.get(NationRating, nation_id)
        lookup = rating_lookup(db)[nation_id]
        assert rating is not None
        assert body["ratings"]["elo_rating"] == rating.rating
        assert body["ratings"]["elo_rating"] == lookup["elo_rating"]
        assert body["ratings"]["legacy_points"] == rating.legacy_points
    finally:
        db.close()


def test_nation_profile_exposes_wc_finishes_and_almanac_paths() -> None:
    _wipe()
    nation_id, team_id, tournament_id = _seed_world_cup_for_nation()

    profile = client.get(f"/api/nations/{nation_id}/profile")
    assert profile.status_code == 200, profile.text
    body = profile.json()

    assert body["team_id"] == team_id
    history = body["tournament_history"]
    assert history, "expected tournament finishes on nation profile"
    wc_rows = [row for row in history if row.get("tournament_id") == tournament_id]
    assert wc_rows
    assert wc_rows[0]["category"] == "world_cup"
    assert wc_rows[0]["almanac_path"] == f"/almanac/tournament/{tournament_id}"

    season_history = body["season_history"]
    assert season_history
    season_2099 = next(row for row in season_history if row["season"] == 2099)
    assert season_2099["wins"] >= 1
    assert season_2099["notable_result"] is not None
    assert season_2099["notable_result"]["tournament_id"] == tournament_id
    assert season_2099["almanac_path"] == f"/almanac/tournament/{tournament_id}"

    # Career W-L résumé present (not only live roster).
    assert body["stat_boxes"]["career_record"]["wins"] >= 1
    assert body["stat_boxes"]["world_cup_titles"]["count"] >= 1

    history_resp = client.get(f"/api/nations/{nation_id}/history")
    assert history_resp.status_code == 200
    hist = history_resp.json()
    assert hist["nation_id"] == nation_id
    assert any(row["tournament_id"] == tournament_id for row in hist["tournament_history"])
    assert any(row.get("almanac_path") for row in hist["season_history"])

    # Notable players v1
    assert any(p["name"] == "Nation Star" for p in body["notable_players"])


def test_nation_by_team_compat_and_season_snapshot() -> None:
    _wipe()
    nation_id, team_id, _tournament_id = _seed_world_cup_for_nation()

    by_team = client.get(f"/api/nations/by-team/{team_id}")
    assert by_team.status_code == 200
    assert by_team.json()["id"] == nation_id

    season = client.get(f"/api/nations/{nation_id}/seasons/2099")
    assert season.status_code == 200, season.text
    payload = season.json()
    assert payload["kind"] == "nation_season"
    assert payload["nation_id"] == nation_id
    assert payload["season"] == 2099
    assert payload["record"]["wins"] >= 1
    assert payload["ratings"]["elo_rating"] == 1625.0
