"""FILE GUIDE
This file checks nation strength ratings (Elo). Every nation should start at
the default rating, tournament wins should raise the winner and lower the
loser, and equal ratings should share standard competition ranks.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select

from backend.database import SessionLocal
from backend.models import Game, Nation, NationRating, SeasonCalendar, Team, Tournament
from backend.nation_ratings import (
    DEFAULT_ELO,
    _history_summary,
    all_nation_elo_histories,
    apply_tournament_game_result,
    nation_id_for_team,
    rating_lookup,
    rebuild_all_nation_ratings,
)
from backend.seed import seed_database
from backend.team_scope import is_national_team


# ---------------------------------------------------------------------------
# Initial Elo table
# ---------------------------------------------------------------------------

def test_rebuild_initializes_all_nations_at_default_elo() -> None:
    """Rebuilding ratings should give every nation the same starting Elo with zero games."""
    seed_database()
    db = SessionLocal()
    try:
        rebuild_all_nation_ratings(db)
        db.commit()

        nation_count = db.scalar(select(func.count()).select_from(Nation))
        ratings = db.scalars(select(NationRating)).all()
        assert nation_count is not None
        # Plain: one rating row per nation, all at default Elo, none played yet
        assert len(ratings) == nation_count
        assert all(row.rating == DEFAULT_ELO for row in ratings)
        assert all(row.games_played == 0 for row in ratings)
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Elo updates from tournament results
# ---------------------------------------------------------------------------

def test_tournament_game_updates_elo_for_national_teams() -> None:
    """A national-team tournament win should increase winner Elo and decrease loser Elo."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.postseason_seed import create_tournament_from_payload
        from backend.sim.tournament_entries import assemble_tournament_entries

        rebuild_all_nation_ratings(db)
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        assert len(nations) >= 2
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Elo Test Cup",
                "type": "international",
                "team_source": "national",
                "season": 2097,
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
        assemble_tournament_entries(db, tournament)
        home = db.scalar(select(Team).where(Team.country == nations[0].name, Team.league_id.is_(None)))
        away = db.scalar(select(Team).where(Team.country == nations[1].name, Team.league_id.is_(None)))
        assert home is not None and away is not None
        game = Game(
            league_id=None,
            tournament_id=tournament.id,
            home_team_id=home.id,
            away_team_id=away.id,
            date=date.today(),
            season=tournament.season,
            home_score=5,
            away_score=2,
            status="final",
            game_type="tournament",
        )
        db.add(game)
        db.flush()

        home_team = db.get(Team, game.home_team_id)
        away_team = db.get(Team, game.away_team_id)
        assert home_team is not None and away_team is not None
        assert is_national_team(home_team)
        assert is_national_team(away_team)

        home_nation_id = nation_id_for_team(db, home_team)
        away_nation_id = nation_id_for_team(db, away_team)
        assert home_nation_id is not None
        assert away_nation_id is not None

        home_before = db.get(NationRating, home_nation_id)
        away_before = db.get(NationRating, away_nation_id)
        assert home_before is not None and away_before is not None
        home_rating = home_before.rating
        away_rating = away_before.rating
        home_games = home_before.games_played
        away_games = away_before.games_played

        assert apply_tournament_game_result(db, game)
        db.flush()

        home_after = db.get(NationRating, home_nation_id)
        away_after = db.get(NationRating, away_nation_id)
        assert home_after is not None and away_after is not None
        # Plain: winner goes up, loser goes down, both gain a game played
        assert home_after.rating > home_rating
        assert away_after.rating < away_rating
        assert home_after.games_played == home_games + 1
        assert away_after.games_played == away_games + 1
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Ranked lookup
# ---------------------------------------------------------------------------

