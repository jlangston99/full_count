"""SIM-242: team ballpark binding, park API, and relocation history."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import Ballpark, Team, TeamBallparkHistory
from backend.seed import seed_database
from backend.team_ballpark import bind_club_team_ballparks, relocate_team_ballpark
from backend.team_records import resolve_season


client = TestClient(app)


def setup_module() -> None:
    seed_database(force=True)


def test_club_teams_bound_to_seeded_ballparks() -> None:
    """Club teams should get ballpark_id + open tenure history after seed."""
    db = SessionLocal()
    try:
        bind_club_team_ballparks(db)
        db.commit()
        clubs = db.scalars(select(Team).where(Team.league_id.is_not(None))).all()
        assert clubs
        bound = [team for team in clubs if team.ballpark_id is not None]
        assert len(bound) >= 10
        sample = bound[0]
        park = db.get(Ballpark, sample.ballpark_id)
        assert park is not None
        history = db.scalar(
            select(TeamBallparkHistory).where(
                TeamBallparkHistory.team_id == sample.id,
                TeamBallparkHistory.ballpark_id == sample.ballpark_id,
                TeamBallparkHistory.end_season.is_(None),
            )
        )
        assert history is not None
        assert history.ballpark_id == sample.ballpark_id
    finally:
        db.close()


def test_parks_list_api() -> None:
    """Park index API should return id, name, city, and country for each park."""
    response = client.get("/api/parks?limit=200")
    assert response.status_code == 200
    payload = response.json()
    assert isinstance(payload, list)
    assert len(payload) > 0
    sample = payload[0]
    assert "id" in sample
    assert "name" in sample
    assert "city" in sample
    assert "country" in sample
    assert "label" in sample


def test_parks_api_returns_factors_and_tenants() -> None:
    """Park page API should expose factors, docs, fences, and tenants for a seeded park."""
    db = SessionLocal()
    try:
        quito = db.scalar(
            select(Ballpark).where(Ballpark.city == "Quito", Ballpark.country == "Ecuador")
        )
        assert quito is not None
        park_id = quito.id
    finally:
        db.close()

    response = client.get(f"/api/parks/{park_id}")
    assert response.status_code == 200
    payload = response.json()
    assert payload["name"] == "Estadio Olímpico Atahualpa"
    assert payload["park_factors"]["hr"] == 142
    assert "100 as league average" in payload["factor_docs"]
    assert payload["fence_distances_ft"]["cf"] > 0
    assert isinstance(payload["tenants"], list)


def test_parks_by_team_api() -> None:
    """by-team endpoint should resolve a club's bound home park."""
    db = SessionLocal()
    try:
        team = db.scalar(select(Team).where(Team.ballpark_id.is_not(None)).limit(1))
        assert team is not None
        team_id = team.id
        park_id = team.ballpark_id
    finally:
        db.close()

    response = client.get(f"/api/parks/by-team/{team_id}")
    assert response.status_code == 200
    assert response.json()["id"] == park_id


def test_relocation_preserves_old_park_in_history() -> None:
    """Changing a team's park closes prior tenure; old park page still lists the tenant."""
    db = SessionLocal()
    try:
        team = db.scalar(
            select(Team).where(Team.city == "Austin", Team.country == "USA").limit(1)
        )
        if team is None:
            team = db.scalar(select(Team).where(Team.ballpark_id.is_not(None)).limit(1))
        assert team is not None
        old_park_id = team.ballpark_id
        assert old_park_id is not None

        new_park = db.scalar(
            select(Ballpark).where(
                Ballpark.city == "Quito",
                Ballpark.country == "Ecuador",
            )
        )
        assert new_park is not None
        assert new_park.id != old_park_id

        season = resolve_season(db)
        relocate_team_ballpark(db, team, season=season + 1, ballpark=new_park)
        db.commit()

        assert team.ballpark_id == new_park.id
        closed = db.scalar(
            select(TeamBallparkHistory).where(
                TeamBallparkHistory.team_id == team.id,
                TeamBallparkHistory.ballpark_id == old_park_id,
                TeamBallparkHistory.end_season.is_not(None),
            )
        )
        assert closed is not None
        open_row = db.scalar(
            select(TeamBallparkHistory).where(
                TeamBallparkHistory.team_id == team.id,
                TeamBallparkHistory.end_season.is_(None),
            )
        )
        assert open_row is not None
        assert open_row.ballpark_id == new_park.id
        old_park_id_for_api = old_park_id
        team_id = team.id
    finally:
        db.close()

    old_page = client.get(f"/api/parks/{old_park_id_for_api}")
    assert old_page.status_code == 200
    tenants = old_page.json()["tenants"]
    assert any(row["team_id"] == team_id and row["end_season"] is not None for row in tenants)


