"""SIM-531: league/subleague top_n standings markers cover the full Top N field."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

pytestmark = pytest.mark.serial

from backend.database import SessionLocal
from backend.main import app
from backend.models import League, Team, TeamSeasonHistory, Tournament
from backend.seed import seed_database
from backend.standings_advancement import _marker_for_rule, compute_advancement_markers
from backend.standings_zones import resolve_spot_marker


def test_marker_for_rule_league_top_n_marks_ranks_2_through_n() -> None:
    """Unit: league top_n keeps z on #1 and primary markers on ranks 2…spots."""
    assert _marker_for_rule(scope="league", selection="top_n", rank=1, spots=4) == "z"
    assert _marker_for_rule(scope="league", selection="top_n", rank=2, spots=4) == "v"
    assert _marker_for_rule(scope="league", selection="top_n", rank=3, spots=4) == "v"
    assert _marker_for_rule(scope="league", selection="top_n", rank=4, spots=4) == "v"
    assert _marker_for_rule(scope="league", selection="top_n", rank=5, spots=4) is None

    assert _marker_for_rule(scope="subleague", selection="top_n", rank=1, spots=3) == "y"
    assert _marker_for_rule(scope="subleague", selection="top_n", rank=2, spots=3) == "v"
    assert _marker_for_rule(scope="subleague", selection="top_n", rank=3, spots=3) == "v"

    # Division + wildcard formats unchanged.
    assert _marker_for_rule(scope="division", selection="top_n", rank=1, spots=2) == "x"
    assert _marker_for_rule(scope="division", selection="top_n", rank=2, spots=2) == "v"
    assert _marker_for_rule(scope="division", selection="wildcard", rank=1, spots=2) == "wc"


def test_league_top_n_spots_4_markers_and_spot_marker_x() -> None:
    """League top_n spots=4: ranks 1–4 get advancement markers resolving to X."""
    from backend.seed_data import single_division_entry_config

    seed_database()
    db = SessionLocal()
    try:
        # Use ESL (always seeded) and force league-scope top_n playoffs (SIM-531).
        league = db.scalar(select(League).where(League.abbreviation == "ESL"))
        assert league is not None

        tournament = db.scalar(
            select(Tournament).where(
                Tournament.league_id == league.id,
                Tournament.type.in_(("postseason_i", "postseason")),
                Tournament.season == 2000,
            )
        )
        assert tournament is not None
        tournament.entry_config = single_division_entry_config(spots=4)

        teams = list(db.scalars(select(Team).where(Team.league_id == league.id)).all())
        assert len(teams) >= 5

        # Distinct W-L so league order is deterministic for top 4 + a non-invitee.
        for index, team in enumerate(sorted(teams, key=lambda t: t.id)):
            team.wins = 100 - index
            team.losses = index
            db.add(
                TeamSeasonHistory(
                    team_id=team.id,
                    season=2000,
                    league_id=league.id,
                    division_id=team.division_id,
                    wins=team.wins,
                    losses=team.losses,
                )
            )
        db.commit()

        ranked = sorted(teams, key=lambda t: (-t.wins, t.losses, t.name, t.nick_name))
        top4 = ranked[:4]
        fifth = ranked[4]

        markers = compute_advancement_markers(db, league, teams, 2000)
        assert markers[top4[0].id] == ["z"]
        for team in top4[1:]:
            assert markers[team.id] == ["v"]
        assert fifth.id not in markers

        for team in top4:
            assert resolve_spot_marker(markers[team.id]) == "X"

        league_id = league.id
        top4_ids = [team.id for team in top4]
        fifth_id = fifth.id
    finally:
        db.close()

    client = TestClient(app)
    standings = client.get(f"/api/leagues/{league_id}/standings")
    assert standings.status_code == 200
    by_id = {row["id"]: row for row in standings.json()}

    assert by_id[top4_ids[0]]["advancement_markers"] == ["z"]
    assert by_id[top4_ids[0]]["spot_marker"] == "X"
    for team_id in top4_ids[1:]:
        assert by_id[team_id]["advancement_markers"] == ["v"]
        assert by_id[team_id]["spot_marker"] == "X"
    assert by_id[fifth_id].get("spot_marker") in (None, "")
