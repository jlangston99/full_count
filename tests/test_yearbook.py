"""SIM-295: frozen yearbook snapshots with stored narrative blurbs."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from backend.creation import create_league_from_payload
from backend.database import SessionLocal, engine, init_db
from backend.main import app
from backend.models import (
    Base,
    Player,
    PlayerSeasonStats,
    Team,
    Tournament,
    TournamentEntry,
    TournamentStage,
    YearbookSnapshot,
)
from backend.sim.relegation import process_season_end
from backend.yearbook import get_yearbook, write_yearbook_snapshot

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


def _league_with_batter(db):
    league = create_league_from_payload(
        db,
        {
            "name": "Yearbook League",
            "abbreviation": "YB",
            "region": "Europe",
            "type": "Club",
            "level": "1",
            "schedule": {"config_type": "total_games", "total_games": 4},
            "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
            "teams": [
                {"name": "Alpha", "nick_name": "Aces", "abbreviation": "ALA", "country": "Germany", "city": "Berlin"},
                {"name": "Beta", "nick_name": "Bats", "abbreviation": "BET", "country": "Germany", "city": "Munich"},
            ],
        },
    )
    teams = list(db.scalars(select(Team).where(Team.league_id == league.id).order_by(Team.id)).all())
    teams[0].wins, teams[0].losses = 3, 1
    teams[1].wins, teams[1].losses = 1, 3
    player = Player(
        name="Yearbook Star",
        team_id=teams[0].id,
        position="1B",
        age=26,
        debut_age=22,
        peak_age=28,
        bats="R",
        throws="R",
    )
    db.add(player)
    db.flush()
    db.add(
        PlayerSeasonStats(
            player_id=player.id,
            season=2000,
            team_id=teams[0].id,
            games=4,
            pa=20,
            ab=18,
            hits=8,
            hr=2,
            bb=2,
            so=3,
            avg=0.444,
            obp=0.500,
            slg=0.722,
            ops=1.222,
            ops_plus=150,
        )
    )
    db.commit()
    return league, teams, player


def test_yearbook_freezes_champs_awards_and_blurbs_across_seasons() -> None:
    _wipe()
    db = SessionLocal()
    try:
        _league, teams, player = _league_with_batter(db)
        result = process_season_end(2000, db)
        db.commit()
        assert result.get("yearbook") is True

        row = db.scalar(select(YearbookSnapshot).where(YearbookSnapshot.season == 2000))
        assert row is not None
        payload = row.payload
        assert payload["kind"] == "yearbook"
        assert payload["frozen"] is True
        assert payload["top_war_available"] is False
        assert payload["top_war"] is None
        assert any(item.get("team_abbreviation") == "ALA" for item in payload["league_champions"])
        assert payload["awards"]
        assert any(item.get("player_id") == player.id for item in payload["awards"])
        assert payload["top_ops"][0]["player_name"] == "Yearbook Star"
        assert payload["top_ops"][0]["ops"] == 1.222
        assert payload["top_ops"][0]["player_path"] == f"/players/{player.id}"
        assert payload["world_cup"] is None
        for key in ("overview", "champions", "awards", "world_cup", "bq", "leaders"):
            assert isinstance(payload["blurbs"].get(key), str) and payload["blurbs"][key]
        assert "not published" in payload["blurbs"]["leaders"]
        assert "not played" in payload["blurbs"]["world_cup"].lower() or "was not played" in payload["blurbs"]["world_cup"]

        frozen = dict(payload)
        frozen["blurbs"] = {**payload["blurbs"], "overview": "FROZEN BLURB MARKER"}
        row.payload = frozen
        teams[0].name = "Renamed"
        stats = db.scalar(
            select(PlayerSeasonStats).where(
                PlayerSeasonStats.player_id == player.id,
                PlayerSeasonStats.season == 2000,
            )
        )
        assert stats is not None
        stats.ops = 9.999
        db.commit()

        stored = get_yearbook(db, 2000, backfill=False)
        assert stored is not None
        assert stored["blurbs"]["overview"] == "FROZEN BLURB MARKER"
        assert stored["league_champions"][0]["team_name"].startswith("Alpha")
        assert stored["top_ops"][0]["ops"] == 1.222

        teams[0].wins, teams[0].losses = 0, 4
        teams[1].wins, teams[1].losses = 4, 0
        db.commit()
        second = process_season_end(2001, db)
        db.commit()
        assert second.get("yearbook") is True

        still = get_yearbook(db, 2000, backfill=False)
        assert still is not None
        assert still["blurbs"]["overview"] == "FROZEN BLURB MARKER"
        assert any(item.get("team_abbreviation") == "ALA" for item in still["league_champions"])
        later = get_yearbook(db, 2001, backfill=False)
        assert later is not None
        assert any(item.get("team_abbreviation") == "BET" for item in later["league_champions"])
        assert "FROZEN BLURB MARKER" not in later["blurbs"]["overview"]

        api = client.get("/api/almanac/year/2000")
        assert api.status_code == 200
        body = api.json()
        assert body["blurbs"]["overview"] == "FROZEN BLURB MARKER"
        assert body["league_champions"][0]["almanac_path"]
        years = client.get("/api/almanac/years")
        assert years.status_code == 200
        assert years.json()["seasons"] == [2001, 2000]
    finally:
        db.close()


def test_yearbook_stores_world_cup_and_bq_on_the_snapshot() -> None:
    _wipe()
    db = SessionLocal()
    try:
        _league, teams, _player = _league_with_batter(db)
        process_season_end(2000, db)
        db.commit()

        cup = Tournament(
            name="World Cup",
            abbreviation="WC",
            type="international",
            team_source="national",
            season=2000,
            phase="intl_phase_i",
            prestige=5,
            status="complete",
        )
        db.add(cup)
        db.flush()
        stage = TournamentStage(
            tournament_id=cup.id,
            stage_number=1,
            name="Final",
            format="single_elim",
            status="complete",
        )
        db.add(stage)
        db.flush()
        db.add(
            TournamentEntry(
                tournament_id=cup.id,
                stage_id=stage.id,
                team_id=teams[0].id,
                seed=1,
                status="champion",
            )
        )
        db.commit()

        write_yearbook_snapshot(
            db,
            2000,
            bq_summary={
                "changed": [
                    {
                        "nation_id": 42,
                        "name": "Testland",
                        "from": 2,
                        "to": 4,
                        "from_stored": 2.0,
                        "to_stored": 4.25,
                        "from_label": "2",
                        "to_label": "4.25",
                    }
                ]
            },
        )
        db.commit()

        teams[0].name = "After Cup"
        db.commit()

        stored = get_yearbook(db, 2000, backfill=False)
        assert stored is not None
        assert stored["world_cup"]["played"] is True
        assert stored["world_cup"]["champion"]["team_name"].startswith("Alpha")
        assert stored["world_cup"]["almanac_path"] == f"/almanac/tournament/{cup.id}"
        assert stored["world_cup"]["tournament_path"] == f"/tournaments/{cup.id}"
        assert "Alpha" in stored["blurbs"]["world_cup"]
        assert stored["bq_deltas"][0]["name"] == "Testland"
        assert stored["bq_deltas"][0]["nation_path"] == "/nations/42"
        assert "Testland" in stored["blurbs"]["bq"]
        assert "4.25" in stored["blurbs"]["bq"]
    finally:
        db.close()
