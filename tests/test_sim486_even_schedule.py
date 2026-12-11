"""SIM-486: a finished 100-game season must not strand clubs with unequal GP."""

from __future__ import annotations

import random
from datetime import date

from sqlalchemy import func, select

from backend.database import SessionLocal
from backend.models import Game, League, Team, Tournament
from backend.sim.schedule import (
    _cap_pairings_at_total,
    _class_pairings_for_counts,
    _pairings_per_team,
    _total_game_pairings,
    generate_league_schedule,
)
from backend.standings_advancement import compute_advancement_markers
from backend.standings_zones import resolve_spot_marker
from tests.test_create_league import _base_league_payload, client, reset_database


CLUBS = [
    ("Chicago", "CHI", "North"),
    ("Philadelphia", "PHI", "North"),
    ("San Francisco", "SFS", "South"),
    ("Atlanta", "ATL", "South"),
    ("Miami", "MIA", "West"),
    ("Boston", "BOS", "West"),
    ("Seattle", "SEA", "North"),
    ("Washington", "WSH", "North"),
    ("New York", "NYL", "South"),
    ("Phoenix", "PHX", "South"),
    ("Los Angeles", "LAA", "West"),
    ("Hartford", "HCS", "West"),
]


def _create_100_game_league() -> int:
    payload = _base_league_payload(
        schedule={"config_type": "total_games", "total_games": 100},
        subleagues=[
            {
                "name": "Main",
                "divisions": [{"name": "North"}, {"name": "South"}, {"name": "West"}],
            }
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
            for name, abbreviation, division in CLUBS
        ],
        playoff={
            "enabled": True,
            "mode": "division_winners_wildcards",
            "wildcard_spots": 1,
        },
    )
    response = client.post("/api/leagues", json=payload)
    assert response.status_code == 200, response.text
    return int(response.json()["id"])


def test_completed_100_game_3x4_schedule_gives_every_club_100_games() -> None:
    reset_database()
    league_id = _create_100_game_league()
    with SessionLocal() as db:
        games = generate_league_schedule(
            db,
            league_id,
            2000,
            date(2000, 4, 1),
            rng=random.Random(486),
        )
        db.commit()
        assert len(games) == 600

        rows = db.execute(
            select(Game.home_team_id, Game.away_team_id).where(
                Game.league_id == league_id,
                Game.season == 2000,
                Game.game_type == "regular",
            )
        ).all()
        counts: dict[int, int] = {}
        for home_id, away_id in rows:
            counts[home_id] = counts.get(home_id, 0) + 1
            counts[away_id] = counts.get(away_id, 0) + 1

        teams = list(db.scalars(select(Team).where(Team.league_id == league_id)).all())
        assert len(teams) == 12
        assert counts == {team.id: 100 for team in teams}
        assert db.scalar(
            select(func.count()).select_from(Game).where(
                Game.league_id == league_id,
                Game.season == 2000,
                Game.game_type == "regular",
            )
        ) == 600


def test_total_game_pairings_are_even_for_many_seeds() -> None:
    teams = [
        type("Club", (), {"id": index, "division_id": (index - 1) // 4 + 1, "subleague_id": 1})
        for index in range(1, 13)
    ]
    team_ids = [team.id for team in teams]
    for seed in range(50):
        pairings = _total_game_pairings(teams, 100, random.Random(seed))
        assert _pairings_per_team(pairings, team_ids) == {team_id: 100 for team_id in team_ids}


def test_opponent_class_cap_preserves_equal_slate_instead_of_greedy_shortfall() -> None:
    teams = [
        type("Club", (), {"id": index, "division_id": (index - 1) // 4 + 1, "subleague_id": 1})
        for index in range(1, 13)
    ]
    team_ids = [team.id for team in teams]
    authored = _class_pairings_for_counts(teams, 15, 8, 0)  # 93 per club before cap.
    for seed in range(10):
        warnings: list[str] = []
        pairings = _cap_pairings_at_total(
            authored,
            teams,
            93,
            random.Random(seed),
            warning_sink=warnings,
        )
        assert _pairings_per_team(pairings, team_ids) == {team_id: 93 for team_id in team_ids}

    # A mix that cannot hit the cap evenly must stay equal and emit a visible
    # warning rather than reproducing the old 87/92/97/99-game failure.
    warnings = []
    pairings = _cap_pairings_at_total(
        authored,
        teams,
        100,
        random.Random(486),
        warning_sink=warnings,
    )
    counts = _pairings_per_team(pairings, team_ids)
    assert set(counts.values()) == {100}
    assert not warnings

    # A lower authored ceiling remains a visible documented exception rather
    # than being filled by random games from other classes.
    warnings = []
    pairings = _cap_pairings_at_total(
        _class_pairings_for_counts(teams, 12, 6, 0),
        teams,
        100,
        random.Random(486),
        warning_sink=warnings,
    )
    counts = _pairings_per_team(pairings, team_ids)
    assert set(counts.values()) == {84}
    assert warnings


def test_phi_gets_wildcard_over_atl_on_equal_100_game_records() -> None:
    reset_database()
    league_id = _create_100_game_league()
    with SessionLocal() as db:
        teams = list(db.scalars(select(Team).where(Team.league_id == league_id)).all())
        by_abbr = {team.abbreviation: team for team in teams}

        # Every club finished 100 games. PHI's 59-28 pace becomes 68-32; ATL
        # is 61-39, so PHI is ahead on both wins and win percentage.
        for team in teams:
            team.wins, team.losses = 50, 50
        for abbr, (wins, losses) in {
            "CHI": (70, 30),
            "SFS": (64, 36),
            "MIA": (62, 38),
            "PHI": (68, 32),
            "ATL": (61, 39),
            "BOS": (60, 40),
            "SEA": (58, 42),
            "WSH": (57, 43),
            "NYL": (56, 44),
            "PHX": (55, 45),
            "LAA": (54, 46),
            "HCS": (53, 47),
        }.items():
            by_abbr[abbr].wins, by_abbr[abbr].losses = wins, losses
        db.flush()

        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league_id,
                Tournament.type == "postseason_i",
            )
        )
        assert tournament is not None
        assert tournament.entry_config is not None

        markers = compute_advancement_markers(db, db.get(League, league_id), teams, 2000)
        assert markers[by_abbr["CHI"].id] == ["x"]
        assert markers[by_abbr["SFS"].id] == ["x"]
        assert markers[by_abbr["MIA"].id] == ["x"]
        assert markers[by_abbr["PHI"].id] == ["wc"]
        assert by_abbr["ATL"].id not in markers
        assert resolve_spot_marker(markers[by_abbr["PHI"].id]) == "WC"
        assert resolve_spot_marker(markers.get(by_abbr["ATL"].id)) is None


def test_odd_club_count_rounds_odd_target_down_with_warning() -> None:
    teams = [
        type("Club", (), {"id": index, "division_id": 1, "subleague_id": 1})
        for index in range(1, 6)
    ]
    team_ids = [team.id for team in teams]
    warnings: list[str] = []
    pairings = _total_game_pairings(
        teams,
        101,
        random.Random(486),
        warning_sink=warnings,
    )
    assert _pairings_per_team(pairings, team_ids) == {team_id: 100 for team_id in team_ids}
    assert warnings and "impossible" in warnings[0]