def test_rating_lookup_assigns_ranks() -> None:
    """Equal Elo ratings share the better competition rank, leaving the next gap."""
    seed_database()
    db = SessionLocal()
    try:
        rebuild_all_nation_ratings(db)
        rows = list(db.scalars(select(NationRating).order_by(NationRating.nation_id).limit(4)).all())
        assert len(rows) == 4
        rows[0].rating = 1700.0
        rows[1].rating = 1600.0
        rows[2].rating = 1600.0
        rows[3].rating = 1500.0
        db.flush()

        lookup = rating_lookup(db)
        assert [lookup[row.nation_id]["elo_rank"] for row in rows] == [1, 2, 2, 4]
    finally:
        db.close()


def test_rank_extremes_ignore_snapshots_through_initial_intl_phase_i() -> None:
    """Legacy phase series: best/worst rank begins after opening intl_phase_i."""
    summary = _history_summary(
        elo_points=[],
        rank_points=[
            {"season": 2198, "phase": "intl_phase_i", "phase_index": 1, "elo_rank": 1},
            {"season": 2198, "phase": "intl_phase_ii", "phase_index": 2, "elo_rank": 8},
            {"season": 2198, "phase": "intl_phase_iii", "phase_index": 3, "elo_rank": 3},
        ],
        current_lookup={1: {"elo_rating": 1500.0, "elo_rank": 3, "elo_games": 0}},
        nation_id=1,
    )

    assert summary["current_rank"] == 3
    assert summary["best_rank"] == 3
    assert summary["worst_rank"] == 8


def test_rank_extremes_count_all_yearly_offseason_points() -> None:
    """SIM-451 yearly offseason series: every season counts for best/worst."""
    summary = _history_summary(
        elo_points=[],
        rank_points=[
            {"season": 2000, "phase": "offseason", "phase_index": 1, "elo_rank": 12},
            {"season": 2001, "phase": "offseason", "phase_index": 2, "elo_rank": 4},
            {"season": 2002, "phase": "offseason", "phase_index": 3, "elo_rank": 7},
        ],
        current_lookup={1: {"elo_rating": 1500.0, "elo_rank": 7, "elo_games": 0}},
        nation_id=1,
    )

    assert summary["current_rank"] == 7
    assert summary["best_rank"] == 4
    assert summary["worst_rank"] == 12


def test_history_uses_team_game_numbers_and_yearly_offseason_ranks() -> None:
    """Elo counts each team's games; Global Rank uses yearly offseason summaries (SIM-451)."""
    from backend.models import NationSeasonSummary

    seed_database()
    db = SessionLocal()
    try:
        season = 2198
        phase = "intl_phase_i"
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(3)).all())
        assert len(nations) == 3
        teams = [
            Team(
                name=nation.name,
                nick_name="",
                abbreviation=nation.abbreviation,
                league_id=None,
                country=nation.name,
            )
            for nation in nations
        ]
        db.add_all(teams)
        db.flush()
        team_a, team_b, team_c = teams
        nation_ids = [nation.id for nation in nations]

        tournament = Tournament(
            name="History Axis Test Cup",
            abbreviation="HATC",
            type="international",
            team_source="national",
            season=season,
            phase=phase,
            status="in_progress",
            stage_count=1,
        )
        # Incomplete calendar on purpose — rank series must not depend on phases.
        calendar = SeasonCalendar(
            season=season,
            phase=phase,
            status="in_progress",
            start_day=1,
            end_day=3,
        )
        db.add_all([tournament, calendar])
        db.flush()
        db.add_all(
            [
                Game(
                    tournament_id=tournament.id,
                    home_team_id=team_a.id,
                    away_team_id=team_b.id,
                    date=date(season, 1, 1),
                    season=season,
                    home_score=3,
                    away_score=1,
                    status="final",
                    game_type="tournament",
                ),
                Game(
                    tournament_id=tournament.id,
                    home_team_id=team_c.id,
                    away_team_id=team_b.id,
                    date=date(season, 1, 2),
                    season=season,
                    home_score=2,
                    away_score=4,
                    status="final",
                    game_type="tournament",
                ),
                Game(
                    tournament_id=tournament.id,
                    home_team_id=team_a.id,
                    away_team_id=team_c.id,
                    date=date(season, 1, 3),
                    season=season,
                    home_score=5,
                    away_score=2,
                    status="final",
                    game_type="tournament",
                ),
            ]
        )
        # Archived year-end ranks without any completed calendar phase.
        for index, nation in enumerate(nations):
            db.add(
                NationSeasonSummary(
                    nation_id=nation.id,
                    season=season,
                    payload={
                        "kind": "nation_season",
                        "nation_id": nation.id,
                        "season": season,
                        "ratings": {"elo_rank": index + 1, "elo_rating": 1600 - index * 10},
                    },
                )
            )
        db.flush()

        histories = all_nation_elo_histories(db)
        for nation_id in nation_ids:
            points = histories[nation_id]["elo_points"]
            assert [point["team_game_number"] for point in points] == [1, 2]
            assert [point["game_number"] for point in points] == [1, 2]
            # No phase-based snapshots.
            assert not [
                point
                for point in histories[nation_id]["rank_points"]
                if point.get("phase") == phase
            ]
            yearly = [
                point
                for point in histories[nation_id]["rank_points"]
                if point.get("phase") == "offseason" and point.get("season") == season
            ]
            assert len(yearly) >= 1
            assert yearly[0]["elo_rank"] is not None
    finally:
        db.close()


