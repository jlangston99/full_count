"""SIM-331: compact nation and player create."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.authoring_create import geography_profile_for_name
from backend.database import SessionLocal
from backend.main import app
from backend.models import Nation, NationRating, Player, PlayerSkills, Team
from backend.names_parser import get_name_generator
from backend.nation_gdp import resolve_gdp_per_capita

client = TestClient(app)

MATCH_NAME = "SIM331 Matchland"
CUSTOM_NAME = "SIM331 Customia"
DUPLICATE_NAME = "SIM331 Duplicate"
PLAYER_NAME = "SIM331 Batter"
FREE_AGENT_NAME = "SIM331 Free Agent"
CLUB_NAME = "SIM331 Club"


def _japan_profile():
    profile = get_name_generator().get_nation("Japan")
    assert profile is not None
    return profile


def _cleanup_nation(name: str) -> None:
    db = SessionLocal()
    try:
        nation = db.scalar(select(Nation).where(Nation.name == name))
        if nation is not None:
            rating = db.get(NationRating, nation.id)
            if rating is not None:
                db.delete(rating)
            db.delete(nation)
            db.flush()
        team = db.scalar(
            select(Team).where(Team.league_id.is_(None), Team.name == name, Team.country == name)
        )
        if team is not None:
            db.delete(team)
        db.commit()
    finally:
        db.close()


def _cleanup_player(name: str) -> None:
    db = SessionLocal()
    try:
        for player in db.scalars(select(Player).where(Player.name == name)).all():
            db.delete(player)
        db.commit()
    finally:
        db.close()


def _cleanup_club() -> None:
    db = SessionLocal()
    try:
        team = db.scalar(select(Team).where(Team.name == CLUB_NAME, Team.abbreviation == "S331"))
        if team is not None:
            for player in db.scalars(select(Player).where(Player.team_id == team.id)).all():
                db.delete(player)
            db.delete(team)
            db.commit()
    finally:
        db.close()


def _disposable_club_id() -> int:
    """A club row that exists only for this test. Not a national-team shell."""
    _cleanup_club()
    db = SessionLocal()
    try:
        team = Team(
            name=CLUB_NAME,
            nick_name="Nine",
            abbreviation="S331",
            country="SIM331 Land",
            city="Test City",
            league_id=None,
        )
        db.add(team)
        db.commit()
        db.refresh(team)
        return team.id
    finally:
        db.close()


def test_geography_profile_matches_japan_ignoring_case():
    payload = client.get("/api/nations/geography-profile", params={"name": "  japan "})
    assert payload.status_code == 200
    body = payload.json()
    japan = _japan_profile()
    assert body["matched"] is True
    assert body["name"] == japan.name
    assert body["abbreviation"] == japan.abbreviation
    assert body["region"] == japan.region_code
    assert body["population"] == japan.population


def test_create_nation_copies_geography_profile_and_national_team(monkeypatch):
    japan = _japan_profile()

    def fake_profile(name: str):
        if (name or "").strip().casefold() == MATCH_NAME.casefold():
            return SimpleNamespace(
                name=MATCH_NAME,
                abbreviation=japan.abbreviation,
                continent=japan.continent,
                region_code=japan.region_code,
                population=japan.population,
                primary_etid=japan.primary_etid,
                ethnicity_weights=japan.ethnicity_weights,
                baseball_quality=japan.baseball_quality,
            )
        return geography_profile_for_name(name)

    monkeypatch.setattr("backend.authoring_create.geography_profile_for_name", fake_profile)
    _cleanup_nation(MATCH_NAME)
    try:
        created = client.post(
            "/api/nations",
            json={"name": MATCH_NAME, "abbreviation": "NOPE", "baseball_quality": 4},
        )
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["name"] == MATCH_NAME
        assert body["abbreviation"] == japan.abbreviation
        assert body["region"] == japan.region_code
        assert body["population"] == japan.population
        assert body["gdp_per_capita"] == resolve_gdp_per_capita(
            abbreviation=japan.abbreviation,
            continent=japan.continent,
        )
        assert body["baseball_quality"] == 4
        assert body["team_id"]

        listed = client.get("/api/nations")
        assert listed.status_code == 200
        row = next(item for item in listed.json() if item["name"] == MATCH_NAME)
        assert row["team_id"] == body["team_id"]
        roster = client.get(f"/api/teams/{body['team_id']}")
        assert roster.status_code == 200
        assert roster.json()["name"] == MATCH_NAME
    finally:
        _cleanup_nation(MATCH_NAME)


def test_create_custom_nation_keeps_typed_abbreviation():
    _cleanup_nation(CUSTOM_NAME)
    try:
        created = client.post(
            "/api/nations",
            json={"name": CUSTOM_NAME, "abbreviation": "smc", "baseball_quality": 2},
        )
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["abbreviation"] == "SMC"
        assert body["baseball_quality"] == 2
        assert body["team_id"]
        assert body["population"] == 0
    finally:
        _cleanup_nation(CUSTOM_NAME)


def test_create_nation_rejects_a_name_already_in_the_world():
    _cleanup_nation(DUPLICATE_NAME)
    try:
        first = client.post(
            "/api/nations",
            json={"name": DUPLICATE_NAME, "abbreviation": "DUP", "baseball_quality": 1},
        )
        assert first.status_code == 200, first.text
        response = client.post("/api/nations", json={"name": DUPLICATE_NAME, "baseball_quality": 1})
        assert response.status_code == 409
    finally:
        _cleanup_nation(DUPLICATE_NAME)


def test_create_player_identity_only_and_skills_page_payload():
    # Bind SessionLocal to the active world before inserting the disposable club.
    assert client.get("/api/world/status").status_code == 200
    team_id = _disposable_club_id()
    _cleanup_player(PLAYER_NAME)
    _cleanup_player(FREE_AGENT_NAME)
    try:
        created = client.post(
            "/api/players",
            json={"name": PLAYER_NAME, "position": "ss", "team_id": team_id, "age": 24},
        )
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["id"]
        assert body["name"] == PLAYER_NAME
        assert body["position"] == "SS"
        assert body["team_id"] == team_id
        assert body["age"] == 24
        assert body["bats"] == "R"
        assert body["throws"] == "R"
        assert body["player_status"] == "pro"
        assert body["peak_age"] == 24

        detail = client.get(f"/api/players/{body['id']}")
        assert detail.status_code == 200
        assert detail.json()["skills_history"] == []

        db = SessionLocal()
        try:
            player = db.get(Player, body["id"])
            assert player is not None
            assert player.debut_age == 24
            skills = db.scalars(select(PlayerSkills).where(PlayerSkills.player_id == player.id)).all()
            assert skills == []
        finally:
            db.close()

        free_agent = client.post(
            "/api/players",
            json={"name": FREE_AGENT_NAME, "position": "CF", "team_id": None, "age": 19},
        )
        assert free_agent.status_code == 200, free_agent.text
        free_body = free_agent.json()
        assert free_body["team_id"] is None
        assert free_body["player_status"] == "free_agent"
        assert free_body["is_active"] is True
    finally:
        _cleanup_player(PLAYER_NAME)
        _cleanup_player(FREE_AGENT_NAME)
        _cleanup_club()
