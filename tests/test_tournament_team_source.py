"""FILE GUIDE
This file checks which kind of teams a tournament uses (national countries
vs pro clubs). International events force national teams, league cups force
clubs, and assembly helpers should create the right entries for each type.
"""

from __future__ import annotations

from sqlalchemy import select

from tests.helpers import remove_orphan_national_teams

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import (
    League,
    Nation,
    Team,
    Tournament,
    TournamentEntry,
)
from backend.seed import CURRENT_SEASON, reset_database, seed_database
from backend.sim.national_entries import assemble_national_entries
from backend.sim.tournament_entries import assemble_tournament_entries


# ---------------------------------------------------------------------------
# Team source normalization by tournament type
# ---------------------------------------------------------------------------

def test_international_tournament_normalizes_team_source_to_national() -> None:
    """International tournaments should always use national teams, even if club was requested."""
    seed_database()
    db = SessionLocal()
    try:
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Forced National",
                "type": "international",
                "team_source": "club",
                "season": 2097,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [1]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final",
                        "format": "single_elim",
                        "config": {"rounds": [{"round": 1, "games": 1}]},
                    }
                ],
            },
        )
        db.commit()
        # Plain: stored team_source should be corrected to national
        assert tournament.team_source == "national"
    finally:
        db.close()


def test_league_cup_tournament_normalizes_team_source_to_club() -> None:
    """League cup tournaments should always use club teams, even if national was requested."""
    seed_database()
    db = SessionLocal()
    try:
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Forced Club Cup",
                "type": "league_cup",
                "team_source": "national",
                "season": 2096,
                "phase": "preseason_phase_iii",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Groups",
                        "format": "pool_play",
                        "config": {"groups": [{"name": "Group A"}], "games_per_pair": 1},
                        "groups": [{"name": "Group A"}],
                    }
                ],
            },
        )
        db.commit()
        assert tournament.team_source == "club"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Stored configuration and entry assembly
# ---------------------------------------------------------------------------

def test_create_tournament_stores_team_source_and_entry_config() -> None:
    """Creating a tournament should persist team_source and the nation list in entry_config."""
    seed_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        assert len(nations) >= 2

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Test National Cup",
                "type": "international",
                "team_source": "national",
                "season": 2099,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [nations[0].id, nations[1].id]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final",
                        "format": "single_elim",
                        "config": {"rounds": [{"round": 1, "games": 1}]},
                    }
                ],
            },
        )
        db.commit()

        stored = db.get(Tournament, tournament.id)
        assert stored is not None
        assert stored.team_source == "national"
        assert stored.entry_config["nation_ids"] == [nations[0].id, nations[1].id]
    finally:
        db.close()


def test_assemble_national_entries_creates_teams_and_entries() -> None:
    """Assembling national entries should create teams, entries, and mark the tournament in progress."""
    reset_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "National Assembly Test",
                "type": "international",
                "team_source": "national",
                "season": 2098,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [nations[0].id, nations[1].id]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Pool",
                        "format": "pool_play",
                        "config": {"groups": [{"name": "Pool A"}], "games_per_pair": 1},
                        "groups": [{"name": "Pool A"}],
                    }
                ],
            },
        )
        db.commit()

        assemble_national_entries(db, tournament)
        db.commit()
        db.refresh(tournament)

        entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)).all()
        )
        # Plain: two nations should produce two entries and an in-progress tournament
        assert len(entries) == 2
        assert all(entry.team_id for entry in entries)
        assert tournament.status == "in_progress"
    finally:
        db.close()

    remove_orphan_national_teams()


def test_assemble_club_entries_still_works_for_postseason() -> None:
    """League playoffs should still assemble club teams through the generic entry helper."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.postseason_seed import _create_playoff_tournament, _division_ids_for_league_id

        league = db.scalars(select(League).where(League.abbreviation == "PBL")).first()
        assert league is not None
        division_ids = _division_ids_for_league_id(db, league.id)
        assert division_ids is not None
        playoff = _create_playoff_tournament(db, league, division_ids, start_season=CURRENT_SEASON)
        db.commit()

        assert playoff.team_source == "club"

        assemble_tournament_entries(db, playoff)
        db.commit()

        entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == playoff.id)).all()
        )
        assert len(entries) >= 1
    finally:
        db.close()


def test_assemble_manual_club_entries_from_team_ids() -> None:
    """A league cup with explicit team IDs should enroll exactly those clubs."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(3)).all())
        assert len(teams) >= 2

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Manual Club Invitational",
                "type": "league_cup",
                "team_source": "club",
                "season": 2094,
                "phase": "preseason_phase_i",
                "entry_config": {"team_ids": [teams[0].id, teams[1].id]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Groups",
                        "format": "pool_play",
                        "config": {"groups": [{"name": "Group A"}], "games_per_pair": 1},
                        "groups": [{"name": "Group A"}],
                    }
                ],
            },
        )
        db.commit()

        assemble_tournament_entries(db, tournament)
        db.commit()

        entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)).all()
        )
        assert len(entries) == 2
        assert {entry.team_id for entry in entries} == {teams[0].id, teams[1].id}
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Seeded World Baseball Classic
# ---------------------------------------------------------------------------

def test_wbc_is_seeded_from_specs() -> None:
    """The database seed should include the World Baseball Classic with the right phase."""
    seed_database(force=True)
    db = SessionLocal()
    try:
        wbc = db.scalar(select(Tournament).where(Tournament.abbreviation == "WBC"))
        assert wbc is not None
        assert wbc.name == "World Baseball Classic"
        assert wbc.phase == "intl_phase_iii"
    finally:
        db.close()
