"""FILE GUIDE
This file checks how teams qualify for the World Baseball Classic. It covers
defending champions, regional cup berths, runner-up fallbacks when a winner
already qualified, and automatic assignment when source tournaments finish.
"""

from __future__ import annotations

import random
from datetime import date

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Game, Nation, QualifierSpot, Team, Tournament, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import reset_database
from backend.sim.national_entries import get_or_create_national_team
from backend.sim.tournament_engine import (
    _resolve_defending_champion_spot,
    _resolve_single_qualifier_spot,
    _tournament_runner_up_team,
    resolve_qualifier_spots,
)


# ---------------------------------------------------------------------------
# Helpers — fabricate national tournament results
# ---------------------------------------------------------------------------

def _national_team(db, country: str) -> Team:
    nation = db.scalar(select(Nation).where(Nation.name == country))
    assert nation is not None, f"Nation not found: {country}"
    return get_or_create_national_team(db, nation)


def _add_tournament_result(
    db,
    tournament: Tournament,
    *,
    champion_country: str,
    runner_up_country: str,
) -> tuple[Team, Team]:
    champion = _national_team(db, champion_country)
    runner_up = _national_team(db, runner_up_country)
    stage = db.scalar(
        select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)
    )
    assert stage is not None

    for seed, team in enumerate((champion, runner_up), start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                group_id=None,
                team_id=team.id,
                seed=seed,
                status="champion" if team.id == champion.id else "eliminated",
            )
        )

    game = Game(
        league_id=None,
        tournament_id=tournament.id,
        home_team_id=champion.id,
        away_team_id=runner_up.id,
        date=date(tournament.season, 6, 1),
        season=tournament.season,
        home_score=5,
        away_score=2,
        status="final",
        game_type="tournament",
    )
    db.add(game)
    db.flush()
    db.add(
        TournamentGame(
            stage_id=stage.id,
            group_id=None,
            bracket_slot="F1",
            game_id=game.id,
            series_game_number=7,
            round_number=3,
            home_team_id=champion.id,
            away_team_id=runner_up.id,
        )
    )
    tournament.status = "complete"
    db.commit()
    return champion, runner_up


def _create_national_tournament(db, *, name: str, season: int) -> Tournament:
    return create_tournament_from_payload(
        db,
        {
            "name": name,
            "type": "international",
            "team_source": "national",
            "season": season,
            "phase": "intl_phase_ii",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Final",
                    "format": "single_elim",
                    "config": {"team_count": 2, "seeded": True, "default_games": 7},
                    "groups": [],
                }
            ],
        },
    )


# ---------------------------------------------------------------------------
# Runner-up and defending champion resolution
# ---------------------------------------------------------------------------

def test_tournament_runner_up_from_final_game() -> None:
    """The runner-up of a completed tournament should be read from the final game result."""
    reset_database()
    db = SessionLocal()
    try:
        tournament = _create_national_tournament(db, name="Americas Regional Cup", season=2000)
        db.commit()
        champion, runner_up = _add_tournament_result(
            db, tournament, champion_country="USA", runner_up_country="Canada"
        )
        resolved = _tournament_runner_up_team(db, tournament.id)
        # Plain: verify expected outcome
        assert resolved is not None
        assert resolved.id == runner_up.id
        assert resolved.id != champion.id
    finally:
        db.close()


def test_defending_champion_uses_prior_wbc_winner() -> None:
    """WBC defending champion spot should go to the previous WBC winner when one exists."""
    reset_database()
    db = SessionLocal()
    try:
        prior_wbc = _create_national_tournament(db, name="World Baseball Classic", season=1999)
        current_wbc = _create_national_tournament(db, name="World Baseball Classic", season=2000)
        db.commit()

        defending, _ = _add_tournament_result(
            db, prior_wbc, champion_country="Japan", runner_up_country="South Korea"
        )

        spot = QualifierSpot(
            target_season=2000,
            target_tournament_id=current_wbc.id,
            source_tournament_id=prior_wbc.id,
            qualifier_type="defending_champion",
            spots=1,
            status="pending",
        )
        db.add(spot)
        db.commit()

        resolved = _resolve_defending_champion_spot(db, spot)
        # Plain: verify expected outcome
        assert resolved is not None
        assert resolved.id == defending.id
    finally:
        db.close()


def test_defending_champion_falls_back_to_world_cup_runner_up_on_first_wbc() -> None:
    """On the first WBC with no prior winner, defending champion falls back to World Cup runner-up."""
    reset_database()
    db = SessionLocal()
    try:
        world_cup = _create_national_tournament(db, name="World National Cup", season=2000)
        current_wbc = _create_national_tournament(db, name="World Baseball Classic", season=2000)
        db.commit()

        _, runner_up = _add_tournament_result(
            db, world_cup, champion_country="USA", runner_up_country="Dominican Republic"
        )

        spot = QualifierSpot(
            target_season=2000,
            target_tournament_id=current_wbc.id,
            source_tournament_id=world_cup.id,
            qualifier_type="defending_champion",
            spots=1,
            status="pending",
        )
        db.add(spot)
        db.commit()

        resolved = _resolve_defending_champion_spot(db, spot)
        # Plain: verify expected outcome
        assert resolved is not None
        assert resolved.id == runner_up.id
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Regional berths and duplicate qualifiers
# ---------------------------------------------------------------------------

