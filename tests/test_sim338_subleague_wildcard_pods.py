"""SIM-338: even wildcards per subleague; 2/4 pods until Final 2/4; 3 mixes."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import SessionLocal
from backend.main import app
from backend.models import Tournament, TournamentAdvancementRule, TournamentStage
from backend.seed import reset_database
from backend.seed_data import (
    league_playoff_uses_subleague_pods,
    split_wildcard_spots_across_subleagues,
)


client = TestClient(app)


def _team(name: str, abbr: str, country: str, subleague: str, division: str) -> dict:
    return {
        "name": name,
        "nick_name": name,
        "abbreviation": abbr,
        "country": country,
        "subleague": subleague,
        "division": division,
    }


def _two_sub_league_payload(**playoff_overrides) -> dict:
    playoff = {
        "enabled": True,
        "mode": "division_winners_wildcards",
        "wildcard_spots": 2,
        "series_length": 5,
        **playoff_overrides,
    }
    return {
        "name": "Twin Subleague League",
        "abbreviation": "TSL",
        "region": "Europe",
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": 162},
        "subleagues": [
            {"name": "North", "divisions": [{"name": "East"}, {"name": "West"}]},
            {"name": "South", "divisions": [{"name": "East"}, {"name": "West"}]},
        ],
        "teams": [
            _team("Oslo", "OSL", "Norway", "North", "East"),
            _team("Stockholm", "STO", "Sweden", "North", "East"),
            _team("Helsinki", "HEL", "Finland", "North", "West"),
            _team("Copenhagen", "COP", "Denmark", "North", "West"),
            _team("Rome", "ROM", "Italy", "South", "East"),
            _team("Madrid", "MAD", "Spain", "South", "East"),
            _team("Lisbon", "LIS", "Portugal", "South", "West"),
            _team("Athens", "ATH", "Greece", "South", "West"),
        ],
        "playoff": playoff,
    }


def test_split_wildcard_spots_requires_even_when_r1() -> None:
    assert split_wildcard_spots_across_subleagues(4, 2, require_even=True) == [2, 2]
    try:
        split_wildcard_spots_across_subleagues(3, 2, require_even=True)
        raise AssertionError("expected ValueError for odd wildcards")
    except ValueError:
        pass
    assert split_wildcard_spots_across_subleagues(3, 2, require_even=False) == [2, 1]


def test_league_playoff_uses_subleague_pods_helpers() -> None:
    assert league_playoff_uses_subleague_pods(2, 8) is True
    assert league_playoff_uses_subleague_pods(4, 8) is True
    assert league_playoff_uses_subleague_pods(3, 8) is False
    assert league_playoff_uses_subleague_pods(4, 4) is False
    assert league_playoff_uses_subleague_pods(1, 4) is False


def test_create_league_two_subleagues_splits_wildcards_and_pods() -> None:
    reset_database()
    # 4 division winners + 4 wildcards = 8; 2 per subleague → pods of 4 → Final 2
    response = client.post(
        "/api/leagues",
        json=_two_sub_league_payload(wildcard_spots=4),
    )
    assert response.status_code == 200, response.text
    league_id = response.json()["id"]

    db = SessionLocal()
    try:
        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league_id,
                Tournament.type == "postseason_i",
                Tournament.is_recurring.is_(True),
            )
        )
        assert tournament is not None
        rules = tournament.entry_config.get("rules") or []
        wildcard_rules = [rule for rule in rules if rule.get("selection") == "wildcard"]
        assert len(wildcard_rules) == 2
        assert all(rule.get("scope") == "subleague" for rule in wildcard_rules)
        assert all(rule.get("spots") == 2 for rule in wildcard_rules)
        assert all(rule.get("scope_id") is not None for rule in wildcard_rules)
        seeding = tournament.entry_config.get("seeding") or {}
        assert seeding.get("group_by_subleague") is True

        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number.asc())
            ).all()
        )
        assert len(stages) == 2
        assert stages[0].name == "Subleague Playoffs"
        assert stages[0].config.get("independent_bracket_count") == 2
        assert stages[0].config.get("teams_per_bracket") == 4
        assert stages[0].config.get("opening_seed_allocation") == "contiguous"
        assert stages[0].config.get("encourage_divisional_matchups") is True
        assert stages[1].name == "Final 2"
        assert stages[1].config.get("team_count") == 2

        rules_out = list(
            db.scalars(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == stages[0].id
                )
            ).all()
        )
        assert len(rules_out) == 1
        assert rules_out[0].to_stage_id == stages[1].id
        assert rules_out[0].spots == 2
    finally:
        db.close()


def test_create_league_rejects_uneven_wildcards_across_subleagues() -> None:
    reset_database()
    response = client.post("/api/leagues", json=_two_sub_league_payload(wildcard_spots=3))
    assert response.status_code == 400
    assert "divisible" in response.text.lower() or "wildcard" in response.text.lower()


def test_create_league_three_subleagues_even_wildcards_mixed_bracket() -> None:
    reset_database()
    # 3 subleagues, uneven division counts (2+1+1) → 4 winners, 0 wildcards, mixed bracket (no pods).
    payload = {
        "name": "Triple Sub League",
        "abbreviation": "TRL",
        "region": "Europe",
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": 162},
        "subleagues": [
            {"name": "A", "divisions": [{"name": "East"}, {"name": "West"}]},
            {"name": "B", "divisions": [{"name": "Main"}]},
            {"name": "C", "divisions": [{"name": "Main"}]},
        ],
        "teams": [
            _team("A1", "A1", "France", "A", "East"),
            _team("A2", "A2", "France", "A", "East"),
            _team("A3", "A3", "Spain", "A", "West"),
            _team("A4", "A4", "Spain", "A", "West"),
            _team("B1", "B1", "Germany", "B", "Main"),
            _team("B2", "B2", "Germany", "B", "Main"),
            _team("C1", "C1", "Italy", "C", "Main"),
            _team("C2", "C2", "Italy", "C", "Main"),
        ],
        "playoff": {
            "enabled": True,
            "mode": "division_winners_wildcards",
            "wildcard_spots": 0,
            "series_length": 5,
        },
    }
    response = client.post("/api/leagues", json=payload)
    assert response.status_code == 200, response.text
    league_id = response.json()["id"]

    db = SessionLocal()
    try:
        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league_id,
                Tournament.type == "postseason_i",
            )
        )
        assert tournament is not None
        wildcard_rules = [
            rule
            for rule in (tournament.entry_config.get("rules") or [])
            if rule.get("selection") == "wildcard"
        ]
        assert wildcard_rules == []
        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number.asc())
            ).all()
        )
        assert len(stages) == 1
        assert stages[0].name == "Playoffs"
        assert not stages[0].config.get("independent_bracket_count")
        # Hierarchy default encourage for 2+ subleagues
        assert stages[0].config.get("encourage_divisional_matchups") is True
    finally:
        db.close()


def test_create_league_four_subleagues_pods_to_final_four() -> None:
    reset_database()
    payload = {
        "name": "Quad Sub League",
        "abbreviation": "QSL",
        "region": "Europe",
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": 162},
        "subleagues": [
            {"name": "A", "divisions": [{"name": "Main"}]},
            {"name": "B", "divisions": [{"name": "Main"}]},
            {"name": "C", "divisions": [{"name": "Main"}]},
            {"name": "D", "divisions": [{"name": "Main"}]},
        ],
        "teams": [
            _team("A1", "A1", "France", "A", "Main"),
            _team("A2", "A2", "France", "A", "Main"),
            _team("B1", "B1", "Germany", "B", "Main"),
            _team("B2", "B2", "Germany", "B", "Main"),
            _team("C1", "C1", "Italy", "C", "Main"),
            _team("C2", "C2", "Italy", "C", "Main"),
            _team("D1", "D1", "Spain", "D", "Main"),
            _team("D2", "D2", "Spain", "D", "Main"),
        ],
        # 4 winners + 4 wildcards = 8 → 4 pods of 2 → Final 4
        "playoff": {
            "enabled": True,
            "mode": "division_winners_wildcards",
            "wildcard_spots": 4,
            "series_length": 7,
        },
    }
    response = client.post("/api/leagues", json=payload)
    assert response.status_code == 200, response.text
    league_id = response.json()["id"]

    db = SessionLocal()
    try:
        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league_id,
                Tournament.type == "postseason_i",
            )
        )
        assert tournament is not None
        wildcard_rules = [
            rule
            for rule in (tournament.entry_config.get("rules") or [])
            if rule.get("selection") == "wildcard"
        ]
        assert len(wildcard_rules) == 4
        assert all(rule.get("spots") == 1 and rule.get("scope") == "subleague" for rule in wildcard_rules)

        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number.asc())
            ).all()
        )
        assert len(stages) == 2
        assert stages[0].config.get("independent_bracket_count") == 4
        assert stages[0].config.get("teams_per_bracket") == 2
        assert stages[1].name == "Final 4"
        assert stages[1].config.get("team_count") == 4
    finally:
        db.close()


def test_single_subleague_still_uses_league_wide_wildcards() -> None:
    reset_database()
    payload = {
        "name": "Single Sub Playoffs",
        "abbreviation": "SSP",
        "region": "Europe",
        "level": "1",
        "uses_dh": True,
        "schedule": {"config_type": "total_games", "total_games": 162},
        "subleagues": [
            {"name": "Main", "divisions": [{"name": "East"}, {"name": "West"}]},
        ],
        "teams": [
            _team("Paris", "PAR", "France", "Main", "East"),
            _team("Berlin", "BER", "Germany", "Main", "East"),
            _team("Rome", "ROM", "Italy", "Main", "West"),
            _team("Madrid", "MAD", "Spain", "Main", "West"),
        ],
        "playoff": {
            "enabled": True,
            "mode": "division_winners_wildcards",
            "wildcard_spots": 2,
            "series_length": 5,
            "avoid_divisional_matchups": True,
        },
    }
    response = client.post("/api/leagues", json=payload)
    assert response.status_code == 200, response.text
    league_id = response.json()["id"]

    db = SessionLocal()
    try:
        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league_id,
                Tournament.type == "postseason_i",
            )
        )
        assert tournament is not None
        wildcard_rules = [
            rule
            for rule in (tournament.entry_config.get("rules") or [])
            if rule.get("selection") == "wildcard"
        ]
        assert len(wildcard_rules) == 1
        assert wildcard_rules[0].get("scope") == "league"
        assert wildcard_rules[0].get("spots") == 2
        stages = list(
            db.scalars(
                select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)
            ).all()
        )
        assert len(stages) == 1
        assert not stages[0].config.get("independent_bracket_count")
        assert stages[0].config.get("avoid_divisional_matchups") is True
    finally:
        db.close()
