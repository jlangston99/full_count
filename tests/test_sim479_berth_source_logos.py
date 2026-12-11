"""SIM-479: GAC berth source cells must expose resolvable source identities."""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_league_from_payload, create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import QualifierSpot, Tournament
from backend.seed import seed_database
from backend.serializers import qualifier_spot_payloads


def _league(db, *, name: str, abbreviation: str):
    return create_league_from_payload(
        db,
        {
            "name": name,
            "abbreviation": abbreviation,
            "region": "Eastern Asia",
            "type": "Club",
            "level": "1",
            "schedule": {"config_type": "total_games", "total_games": 8},
            "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
            "teams": [
                {
                    "name": f"{abbreviation} One",
                    "nick_name": "One",
                    "abbreviation": f"{abbreviation}1",
                    "country": "Nepal",
                    "city": "Kathmandu",
                },
                {
                    "name": f"{abbreviation} Two",
                    "nick_name": "Two",
                    "abbreviation": f"{abbreviation}2",
                    "country": "Nepal",
                    "city": "Pokhara",
                },
            ],
        },
    )


def _tournament(db, *, name: str, abbreviation: str, season: int, league_id: int | None = None):
    return create_tournament_from_payload(
        db,
        {
            "name": name,
            "abbreviation": abbreviation,
            "type": (
                "postseason_i"
                if league_id
                else "gac" if abbreviation.startswith("GAC") else "league_cup"
            ),
            "phase": (
                "postseason_i"
                if league_id
                else "postseason_ii" if abbreviation.startswith("GAC") else "preseason_phase_i"
            ),
            "season": season,
            "league_id": league_id,
            "team_source": "club",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Final",
                    "format": "single_elim",
                    "config": {"team_count": 2, "seeded": True, "default_games": 1},
                }
            ],
        },
    )


def _spot(db, *, target: Tournament, source: Tournament | None, league_id: int | None):
    spot = QualifierSpot(
        target_season=target.season,
        target_tournament_id=target.id,
        target_series_key="abbr:gac",
        source_tournament_id=source.id if source is not None else None,
        source_league_id=league_id,
        qualifier_type="league_at_large" if source is None else "tournament_winner",
        spots=1,
        status="pending",
    )
    db.add(spot)
    db.flush()
    return spot


def test_tournament_source_serializes_logo_and_name() -> None:
    """A real tournament logo must be available to the Source cell."""
    seed_database()
    db = SessionLocal()
    try:
        league = _league(db, name="Source League", abbreviation="SRL")
        target = _tournament(db, name="Global Assembly of Champions", abbreviation="GAC", season=2400)
        source = _tournament(
            db,
            name="World Baseball Classic",
            abbreviation="WBC",
            season=2400,
            league_id=None,
        )
        source.logo_path = "/static/logos/tournaments/world_baseball_classic_wbc_000089_cd0001.png"
        db.flush()
        spot = _spot(db, target=target, source=source, league_id=None)

        row = qualifier_spot_payloads(db, [spot])[0]
        assert row["source_tournament_name"] == "World Baseball Classic"
        assert row["source_tournament"]["id"] == source.id
        assert row["source_tournament"]["logo_path"].endswith(
            "world_baseball_classic_wbc_000089_cd0001.png"
        )
        assert row["source_tournament"]["logo_missing"] is False
        assert row["source_league"] is None
        assert league.id is not None
    finally:
        db.close()


def test_inferred_source_league_serializes_when_clone_dropped_id() -> None:
    """A source tournament's league must still provide a logo/name (SIM-479)."""
    seed_database()
    db = SessionLocal()
    try:
        league = _league(db, name="Pacific Baseball League Test", abbreviation="PBLT")
        league.logo_path = "/static/logos/leagues/pacific_baseball_league_pbl_d70916_000000.png"
        db.flush()
        target = _tournament(db, name="Global Assembly of Champions", abbreviation="GAC2", season=2401)
        source = _tournament(
            db,
            name="Pacific Baseball League Playoffs",
            abbreviation="PBLP",
            season=2401,
            league_id=league.id,
        )
        spot = _spot(db, target=target, source=source, league_id=None)

        row = qualifier_spot_payloads(db, [spot])[0]
        assert row["source_tournament_name"] == "Pacific Baseball League Playoffs"
        assert row["source_tournament"]["logo_missing"] is True
        assert row["source_league_id"] == league.id
        assert row["source_league_name"] == "Pacific Baseball League Test"
        assert row["source_league"]["logo_path"].endswith(
            "pacific_baseball_league_pbl_d70916_000000.png"
        )
    finally:
        db.close()


def test_direct_league_source_still_serializes_as_before() -> None:
    """Keep the previously working direct source_league row unchanged."""
    seed_database()
    db = SessionLocal()
    try:
        league = _league(db, name="Direct League", abbreviation="DIR")
        league.logo_path = "/static/logos/leagues/pacific_baseball_league_pbl_d70916_000000.png"
        db.flush()
        target = _tournament(db, name="Global Assembly of Champions", abbreviation="GAC3", season=2402)
        spot = _spot(db, target=target, source=None, league_id=league.id)

        row = qualifier_spot_payloads(db, [spot])[0]
        assert row["source_tournament"] is None
        assert row["source_league_id"] == league.id
        assert row["source_league_name"] == "Direct League"
        assert row["source_league"]["logo_path"].endswith(
            "pacific_baseball_league_pbl_d70916_000000.png"
        )
    finally:
        db.close()


def test_open_source_stays_unresolved_without_fake_identity() -> None:
    """Open/unassigned berths must not invent a logo or entity."""
    seed_database()
    db = SessionLocal()
    try:
        target = _tournament(db, name="Global Assembly of Champions", abbreviation="GAC4", season=2403)
        spot = _spot(db, target=target, source=None, league_id=None)

        row = qualifier_spot_payloads(db, [spot])[0]
        assert row["source_tournament"] is None
        assert row["source_league"] is None
        assert row["source_league_name"] is None
    finally:
        db.close()


def test_inbound_qualifiers_endpoint_returns_source_identities() -> None:
    """The GAC berths endpoint must expose the source payloads to the UI."""
    from fastapi.testclient import TestClient

    from backend.main import app

    seed_database()
    db = SessionLocal()
    try:
        gac = db.scalar(select(Tournament).where(Tournament.type == "gac"))
        assert gac is not None
        gac_id = gac.id
        league = _league(db, name="Endpoint League", abbreviation="END")
        league.logo_path = "/static/logos/leagues/pacific_baseball_league_pbl_d70916_000000.png"
        db.flush()
        source = _tournament(
            db,
            name="Endpoint League Playoffs",
            abbreviation="ENDP",
            season=gac.season,
            league_id=league.id,
        )
        source_id = source.id
        _spot(db, target=gac, source=source, league_id=None)
        db.commit()
    finally:
        db.close()

    response = TestClient(app).get(f"/api/tournaments/{gac_id}/inbound-qualifiers")
    assert response.status_code == 200
    row = next(
        item
        for item in response.json()
        if item["source_tournament_id"] == source_id
    )
    assert row["source_league_name"] == "Endpoint League"
    assert row["source_league"]["logo_path"].endswith(
        "pacific_baseball_league_pbl_d70916_000000.png"
    )