def test_regional_cup_berth_passes_to_runner_up_when_winner_already_qualified_via_world_cup() -> None:
    """If a regional winner already qualified via World Cup, the regional berth goes to the runner-up."""
    reset_database()
    db = SessionLocal()
    try:
        world_cup = _create_national_tournament(db, name="World National Cup", season=2000)
        regional_cup = _create_national_tournament(db, name="Americas Regional Cup", season=2000)
        wbc = _create_national_tournament(db, name="World Baseball Classic", season=2000)
        db.commit()

        world_cup_winner, _ = _add_tournament_result(
            db, world_cup, champion_country="USA", runner_up_country="Canada"
        )
        regional_winner, regional_runner_up = _add_tournament_result(
            db, regional_cup, champion_country="USA", runner_up_country="Mexico"
        )
        # Plain: verify expected outcome
        assert world_cup_winner.id == regional_winner.id

        spots = [
            QualifierSpot(
                target_season=2000,
                target_tournament_id=wbc.id,
                source_tournament_id=world_cup.id,
                qualifier_type="tournament_winner",
                spots=1,
                status="pending",
            ),
            QualifierSpot(
                target_season=2000,
                target_tournament_id=wbc.id,
                source_tournament_id=regional_cup.id,
                qualifier_type="tournament_winner",
                spots=1,
                status="pending",
            ),
        ]
        db.add_all(spots)
        db.commit()

        qualified = resolve_qualifier_spots(db, spots)
        db.commit()

        assert len(qualified) == 2
        assert qualified[0].id == world_cup_winner.id
        assert qualified[1].id == regional_runner_up.id
        assert spots[1].status == "confirmed"
        assert spots[0].assigned_team_id == world_cup_winner.id
        assert spots[1].assigned_team_id == regional_runner_up.id
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Qualifier sync and API payloads
# ---------------------------------------------------------------------------

def test_sync_qualifier_spots_assigns_tournament_winner_on_source_complete() -> None:
    """When a source tournament finishes, its winner should be assigned to the linked qualifier spot."""
    from backend.serializers import qualifier_spot_payload
    from backend.sim.tournament_engine import sync_qualifier_spots_for_source_tournament

    reset_database()
    db = SessionLocal()
    try:
        world_cup = _create_national_tournament(db, name="World Cup", season=2000)
        wbc = _create_national_tournament(db, name="World Baseball Classic", season=2000)
        db.commit()

        champion, _ = _add_tournament_result(
            db, world_cup, champion_country="Japan", runner_up_country="USA"
        )

        spot = QualifierSpot(
            target_season=2000,
            target_tournament_id=wbc.id,
            source_tournament_id=world_cup.id,
            qualifier_type="tournament_winner",
            spots=1,
            status="pending",
        )
        db.add(spot)
        db.commit()

        assert sync_qualifier_spots_for_source_tournament(db, world_cup.id)
        db.commit()
        db.refresh(spot)

        assert spot.assigned_team_id == champion.id
        assert spot.status == "confirmed"

        payload = qualifier_spot_payload(db, spot)
        # Plain: verify expected outcome
        assert payload["assigned_team"]["id"] == champion.id
        assert payload["auto_assigned"] is False
    finally:
        db.close()


def test_qualifier_payload_shows_auto_resolved_team_before_persisted_assignment() -> None:
    """API payload may show the likely qualifier before the database assignment is saved."""
    from backend.serializers import qualifier_spot_payload

    reset_database()
    db = SessionLocal()
    try:
        world_cup = _create_national_tournament(db, name="World Cup", season=2000)
        wbc = _create_national_tournament(db, name="World Baseball Classic", season=2000)
        db.commit()

        champion, _ = _add_tournament_result(
            db, world_cup, champion_country="Cuba", runner_up_country="Puerto Rico"
        )

        spot = QualifierSpot(
            target_season=2000,
            target_tournament_id=wbc.id,
            source_tournament_id=world_cup.id,
            qualifier_type="tournament_winner",
            spots=1,
            status="pending",
        )
        db.add(spot)
        db.commit()

        payload = qualifier_spot_payload(db, spot)
        # Plain: verify expected outcome
        assert payload["assigned_team"]["id"] == champion.id
        assert payload["auto_assigned"] is True
        assert spot.assigned_team_id is None
    finally:
        db.close()


def test_world_cup_provides_single_wbc_winner_spot() -> None:
    """World Cup should supply exactly one WBC berth for its tournament winner."""
    reset_database()
    db = SessionLocal()
    try:
        world_cup = _create_national_tournament(db, name="World National Cup", season=2000)
        wbc = _create_national_tournament(db, name="World Baseball Classic", season=2000)
        db.commit()

        champion, _ = _add_tournament_result(
            db, world_cup, champion_country="Cuba", runner_up_country="Puerto Rico"
        )

        spot = QualifierSpot(
            target_season=2000,
            target_tournament_id=wbc.id,
            source_tournament_id=world_cup.id,
            qualifier_type="tournament_winner",
            spots=1,
            status="pending",
        )
        db.add(spot)
        db.commit()

        resolved = _resolve_single_qualifier_spot(db, spot, rng=random.Random(1))
        # Plain: verify expected outcome
        assert resolved is not None
        assert resolved.id == champion.id
        assert spot.spots == 1
    finally:
        db.close()