def test_team_payload_includes_ballpark_card() -> None:
    """Team detail JSON should include a park-context card for bound clubs."""
    db = SessionLocal()
    try:
        team = db.scalar(select(Team).where(Team.ballpark_id.is_not(None)).limit(1))
        assert team is not None
        team_id = team.id
    finally:
        db.close()

    response = client.get(f"/api/teams/{team_id}")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ballpark_id"] is not None
    assert payload["ballpark"] is not None
    assert payload["ballpark"]["name"]
    assert "hr" in payload["ballpark"]["park_factors"]

def test_legacy_save_gains_ballpark_id_column(tmp_path) -> None:
    """Older saves missing teams.ballpark_id must be repaired on schema upgrade."""
    import sqlite3

    from sqlalchemy import text as sql_text

    import backend.database as database
    from backend.models import Team

    legacy = tmp_path / "legacy.sim"
    conn = sqlite3.connect(legacy)
    try:
        conn.executescript(
            """
            CREATE TABLE teams (
                id INTEGER PRIMARY KEY,
                name VARCHAR(120) NOT NULL,
                nick_name VARCHAR(120) NOT NULL,
                abbreviation VARCHAR(12) NOT NULL,
                league_id INTEGER,
                subleague_id INTEGER,
                division_id INTEGER,
                country VARCHAR(80) NOT NULL,
                city VARCHAR(120),
                logo_path VARCHAR(255),
                color_primary VARCHAR(7),
                color_secondary VARCHAR(7),
                wins INTEGER NOT NULL DEFAULT 0,
                losses INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE ballparks (
                id INTEGER PRIMARY KEY,
                name VARCHAR(160) NOT NULL,
                city VARCHAR(120) NOT NULL,
                country VARCHAR(80) NOT NULL
            );
            INSERT INTO teams (id, name, nick_name, abbreviation, league_id, country, city, wins, losses)
            VALUES (1, 'Test', 'Testers', 'TST', 1, 'USA', 'Austin', 0, 0);
            """
        )
        conn.commit()
        cols_before = {row[1] for row in conn.execute("PRAGMA table_info(teams)")}
    finally:
        conn.close()

    assert "ballpark_id" not in cols_before

    previous = database.get_active_db_path()
    database.rebind_engine(legacy)
    try:
        database._migrate_team_ballpark_binding({"teams", "ballparks"})
        with database.engine.connect() as db_conn:
            cols_after = {row[1] for row in db_conn.execute(sql_text("PRAGMA table_info(teams)"))}
            history_tables = {
                row[0]
                for row in db_conn.execute(
                    sql_text("SELECT name FROM sqlite_master WHERE type='table'")
                )
            }
        assert "ballpark_id" in cols_after
        assert "team_ballpark_history" in history_tables
        database._migrate_orm_schema_from_metadata()
        with database.SessionLocal() as db:
            team = db.get(Team, 1)
            assert team is not None
            assert team.ballpark_id is None
    finally:
        if previous is not None:
            database.rebind_engine(previous)
        else:
            database.rebind_engine(memory=True)


def test_null_ballpark_uses_average_100_factors() -> None:
    """Unbound teams should expose neutral 100 park factors (not error)."""
    from backend.ballpark import NEUTRAL_PARK, park_factors_from_ballpark
    from backend.team_ballpark import average_ballpark_summary, ballpark_summary

    assert park_factors_from_ballpark(None) is NEUTRAL_PARK
    assert park_factors_from_ballpark(None).hr == 100.0
    card = ballpark_summary(None)
    assert card["id"] is None
    assert card["is_average"] is True
    assert card["park_factors"]["hr"] == 100
    assert average_ballpark_summary()["park_factors"]["contact"] == 100


