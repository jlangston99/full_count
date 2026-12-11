"""SIM-338: even wildcards per subleague + 2/4 subleague pods until Final 2/4."""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import (
    _build_league_playoff_configs,
    _division_winners_wildcards_entry_config,
)
from backend.database import SessionLocal
from backend.models import League, Tournament, TournamentStage
from backend.seed_data import (
    league_playoff_uses_subleague_pods,
    split_wildcard_spots_across_subleagues,
)
from backend.sim.postseason_entries import _apply_final_seeding, _group_selected_by_subleague
from tests.test_create_league import _base_league_payload, client, reset_database


def test_split_wildcard_spots_r1_and_r2() -> None:
    assert split_wildcard_spots_across_subleagues(4, 2) == [2, 2]
    assert split_wildcard_spots_across_subleagues(4, 4) == [1, 1, 1, 1]
    try:
        split_wildcard_spots_across_subleagues(3, 2, require_even=True)
        raise AssertionError("expected ValueError for odd wildcards with require_even")
    except ValueError:
        pass
    assert split_wildcard_spots_across_subleagues(3, 2, require_even=False) == [2, 1]


def test_league_playoff_uses_subleague_pods() -> None:
    assert league_playoff_uses_subleague_pods(2, 8) is True
    assert league_playoff_uses_subleague_pods(2, 4) is True
    assert league_playoff_uses_subleague_pods(4, 8) is True
    assert league_playoff_uses_subleague_pods(3, 8) is False
    assert league_playoff_uses_subleague_pods(2, 6) is False
    assert league_playoff_uses_subleague_pods(1, 4) is False


def test_entry_config_splits_wildcards_per_subleague() -> None:
    config = _division_winners_wildcards_entry_config(
        [
            {"name": "East", "subleague_name": "AL"},
            {"name": "West", "subleague_name": "AL"},
            {"name": "East", "subleague_name": "NL"},
            {"name": "West", "subleague_name": "NL"},
        ],
        wildcard_spots=4,
        subleague_names=["AL", "NL"],
    )
    wildcards = [rule for rule in config["rules"] if rule.get("selection") == "wildcard"]
    assert len(wildcards) == 2
    assert {rule["subleague_name"]: rule["spots"] for rule in wildcards} == {"AL": 2, "NL": 2}
    assert all(rule["scope"] == "subleague" for rule in wildcards)
    assert config["seeding"].get("group_by_subleague") is True


def test_entry_config_three_subleagues_even_wildcards_no_pods() -> None:
    config = _division_winners_wildcards_entry_config(
        [
            {"name": "A", "subleague_name": "One"},
            {"name": "B", "subleague_name": "Two"},
            {"name": "C", "subleague_name": "Three"},
        ],
        wildcard_spots=3,
        subleague_names=["One", "Two", "Three"],
    )
    wildcards = [rule for rule in config["rules"] if rule.get("selection") == "wildcard"]
    assert {rule["subleague_name"]: rule["spots"] for rule in wildcards} == {
        "One": 1,
        "Two": 1,
        "Three": 1,
    }
    # 3+3=6 is not a power-of-two field — group_by_subleague only when pods apply.
    assert config["seeding"].get("group_by_subleague") is not True


def test_group_selected_by_subleague_keeps_contiguous_blocks() -> None:
    class _Team:
        def __init__(self, team_id: int, subleague_id: int, wins: int, name: str) -> None:
            self.id = team_id
            self.subleague_id = subleague_id
            self.wins = wins
            self.losses = 0
            self.name = name
            self.nick_name = name

    teams = [
        _Team(1, 10, 90, "A1"),
        _Team(2, 20, 95, "B1"),
        _Team(3, 10, 80, "A2"),
        _Team(4, 20, 85, "B2"),
    ]
    ordered = _group_selected_by_subleague(
        teams,
        division_winner_ids={1, 2},
        wildcards_seeded_last=True,
    )
    assert [team.subleague_id for team in ordered] == [10, 10, 20, 20]
    assert [team.id for team in ordered] == [1, 3, 2, 4]

    seeded = _apply_final_seeding(
        teams,
        division_winner_ids={1, 2},
        all_teams=teams,
        seeding={"group_by_subleague": True, "wildcards_seeded_last": True},
    )
    assert [team.id for team in seeded] == [1, 3, 2, 4]