def test_phase_start_lookup_ignores_current_phase_games() -> None:
    """Official phase-start ranks exclude games from the current calendar phase."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.nation_ratings import rating_lookup_at_phase_start
        from backend.postseason_seed import create_tournament_from_payload
        from backend.sim.tournament_entries import assemble_tournament_entries

        rebuild_all_nation_ratings(db)
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        assert len(nations) >= 2

        prior = create_tournament_from_payload(
            db,
            {
                "name": "Prior Phase Cup",
                "type": "international",
                "team_source": "national",
                "season": 2097,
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
        assemble_tournament_entries(db, prior)
        home = db.scalar(select(Team).where(Team.country == nations[0].name, Team.league_id.is_(None)))
        away = db.scalar(select(Team).where(Team.country == nations[1].name, Team.league_id.is_(None)))
        assert home is not None and away is not None
        prior_game = Game(
            tournament_id=prior.id,
            home_team_id=home.id,
            away_team_id=away.id,
            date=date(2097, 1, 1),
            season=2097,
            home_score=5,
            away_score=1,
            status="final",
            game_type="tournament",
        )
        db.add(prior_game)
        db.flush()
        assert apply_tournament_game_result(db, prior_game)

        current = create_tournament_from_payload(
            db,
            {
                "name": "Current Phase Cup",
                "type": "international",
                "team_source": "national",
                "season": 2097,
                "phase": "intl_phase_ii",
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
        assemble_tournament_entries(db, current)
        phase_start = rating_lookup_at_phase_start(db, 2097, "intl_phase_ii")
        start_home = phase_start[nations[0].id]["elo_rank"]
        start_away = phase_start[nations[1].id]["elo_rank"]
        assert start_home == 1
        assert start_away > 1

        mid_game = Game(
            tournament_id=current.id,
            home_team_id=away.id,
            away_team_id=home.id,
            date=date(2097, 2, 1),
            season=2097,
            home_score=6,
            away_score=0,
            status="final",
            game_type="tournament",
        )
        db.add(mid_game)
        db.flush()
        assert apply_tournament_game_result(db, mid_game)
        db.flush()

        live = rating_lookup(db)
        # Live ranks moved after the phase-ii game.
        assert live[nations[1].id]["elo_rank"] == 1
        assert live[nations[0].id]["elo_rank"] > 1
        # Phase-start ranks stay locked to pre-phase-ii state.
        still_start = rating_lookup_at_phase_start(db, 2097, "intl_phase_ii")
        assert still_start[nations[0].id]["elo_rank"] == start_home
        assert still_start[nations[1].id]["elo_rank"] == start_away
    finally:
        db.close()


def test_national_entry_snapshot_and_stage_payload_use_phase_start_rank() -> None:
    """Bracket display keeps phase-start rank locked but shows live Elo rating."""
    seed_database()
    db = SessionLocal()
    try:
        from backend.serializers import tournament_stage_payload
        from backend.postseason_seed import create_tournament_from_payload
        from backend.sim.tournament_entries import assemble_tournament_entries
        from backend.models import TournamentEntry, TournamentStage

        rebuild_all_nation_ratings(db)
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        assert len(nations) >= 2

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Snapshot Rank Cup",
                "type": "international",
                "team_source": "national",
                "season": 2097,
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
        assemble_tournament_entries(db, tournament)
        entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)))
        assert entries
        assert all(entry.elo_rank is not None for entry in entries)
        assert all(entry.elo_rating is not None for entry in entries)
        locked_rank = {entry.team_id: entry.elo_rank for entry in entries}
        locked_rating = {entry.team_id: entry.elo_rating for entry in entries}

        home = db.scalar(select(Team).where(Team.country == nations[0].name, Team.league_id.is_(None)))
        away = db.scalar(select(Team).where(Team.country == nations[1].name, Team.league_id.is_(None)))
        assert home is not None and away is not None
        # Force live Elo to diverge from the locked snapshot.
        home_rating = db.get(NationRating, nations[0].id)
        away_rating = db.get(NationRating, nations[1].id)
        assert home_rating is not None and away_rating is not None
        home_rating.rating = 1100.0
        away_rating.rating = 1900.0
        db.flush()

        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        payload = tournament_stage_payload(db, stage, tournament=tournament)
        by_team = {row["team"]["id"]: row for row in payload["entries"]}
        live = rating_lookup(db)
        # Rank stays locked at phase-start; rating follows live Nation Elo.
        assert by_team[home.id]["elo_rank"] == locked_rank[home.id]
        assert by_team[away.id]["elo_rank"] == locked_rank[away.id]
        assert by_team[home.id]["elo_rating"] == live[nations[0].id]["elo_rating"]
        assert by_team[away.id]["elo_rating"] == live[nations[1].id]["elo_rating"]
        assert live[nations[0].id]["elo_rating"] != locked_rating[home.id]
        assert live[nations[1].id]["elo_rating"] != locked_rating[away.id]
        assert live[nations[0].id]["elo_rank"] != locked_rank[home.id] or live[nations[1].id]["elo_rank"] != locked_rank[away.id]
    finally:
        db.close()


def test_official_rating_payload_rank_locked_rating_live() -> None:
    """Display rank stays locked; Elo rating prefers live over snapshots."""
    from types import SimpleNamespace

    from backend.nation_ratings import official_rating_payload

    entry = SimpleNamespace(elo_rank=7, elo_rating=1510.0)
    live = {"elo_rank": 1, "elo_rating": 1900.0, "elo_games": 12, "legacy_points": 5, "legacy_rank": 3}
    official = {"elo_rank": 7, "elo_rating": 1512.5, "elo_games": 0, "legacy_points": 5, "legacy_rank": 3}
    payload = official_rating_payload(entry=entry, live=live, official=official)
    assert payload["elo_rank"] == 7
    assert payload["elo_rating"] == 1900.0
    assert payload["legacy_points"] == 5
    assert payload["elo_games"] == 12

    # Without live rating, fall back to entry snapshot then official.
    no_live_rating = official_rating_payload(
        entry=SimpleNamespace(elo_rank=7, elo_rating=None),
        live={"elo_rank": 1, "elo_games": 12},
        official=official,
    )
    assert no_live_rating["elo_rank"] == 7
    assert no_live_rating["elo_rating"] == 1512.5