"""FILE GUIDE
Tests for POST /api/leagues create flow: region/country catalog, Club type default,
optional playoff tournament wiring, and blank structure names using league abbreviation.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import LeagueDivision, LeagueSubLeague, Tournament, TournamentStage
from backend.seed import reset_database


client = TestClient(app)


def _base_league_payload(**overrides):
    payload = {
        "name": "Test Diamond League",
        "abbreviation": "TDL",
        "region": "Europe",
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": 162},
        "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
        "teams": [
            {
                "name": "Paris",
                "nick_name": "Lights",
                "abbreviation": "PAR",
                "country": "France",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Berlin",
                "nick_name": "Bears",
                "abbreviation": "BER",
                "country": "Germany",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Rome",
                "nick_name": "Wolves",
                "abbreviation": "ROM",
                "country": "Italy",
                "subleague": "Main",
                "division": "Main",
            },
            {
                "name": "Madrid",
                "nick_name": "Suns",
                "abbreviation": "MAD",
                "country": "Spain",
                "subleague": "Main",
                "division": "Main",
            },
        ],
    }
    payload.update(overrides)
    return payload


def test_create_league_uses_catalog_region_and_club_type() -> None:
    reset_database()
    response = client.post("/api/leagues", json=_base_league_payload(type="major"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["region"] == "Europe"
    assert body["type"] == "Club"
    assert body["prestige"] >= 1


def test_create_league_accepts_country_as_region() -> None:
    reset_database()
    response = client.post("/api/leagues", json=_base_league_payload(region="Japan"))
    assert response.status_code == 200, response.text
    assert response.json()["region"] == "Japan"


def test_create_league_rejects_unknown_region() -> None:
    reset_database()
    response = client.post("/api/leagues", json=_base_league_payload(region="Worldwide"))
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "world-map region" in detail
    assert "nation name" in detail


def test_create_league_blank_structure_uses_abbreviation() -> None:
    reset_database()
    response = client.post(
        "/api/leagues",
        json=_base_league_payload(
            subleagues=[{"name": "", "divisions": [{"name": ""}]}],
            teams=[
                {
                    "name": "Paris",
                    "nick_name": "Lights",
                    "abbreviation": "PAR",
                    "country": "France",
                    "subleague": "",
                    "division": "",
                },
                {
                    "name": "Berlin",
                    "nick_name": "Bears",
                    "abbreviation": "BER",
                    "country": "Germany",
                    "subleague": "",
                    "division": "",
                },
                {
                    "name": "Rome",
                    "nick_name": "Wolves",
                    "abbreviation": "ROM",
                    "country": "Italy",
                    "subleague": "",
                    "division": "",
                },
                {
                    "name": "Madrid",
                    "nick_name": "Suns",
                    "abbreviation": "MAD",
                    "country": "Spain",
                    "subleague": "",
                    "division": "",
                },
            ],
        ),
    )
    assert response.status_code == 200, response.text
    league = response.json()

    db = SessionLocal()
    try:
        sub = db.scalar(select(LeagueSubLeague).where(LeagueSubLeague.league_id == league["id"]))
        div = db.scalar(select(LeagueDivision).where(LeagueDivision.league_id == league["id"]))
        assert sub is not None and sub.name == "TDL"
        assert div is not None and div.name == "TDL"
        assert sub.name != "Main"
    finally:
        db.close()


def test_create_league_with_top_n_playoffs() -> None:
    reset_database()
    response = client.post(
        "/api/leagues",
        json=_base_league_payload(
            playoff={
                "enabled": True,
                "mode": "top_n",
                "top_n": 4,
                "series_length": 7,
            }
        ),
    )
    assert response.status_code == 200, response.text
    league = response.json()

    db = SessionLocal()
    try:
        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league["id"],
                Tournament.type == "postseason_i",
            )
        )
        assert tournament is not None
        assert tournament.is_recurring is True
        assert tournament.recurrence_years == 1
        assert tournament.entry_config is not None
        rules = tournament.entry_config.get("rules") or []
        assert len(rules) == 1
        assert rules[0]["scope"] == "league"
        assert rules[0]["selection"] == "top_n"
        assert rules[0]["spots"] == 4

        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        assert stage.format == "single_elim"
        assert stage.config.get("team_count") == 4
        assert stage.config.get("rounds")[0]["games"] == 7
    finally:
        db.close()


def test_create_league_with_division_winners_and_wildcards() -> None:
    reset_database()
    payload = _base_league_payload(
        subleagues=[
            {
                "name": "Main",
                "divisions": [{"name": "East"}, {"name": "West"}],
            }
        ],
        teams=[
            {
                "name": "Paris",
                "nick_name": "Lights",
                "abbreviation": "PAR",
                "country": "France",
                "subleague": "Main",
                "division": "East",
            },
            {
                "name": "Berlin",
                "nick_name": "Bears",
                "abbreviation": "BER",
                "country": "Germany",
                "subleague": "Main",
                "division": "East",
            },
            {
                "name": "Rome",
                "nick_name": "Wolves",
                "abbreviation": "ROM",
                "country": "Italy",
                "subleague": "Main",
                "division": "West",
            },
            {
                "name": "Madrid",
                "nick_name": "Suns",
                "abbreviation": "MAD",
                "country": "Spain",
                "subleague": "Main",
                "division": "West",
            },
        ],
        playoff={
            "enabled": True,
            "mode": "division_winners_wildcards",
            "wildcard_spots": 2,
            "series_length": 5,
            "avoid_divisional_matchups": True,
            "seeding_order": "league_standing",
        },
    )
    response = client.post("/api/leagues", json=payload)
    assert response.status_code == 200, response.text
    league = response.json()

    db = SessionLocal()
    try:
        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league["id"],
                Tournament.type == "postseason_i",
            )
        )
        assert tournament is not None
        assert tournament.is_recurring is True
        assert tournament.recurrence_years == 1
        rules = tournament.entry_config.get("rules") or []
        assert len(rules) == 3
        assert sum(rule["spots"] for rule in rules) == 4
        assert any(rule["selection"] == "wildcard" and rule["spots"] == 2 for rule in rules)
        for rule in rules:
            if rule["scope"] == "division":
                assert rule.get("scope_id") is not None
        seeding = tournament.entry_config.get("seeding") or {}
        assert seeding.get("order") == "league_standing"
        assert seeding.get("wildcards_seeded_last") is not True

        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        assert stage.config.get("rounds")[0]["games"] == 5
        assert stage.config.get("avoid_divisional_matchups") is True

        from backend.creation import league_playoff_summary

        summary = league_playoff_summary(db, league["id"])
        assert summary.get("seeding_order") == "league_standing"
    finally:
        db.close()