def test_create_ballpark_from_factors_api() -> None:
    """Commissioner can create a park via POST /api/parks (factors-first mode)."""
    payload = {
        "name": "Test Authoring Park",
        "city": "Testville",
        "country": "USA",
        "authoring_mode": "factors",
        "park_factors": {
            "hr": 120,
            "double": 95,
            "triple": 90,
            "single": 98,
            "contact": 102,
            "hr_lhb": 118,
            "hr_rhb": 122,
            "double_lhb": 95,
            "double_rhb": 95,
            "triple_lhb": 90,
            "triple_rhb": 90,
            "single_lhb": 98,
            "single_rhb": 98,
            "contact_lhb": 102,
            "contact_rhb": 102,
        },
    }
    response = client.post("/api/parks", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Test Authoring Park"
    assert body["park_factors"]["hr"] == 120
    assert body["fence_distances_ft"]["cf"] > 0


def test_derive_factors_from_dimensions_api() -> None:
    """Dimensions-first authoring can derive park factors."""
    response = client.post(
        "/api/parks/derive-factors",
        json={
            "fence_distances_ft": {
                "lf_pole": 320,
                "lf": 325,
                "lcf_gap": 370,
                "cf": 390,
                "rcf_gap": 370,
                "rf": 325,
                "rf_pole": 320,
            },
            "fence_heights_ft": {
                "lf_pole_height": 8,
                "lf_height": 8,
                "lcf_gap_height": 8,
                "cf_height": 8,
                "rcf_gap_height": 8,
                "rf_height": 8,
                "rf_pole_height": 8,
            },
        },
    )
    assert response.status_code == 200
    factors = response.json()["park_factors"]
    assert factors["hr"] > 100
    assert factors["hr_lhb"] > 0
    assert factors["hr_rhb"] > 0


def test_maltby_park_seeded_on_world_load() -> None:
    """Average-100 Maltby Park in Monroe, USA must exist after seed/repair."""
    from backend.ballpark_seed_data import ensure_maltby_park, seed_ballparks

    db = SessionLocal()
    try:
        seed_ballparks(db)
        db.commit()
        park = db.scalar(
            select(Ballpark).where(
                Ballpark.name == "Maltby Park",
                Ballpark.city == "Monroe",
                Ballpark.country == "USA",
            )
        )
        assert park is not None
        assert park.hr_factor == 100
        assert park.cf_ft == 400
        # Idempotent: calling again does not duplicate
        again = ensure_maltby_park(db)
        db.commit()
        assert again.id == park.id
        count = len(
            db.scalars(
                select(Ballpark).where(
                    Ballpark.name == "Maltby Park",
                    Ballpark.city == "Monroe",
                    Ballpark.country == "USA",
                )
            ).all()
        )
        assert count == 1
    finally:
        db.close()


def test_team_multi_ballpark_rotation() -> None:
    """Teams with multiple assigned parks rotate by home game index."""
    from datetime import date

    from backend.ballpark_rotation import resolve_team_home_ballpark
    from backend.models import Game, TeamBallparkSlot

    db = SessionLocal()
    try:
        team = db.scalar(select(Team).where(Team.league_id.is_not(None)).limit(1))
        assert team is not None
        away = db.scalar(
            select(Team).where(Team.league_id == team.league_id, Team.id != team.id).limit(1)
        )
        assert away is not None
        parks = db.scalars(select(Ballpark).limit(2)).all()
        assert len(parks) >= 2
        park_a, park_b = parks[0], parks[1]
        db.execute(
            TeamBallparkSlot.__table__.delete().where(TeamBallparkSlot.team_id == team.id)
        )
        db.add(TeamBallparkSlot(team_id=team.id, ballpark_id=park_a.id, slot_order=0))
        db.add(TeamBallparkSlot(team_id=team.id, ballpark_id=park_b.id, slot_order=1))
        db.commit()

        game_first = Game(
            home_team_id=team.id,
            away_team_id=away.id,
            season=2099,
            date=date(2099, 6, 1),
            league_id=team.league_id,
        )
        game_second = Game(
            home_team_id=team.id,
            away_team_id=away.id,
            season=2099,
            date=date(2099, 6, 2),
            league_id=team.league_id,
        )
        db.add_all([game_first, game_second])
        db.flush()

        first = resolve_team_home_ballpark(db, game_first, team)
        second = resolve_team_home_ballpark(db, game_second, team)
        assert first is not None and second is not None
        assert first.id == park_a.id
        assert second.id == park_b.id
    finally:
        db.close()


def test_create_edit_park_round_trip_binds_team_and_keeps_history() -> None:
    """Commissioner create/edit stores altitude, capacity, and logo; binding closes the old tenure."""
    from backend.ballpark import park_factors_from_ballpark
    from backend.park_adjustment import altitude_index

    db = SessionLocal()
    try:
        team = db.scalar(
            select(Team).where(Team.league_id.is_not(None), Team.ballpark_id.is_not(None)).limit(1)
        )
        assert team is not None
        team_id = team.id
        old_park_id = team.ballpark_id
        from backend.ballpark_rotation import team_ballpark_slots

        prior_slot_ids = [park.id for park in team_ballpark_slots(db, team.id)]
    finally:
        db.close()

    created = client.post(
        "/api/parks",
        json={
            "name": "Ridge Field",
            "city": "SIM289 Ridge",
            "country": "Testland",
            "authoring_mode": "factors",
            "altitude_ft": 4000,
            "capacity": 38000,
            "logo_path": "/static/logos/ballparks/ridge.png",
            "team_ids": [team_id],
            "park_factors": {"hr": 128},
        },
    )
    assert created.status_code == 200
    body = created.json()
    assert body["park_factors"]["hr"] == 128
    assert body["altitude_ft"] == 4000
    assert body["altitude_factor"] == altitude_index(4000)
    assert body["capacity"] == 38000
    assert body["logo_path"] == "/static/logos/ballparks/ridge.png"
    assert "weather" not in body
    assert team_id in body["assignments"]["team_ids"]

    db = SessionLocal()
    try:
        park = db.get(Ballpark, body["id"])
        factors = park_factors_from_ballpark(park)
        assert factors.hr == 128
        assert factors.altitude == float(altitude_index(4000))
        team = db.get(Team, team_id)
        assert team is not None
        from backend.ballpark_rotation import team_ballpark_slots

        slot_ids = [row.id for row in team_ballpark_slots(db, team.id)]
        assert park.id in slot_ids
        for prior_id in prior_slot_ids:
            assert prior_id in slot_ids
        if not prior_slot_ids:
            assert old_park_id in slot_ids
        open_rows = db.scalars(
            select(TeamBallparkHistory).where(
                TeamBallparkHistory.team_id == team_id,
                TeamBallparkHistory.end_season.is_(None),
            )
        ).all()
        open_park_ids = {row.ballpark_id for row in open_rows}
        assert park.id in open_park_ids
        if not prior_slot_ids:
            assert old_park_id in open_park_ids
    finally:
        db.close()

    edited = client.patch(
        f"/api/parks/{body['id']}",
        json={"altitude_ft": 2000, "capacity": 41000, "logo_path": "/static/logos/ballparks/ridge-night.png"},
    )
    assert edited.status_code == 200
    edited_body = edited.json()
    assert edited_body["altitude_ft"] == 2000
    assert edited_body["altitude_factor"] == altitude_index(2000)
    assert edited_body["capacity"] == 41000
    assert edited_body["park_factors"]["hr"] == 128

    again = client.get(f"/api/parks/{body['id']}")
    assert again.status_code == 200
    assert again.json()["capacity"] == 41000
    assert again.json()["altitude_factor"] == altitude_index(2000)


def test_city_defaults_include_altitude_and_seed_template() -> None:
    """Fill-from-city returns elevation plus the seeded factor template when one exists."""
    quito = client.get("/api/parks/city-defaults", params={"city": "Quito", "country": "Ecuador"})
    assert quito.status_code == 200
    quito_body = quito.json()
    assert quito_body["altitude_ft"] == 9350
    assert quito_body["matched_seed"] is True
    assert quito_body["park_factors"]["hr"] == 142
    assert quito_body["existing_park_id"]

    denver = client.get("/api/parks/city-defaults", params={"city": "Denver", "country": "USA"})
    assert denver.status_code == 200
    denver_body = denver.json()
    assert denver_body["altitude_ft"] == 5280
    assert denver_body["matched_seed"] is False
    assert denver_body["park_factors"]["hr"] == 100
    assert denver_body["capacity"] is None


def test_park_adjusted_leaderboard_changes_rates_not_counting_stats() -> None:
    """Leaderboard adjustment uses the club park and leaves counting stats raw."""
    from backend.park_adjustment import park_scalar_for_ballpark
    from backend.routers.stats import _apply_leader_park_scalars

    db = SessionLocal()
    try:
        team = db.scalar(select(Team).where(Team.ballpark_id.is_not(None)).limit(1))
        assert team is not None
        park = db.get(Ballpark, team.ballpark_id)
        assert park is not None
        park.hr_factor = 150
        park.double_factor = 120
        park.altitude_ft = 4000
        db.flush()
        scalar = park_scalar_for_ballpark(park)
        assert scalar > 1.05
        row = {
            "player_id": 1,
            "team_id": team.id,
            "ops": 1.0,
            "avg": 0.300,
            "hr": 30,
            "hits": 100,
            "pa": 400,
            "so": 70,
            "era": 4.20,
            "ops_plus": 120,
            "era_plus": 100,
        }
        _apply_leader_park_scalars(db, [row], {team.id: team}, park_adjusted=True)
        assert row["park_scalar"] == scalar
        assert row["hr"] == 30
        assert row["hits"] == 100
        assert row["pa"] == 400
        assert row["so"] == 70
        assert row["ops"] == round(1.0 / scalar, 3)
        assert row["ops"] < 1.0
        assert row["era"] < 4.20
        assert row["ops_plus"] < 120
        assert row["era_plus"] > 100
        db.rollback()
    finally:
        db.close()

    response = client.get(
        "/api/leaderboards/batting",
        params={"park_adjusted": "true", "limit": 1, "min_pa": 1, "stat": "ops"},
    )
    assert response.status_code == 200
    assert response.json()["park_adjusted"] is True


def test_team_editor_assigns_hill_country_san_antonio_and_austin() -> None:
    """A club can hold two home parks and play in both cities from the team editor."""
    db = SessionLocal()
    try:
        team = db.scalar(select(Team).where(Team.abbreviation == "HCS"))
        assert team is not None
        team_id = team.id
        san_antonio = db.scalar(
            select(Ballpark).where(Ballpark.city == "San Antonio", Ballpark.country == "USA")
        )
        austin = db.scalar(select(Ballpark).where(Ballpark.city == "Austin", Ballpark.country == "USA"))
        assert san_antonio is not None and austin is not None
        san_antonio_id = san_antonio.id
        austin_id = austin.id
    finally:
        db.close()

    # UAT started from a single city and a single park. Saving cities plus
    # ballpark_ids in one request must not collide on slot_order.
    single = client.patch(
        f"/api/teams/{team_id}",
        json={
            "country": "USA",
            "city": "San Antonio",
            "home_venue_policy": "own",
            "cities": ["San Antonio"],
            "ballpark_ids": [san_antonio_id],
        },
    )
    assert single.status_code == 200, single.text

    response = client.patch(
        f"/api/teams/{team_id}",
        json={
            "country": "USA",
            "city": "San Antonio / Austin",
            "home_venue_policy": "own",
            "cities": ["San Antonio", "Austin"],
            "ballpark_ids": [san_antonio_id, austin_id],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "San Antonio" in (body.get("city") or "")
    assert "Austin" in (body.get("city") or "")
    assert san_antonio_id in body["ballpark_ids"]
    assert austin_id in body["ballpark_ids"]
    assert {park["city"] for park in body["ballparks"]} >= {"San Antonio", "Austin"}

    db = SessionLocal()
    try:
        from backend.ballpark_rotation import team_ballpark_slots

        team = db.get(Team, team_id)
        slot_cities = [park.city for park in team_ballpark_slots(db, team.id)]
        assert slot_cities == ["San Antonio", "Austin"]
        open_cities = {
            db.get(Ballpark, row.ballpark_id).city
            for row in db.scalars(
                select(TeamBallparkHistory).where(
                    TeamBallparkHistory.team_id == team_id,
                    TeamBallparkHistory.end_season.is_(None),
                )
            ).all()
        }
        assert open_cities == {"San Antonio", "Austin"}
    finally:
        db.close()

    relocated = client.post(
        "/api/commissioner/franchise-events",
        json={
            "event_type": "relocation",
            "team_id": team_id,
            "home_venue_policy": "own",
            "cities": ["San Antonio", "Austin"],
            "ballpark_ids": [austin_id, san_antonio_id],
            "acknowledge_mid_season": True,
        },
    )
    assert relocated.status_code == 200, relocated.text
    db = SessionLocal()
    try:
        from backend.ballpark_rotation import team_ballpark_slots

        team = db.get(Team, team_id)
        assert [park.city for park in team_ballpark_slots(db, team.id)] == ["Austin", "San Antonio"]
        assert "Austin" in (team.city or "")
        assert "San Antonio" in (team.city or "")
    finally:
        db.close()


def test_configure_home_venues_creates_park_when_city_missing() -> None:
    """Own-park bind generates a stadium if that city/country has none."""
    from backend.ballpark import get_ballpark
    from backend.team_ballpark import configure_team_home_venues, ensure_city_ballpark

    db = SessionLocal()
    try:
        team = db.scalar(select(Team).where(Team.league_id.is_not(None)).order_by(Team.id).limit(1))
        assert team is not None
        city = "Generatedburg"
        country = team.country or "USA"
        assert get_ballpark(db, city, country) is None
        configure_team_home_venues(db, team, policy="own", cities=[city], season=2001)
        park = get_ballpark(db, city, country)
        assert park is not None
        assert team.ballpark_id == park.id
        assert city in park.name
        reused = ensure_city_ballpark(db, city, country, team=team)
        assert reused.id == park.id
        db.rollback()
    finally:
        db.close()

