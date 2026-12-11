"""SIM-494: division-game records drive division champions, not wildcards."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import Game, LeagueDivision, Team, Tournament
from backend.sim.postseason_entries import resolve_entry_config_teams
from backend.team_records import build_division_record_lookup
from tests.test_create_league import _base_league_payload, client, reset_database


@pytest.fixture(autouse=True)
def _clean_database_after_test():
    yield
    reset_database()


def _create_league_with_division_playoffs() -> tuple[int, dict[str, int]]:
    response = client.post(
        "/api/leagues",
        json=_base_league_payload(
            subleagues=[
                {"name": "Main", "divisions": [{"name": "East"}, {"name": "West"}]}
            ],
            teams=[
                {
                    "name": name,
                    "nick_name": name,
                    "abbreviation": abbreviation,
                    "country": "USA",
                    "subleague": "Main",
                    "division": division,
                }
                for name, abbreviation, division in [
                    ("X", "TXX", "East"),
                    ("Y", "TYY", "East"),
                    ("Z", "TZZ", "East"),
                    ("T", "TTT", "West"),
                ]
            ],
            playoff={
                "enabled": True,
                "mode": "division_winners_wildcards",
                "wildcard_spots": 0,
                "division_standings_basis": "division_games",
            },
        ),
    )
    assert response.status_code == 200, response.text
    league_id = response.json()["id"]

    with SessionLocal() as db:
        teams = {
            team.name: team
            for team in db.scalars(select(Team).where(Team.league_id == league_id)).all()
        }
        return league_id, {name: team.id for name, team in teams.items()}


def _add_game(
    db,
    league_id: int,
    season: int,
    home_id: int,
    away_id: int,
    home_wins: bool,
    *,
    status: str = "final",
    game_type: str = "regular",
) -> None:
    db.add(
        Game(
            league_id=league_id,
            season=season,
            date=date(season, 4, 1),
            home_team_id=home_id,
            away_team_id=away_id,
            home_score=5 if home_wins else 2,
            away_score=2 if home_wins else 5,
            status=status,
            game_type=game_type,
        )
    )


def test_division_game_records_select_champion_and_standings_order() -> None:
    reset_database()
    league_id, team_ids = _create_league_with_division_playoffs()
    with SessionLocal() as db:
        east = db.scalar(
            select(LeagueDivision).where(
                LeagueDivision.league_id == league_id,
                LeagueDivision.name == "East",
            )
        )
        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league_id,
                Tournament.type == "postseason_i",
            )
        )
        assert east is not None
        assert tournament is not None
        assert tournament.entry_config["division_standings_basis"] == "division_games"

        # X: 10-2 in division, 12-8 overall. Y: 8-4 in division, 14-6 overall.
        for home_wins in (True, True):
            _add_game(db, league_id, 2000, team_ids["X"], team_ids["Y"], home_wins)
        for index in range(10):
            _add_game(
                db,
                league_id,
                2000,
                team_ids["X"],
                team_ids["Z"],
                home_wins=index < 8,
            )
        for index in range(10):
            _add_game(
                db,
                league_id,
                2000,
                team_ids["Y"],
                team_ids["Z"],
                home_wins=index < 8,
            )
        for index in range(8):
            _add_game(
                db,
                league_id,
                2000,
                team_ids["X"],
                team_ids["T"],
                home_wins=index < 2,
            )
            _add_game(
                db,
                league_id,
                2000,
                team_ids["Y"],
                team_ids["T"],
                home_wins=index < 6,
            )
        _add_game(
            db,
            league_id,
            2000,
            team_ids["X"],
            team_ids["Y"],
            True,
            status="scheduled",
        )
        _add_game(
            db,
            league_id,
            2000,
            team_ids["X"],
            team_ids["Y"],
            False,
            game_type="playoff",
        )
        db.flush()

        division_records = build_division_record_lookup(
            db,
            season=2000,
            league_id=league_id,
            division_id=east.id,
            team_ids={team_ids["X"], team_ids["Y"], team_ids["Z"]},
        )
        assert division_records[team_ids["X"]] == (10, 2)
        assert division_records[team_ids["Y"]] == (8, 4)

        tournament.entry_config = {
            **tournament.entry_config,
            "rules": [
                {
                    "scope": "division",
                    "scope_id": east.id,
                    "selection": "top_n",
                    "spots": 1,
                },
                {
                    "scope": "league",
                    "selection": "wildcard",
                    "spots": 1,
                },
            ],
            "division_standings_basis": "division_games",
        }
        division_winner = resolve_entry_config_teams(db, tournament)
        assert [team.id for team, _seed in division_winner] == [
            team_ids["X"],
            team_ids["Y"],
        ]

        tournament.entry_config = {
            **tournament.entry_config,
            "division_standings_basis": "overall",
        }
        overall_winner = resolve_entry_config_teams(db, tournament)
        assert [team.id for team, _seed in overall_winner] == [
            team_ids["Y"],
            team_ids["X"],
        ]
        tournament.entry_config = {
            **tournament.entry_config,
            "division_standings_basis": "division_games",
        }
        db.commit()

    response = client.get(f"/api/leagues/{league_id}/standings")
    assert response.status_code == 200, response.text
    east_ids = {team_ids["X"], team_ids["Y"], team_ids["Z"]}
    east_rows = [row for row in response.json() if row["id"] in east_ids]
    assert east_rows[0]["id"] == team_ids["X"]
    assert east_rows[0]["division_record"] == {"wins": 10, "losses": 2}
    assert east_rows[0]["division_record_standing"] == 1


def test_division_game_mode_falls_back_to_overall_when_no_division_games(caplog) -> None:
    reset_database()
    league_id, team_ids = _create_league_with_division_playoffs()
    with SessionLocal() as db:
        east = db.scalar(
            select(LeagueDivision).where(
                LeagueDivision.league_id == league_id,
                LeagueDivision.name == "East",
            )
        )
        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league_id,
                Tournament.type == "postseason_i",
            )
        )
        assert east is not None
        assert tournament is not None
        teams = {
            team.id: team
            for team in db.scalars(select(Team).where(Team.league_id == league_id)).all()
        }
        teams[team_ids["X"]].wins, teams[team_ids["X"]].losses = 12, 8
        teams[team_ids["Y"]].wins, teams[team_ids["Y"]].losses = 14, 6
        teams[team_ids["Z"]].wins, teams[team_ids["Z"]].losses = 2, 18
        tournament.entry_config = {
            **tournament.entry_config,
            "division_standings_basis": "division_games",
        }

        entrants = resolve_entry_config_teams(db, tournament)
        east_winner = next(team for team, _seed in entrants if team.division_id == east.id)
        assert east_winner.id == team_ids["Y"]
        assert "using overall records" in caplog.text


def test_wildcard_uses_overall_record_and_winners_seed_first() -> None:
    """Wildcard ignores division records; division champs keep seeds 1..N."""
    reset_database()
    league_id, team_ids = _create_league_with_division_playoffs()
    with SessionLocal() as db:
        east = db.scalar(
            select(LeagueDivision).where(
                LeagueDivision.league_id == league_id,
                LeagueDivision.name == "East",
            )
        )
        west = db.scalar(
            select(LeagueDivision).where(
                LeagueDivision.league_id == league_id,
                LeagueDivision.name == "West",
            )
        )
        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league_id,
                Tournament.type == "postseason_i",
            )
        )
        assert east is not None and west is not None and tournament is not None

        # X: 10-2 division, 12-8 overall. Y: 8-4 division, 14-6 overall.
        # T is the only West club. X wins East on division record even though
        # Y owns the best overall record and takes the wildcard.
        for index in range(10):
            _add_game(
                db,
                league_id,
                2000,
                team_ids["X"],
                team_ids["Z"],
                home_wins=index < 8,
            )
            _add_game(
                db,
                league_id,
                2000,
                team_ids["Y"],
                team_ids["Z"],
                home_wins=index < 8,
            )
        for home_wins in (True, True):
            _add_game(db, league_id, 2000, team_ids["X"], team_ids["Y"], home_wins)
        for index in range(8):
            _add_game(
                db,
                league_id,
                2000,
                team_ids["T"],
                team_ids["X"],
                home_wins=index < 6,
            )
            _add_game(
                db,
                league_id,
                2000,
                team_ids["T"],
                team_ids["Y"],
                home_wins=index < 2,
            )
        db.flush()

        division_records = build_division_record_lookup(
            db,
            season=2000,
            league_id=league_id,
            division_id=east.id,
            team_ids={team_ids["X"], team_ids["Y"], team_ids["Z"]},
        )
        assert division_records[team_ids["X"]] == (10, 2)
        assert division_records[team_ids["Y"]] == (8, 4)

        tournament.entry_config = {
            **tournament.entry_config,
            "rules": [
                {
                    "scope": "division",
                    "scope_id": east.id,
                    "selection": "top_n",
                    "spots": 1,
                },
                {
                    "scope": "division",
                    "scope_id": west.id,
                    "selection": "top_n",
                    "spots": 1,
                },
                {
                    "scope": "league",
                    "selection": "wildcard",
                    "spots": 1,
                },
            ],
            "division_standings_basis": "division_games",
            "seeding": {
                "order": "rule_order",
                "wildcards_seeded_last": True,
            },
        }
        db.commit()
        entrants = resolve_entry_config_teams(db, tournament)
        assert [team.id for team, _seed in entrants] == [
            team_ids["X"],
            team_ids["T"],
            team_ids["Y"],
        ]
        assert [seed for _team, seed in entrants] == [1, 2, 3]


def test_division_standings_basis_defaults_and_validation() -> None:
    from backend.creation import _division_winners_wildcards_entry_config

    config = _division_winners_wildcards_entry_config(["East", "West"])
    assert config["division_standings_basis"] == "overall"

    config = _division_winners_wildcards_entry_config(
        ["East", "West"], division_standings_basis="division_games"
    )
    assert config["division_standings_basis"] == "division_games"
