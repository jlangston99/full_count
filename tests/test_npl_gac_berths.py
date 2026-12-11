"""SIM-153: NPL GAC berths — playoff champion + a different table club."""

from __future__ import annotations

import random

from sqlalchemy import select

from backend.creation import create_league_from_payload, create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import QualifierSpot, Team, TeamSeasonHistory, Tournament, TournamentEntry
from backend.seed import seed_database
from backend.seed_data import single_division_entry_config
from backend.sim.tournament_engine import (
    _compute_qualifier_spot_team,
    repair_league_at_large_qualifier_spots,
)
from backend.tournament_recurrence import build_clone_payload


def _four_team_league(db, *, season: int = 2200):
    league = create_league_from_payload(
        db,
        {
            "name": "Nepal Premier League Test",
            "abbreviation": "NPLT",
            "region": "Eastern Asia",
            "type": "Club",
            "level": "1",
            "schedule": {"config_type": "total_games", "total_games": 100},
            "subleagues": [{"name": "Main", "divisions": [{"name": "Main"}]}],
            "teams": [
                {"name": "Kathmandu", "nick_name": "Yeti", "abbreviation": "KTM", "country": "Nepal", "city": "Kathmandu"},
                {"name": "Annapurna", "nick_name": "Peaks", "abbreviation": "ANN", "country": "Nepal", "city": "Pokhara"},
                {"name": "Biratnagar", "nick_name": "Kings", "abbreviation": "BIR", "country": "Nepal", "city": "Biratnagar"},
                {"name": "Alofi", "nick_name": "Divers", "abbreviation": "ALO", "country": "Nepal", "city": "Lalitpur"},
            ],
        },
    )
    teams = list(db.scalars(select(Team).where(Team.league_id == league.id).order_by(Team.id.asc())).all())
    records = [(58, 42), (52, 48), (48, 52), (42, 58)]
    for team, (wins, losses) in zip(teams, records, strict=True):
        team.wins, team.losses = wins, losses
        db.add(
            TeamSeasonHistory(
                team_id=team.id,
                season=season,
                league_id=league.id,
                division_id=team.division_id,
                wins=wins,
                losses=losses,
                final_standing=records.index((wins, losses)) + 1,
                movement="stayed",
            )
        )
    db.flush()
    return league, teams


def _playoff_and_gac(db, league, teams, *, season: int):
    gac = create_tournament_from_payload(
        db,
        {
            "name": "Global Assembly of Champions",
            "abbreviation": "GAC",
            "type": "gac",
            "phase": "postseason_ii",
            "season": season,
            "team_source": "club",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Final Bracket",
                    "format": "single_elim",
                    "config": {"team_count": 4, "seeded": True, "default_games": 7},
                }
            ],
        },
    )
    playoff = create_tournament_from_payload(
        db,
        {
            "name": "NPL Playoffs",
            "abbreviation": "NPLP",
            "type": "postseason_i",
            "phase": "postseason_i",
            "season": season,
            "league_id": league.id,
            "team_source": "club",
            "is_recurring": True,
            "recurrence_years": 1,
            "entry_config": single_division_entry_config(spots=2),
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Playoffs",
                    "format": "single_elim",
                    "config": {"team_count": 2, "seeded": True, "default_games": 7},
                }
            ],
            "qualifier_spots": [
                {
                    "qualifier_type": "tournament_winner",
                    "spots": 1,
                    "target_season": season,
                    "target_series_key": "abbr:gac",
                },
                {
                    "qualifier_type": "league_at_large",
                    "spots": 1,
                    "target_season": season,
                    "target_series_key": "abbr:gac",
                },
            ],
        },
    )
    stage = playoff.stages[0]
    for index, team in enumerate(teams):
        db.add(
            TournamentEntry(
                tournament_id=playoff.id,
                stage_id=stage.id,
                group_id=None,
                team_id=team.id,
                seed=index + 1,
                status="champion" if index == 0 else "eliminated",
            )
        )
    playoff.status = "complete"
    db.flush()
    return gac, playoff


def test_recurrence_clone_preserves_source_league_id() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2201
        league, teams = _four_team_league(db, season=season)
        _gac, playoff = _playoff_and_gac(db, league, teams, season=season)
        parent_spots = list(
            db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == playoff.id)).all()
        )
        at_large = next(spot for spot in parent_spots if spot.qualifier_type == "league_at_large")
        at_large.source_league_id = None
        db.flush()

        payload = build_clone_payload(db, playoff, season=season + 1)
        cloned = payload["qualifier_spots"]
        assert cloned
        assert all(row.get("source_league_id") == league.id for row in cloned)

        clone = create_tournament_from_payload(db, payload)
        db.flush()
        clone_spots = list(
            db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == clone.id)).all()
        )
        assert clone_spots
        assert all(spot.source_league_id == league.id for spot in clone_spots)
        assert any(spot.qualifier_type == "league_at_large" for spot in clone_spots)
    finally:
        db.close()


def test_playoff_champ_same_as_table_champ_yields_two_distinct_gac_teams() -> None:
    seed_database()
    db = SessionLocal()
    try:
        season = 2202
        league, teams = _four_team_league(db, season=season)
        table_champ, table_runner_up = teams[0], teams[1]
        gac, playoff = _playoff_and_gac(db, league, teams, season=season)

        winner_spot = db.scalar(
            select(QualifierSpot).where(
                QualifierSpot.source_tournament_id == playoff.id,
                QualifierSpot.qualifier_type == "tournament_winner",
            )
        )
        at_large_spot = db.scalar(
            select(QualifierSpot).where(
                QualifierSpot.source_tournament_id == playoff.id,
                QualifierSpot.qualifier_type == "league_at_large",
            )
        )
        assert winner_spot is not None and at_large_spot is not None
        at_large_spot.source_league_id = None
        db.flush()

        winner = _compute_qualifier_spot_team(db, winner_spot, rng=random.Random(0))
        at_large = _compute_qualifier_spot_team(db, at_large_spot, rng=random.Random(1))
        assert winner is not None and at_large is not None
        assert winner.id == table_champ.id
        assert at_large.id == table_runner_up.id
        assert winner.id != at_large.id

        assert repair_league_at_large_qualifier_spots(db) is True
        db.refresh(at_large_spot)
        assert at_large_spot.source_league_id == league.id
        assert at_large_spot.assigned_team_id == table_runner_up.id

        gac_ids = {winner.id, at_large_spot.assigned_team_id}
        assert gac_ids == {table_champ.id, table_runner_up.id}
        assert gac.id is not None
    finally:
        db.close()