def test_create_league_two_subleagues_emits_pods_and_per_sub_wildcards() -> None:
    reset_database()
    payload = _base_league_payload(
        subleagues=[
            {
                "name": "AL",
                "divisions": [{"name": "East"}, {"name": "West"}],
            },
            {
                "name": "NL",
                "divisions": [{"name": "East"}, {"name": "West"}],
            },
        ],
        teams=[
            {
                "name": "Boston",
                "nick_name": "Sox",
                "abbreviation": "BOS",
                "country": "USA",
                "subleague": "AL",
                "division": "East",
            },
            {
                "name": "New York",
                "nick_name": "Yanks",
                "abbreviation": "NYY",
                "country": "USA",
                "subleague": "AL",
                "division": "East",
            },
            {
                "name": "Seattle",
                "nick_name": "Mariners",
                "abbreviation": "SEA",
                "country": "USA",
                "subleague": "AL",
                "division": "West",
            },
            {
                "name": "Houston",
                "nick_name": "Astros",
                "abbreviation": "HOU",
                "country": "USA",
                "subleague": "AL",
                "division": "West",
            },
            {
                "name": "Atlanta",
                "nick_name": "Braves",
                "abbreviation": "ATL",
                "country": "USA",
                "subleague": "NL",
                "division": "East",
            },
            {
                "name": "Philly",
                "nick_name": "Phils",
                "abbreviation": "PHI",
                "country": "USA",
                "subleague": "NL",
                "division": "East",
            },
            {
                "name": "LA",
                "nick_name": "Dodgers",
                "abbreviation": "LAD",
                "country": "USA",
                "subleague": "NL",
                "division": "West",
            },
            {
                "name": "SD",
                "nick_name": "Padres",
                "abbreviation": "SDP",
                "country": "USA",
                "subleague": "NL",
                "division": "West",
            },
        ],
        playoff={
            "enabled": True,
            "mode": "division_winners_wildcards",
            "wildcard_spots": 4,
            "series_length": 7,
        },
    )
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
        rules = tournament.entry_config.get("rules") or []
        wildcards = [rule for rule in rules if rule.get("selection") == "wildcard"]
        assert len(wildcards) == 2
        assert all(rule.get("scope") == "subleague" for rule in wildcards)
        assert all(rule.get("scope_id") is not None for rule in wildcards)
        assert {rule["spots"] for rule in wildcards} == {2}
        assert (tournament.entry_config.get("seeding") or {}).get("group_by_subleague") is True

        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number.asc())
            ).all()
        )
        assert len(stages) == 2
        pod = stages[0].config or {}
        assert pod.get("independent_bracket_count") == 2
        assert pod.get("teams_per_bracket") == 4
        assert pod.get("opening_seed_allocation") == "contiguous"
        assert pod.get("encourage_divisional_matchups") is True
        assert stages[1].name == "Final 2"
        assert (stages[1].config or {}).get("team_count") == 2
    finally:
        db.close()


def test_build_configs_three_subleagues_mixed_bracket() -> None:
    reset_database()
    db = SessionLocal()
    try:
        # Minimal league via API so structure exists, then rebuild playoff configs.
        payload = _base_league_payload(
            subleagues=[
                {"name": "One", "divisions": [{"name": "A"}]},
                {"name": "Two", "divisions": [{"name": "B"}]},
                {"name": "Three", "divisions": [{"name": "C"}]},
            ],
            teams=[
                {
                    "name": f"Club {index}",
                    "nick_name": f"N{index}",
                    "abbreviation": f"C{index}",
                    "country": "USA",
                    "subleague": sub,
                    "division": div,
                }
                for index, (sub, div) in enumerate(
                    [("One", "A"), ("Two", "B"), ("Three", "C")],
                    start=1,
                )
            ],
            playoff={
                "enabled": True,
                "mode": "division_winners_wildcards",
                "wildcard_spots": 5,
                "series_length": 5,
                "avoid_divisional_matchups": True,
            },
        )
        # 3 winners + 5 wildcards = 8 field; mixed bracket (no pods).
        response = client.post("/api/leagues", json=payload)
        assert response.status_code == 200, response.text
        league = db.get(League, response.json()["id"])
        assert league is not None
        entry, stages, _series = _build_league_playoff_configs(
            db,
            league,
            {
                "enabled": True,
                "mode": "division_winners_wildcards",
                "wildcard_spots": 5,
                "series_length": 5,
                "avoid_divisional_matchups": True,
            },
            ["A", "B", "C"],
        )
        wildcards = [rule for rule in entry["rules"] if rule.get("selection") == "wildcard"]
        assert len(wildcards) == 3
        assert sum(int(rule["spots"]) for rule in wildcards) == 5
        assert len(stages) == 1
        assert stages[0]["config"].get("independent_bracket_count") in (None, 0, 1)
        assert stages[0]["config"].get("avoid_divisional_matchups") is True
    finally:
        db.close()
