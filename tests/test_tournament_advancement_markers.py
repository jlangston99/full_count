"""FILE GUIDE
This file checks the little markers shown beside pool standings (like "z" for
direct qualifiers and "wc" for wildcard). It also checks that when two teams
tie on record, head-to-head wins decide who ranks higher than run differential.
"""

"""Tests for tournament pool advancement marker preview."""

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Game, Nation, TournamentAdvancementRule, TournamentEntry, TournamentGame, TournamentGroup, TournamentStage
from backend.seed import seed_database
from backend.sim.national_entries import assemble_national_entries
from backend.tournament_advancement_markers import compute_pool_advancement_markers, compute_pool_standing_map


# ---------------------------------------------------------------------------
# Helpers — fabricate head-to-head wins for a fixed order
# ---------------------------------------------------------------------------

def _set_group_head_to_head(db, stage, group, ordered_entries: list[TournamentEntry]) -> None:
    """Give each entry wins over every lower-ranked peer in the group (simple W-L ordering)."""
    for tournament_game in db.scalars(
        select(TournamentGame).where(
            TournamentGame.stage_id == stage.id,
            TournamentGame.group_id == group.id,
        )
    ).all():
        game = db.get(Game, tournament_game.game_id)
        if game is None:
            continue
        game.status = "scheduled"
        game.home_score = 0
        game.away_score = 0

    for higher_index, higher in enumerate(ordered_entries):
        for lower in ordered_entries[higher_index + 1 :]:
            tournament_game = db.scalar(
                select(TournamentGame).where(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.group_id == group.id,
                    TournamentGame.home_team_id == higher.team_id,
                    TournamentGame.away_team_id == lower.team_id,
                )
            )
            if tournament_game is None:
                tournament_game = db.scalar(
                    select(TournamentGame).where(
                        TournamentGame.stage_id == stage.id,
                        TournamentGame.group_id == group.id,
                        TournamentGame.home_team_id == lower.team_id,
                        TournamentGame.away_team_id == higher.team_id,
                    )
                )
            if tournament_game is None:
                continue
            game = db.get(Game, tournament_game.game_id)
            if game is None:
                continue
            game.status = "final"
            if game.home_team_id == higher.team_id:
                game.home_score = 5
                game.away_score = 1
            else:
                game.home_score = 1
                game.away_score = 5

    db.flush()


# ---------------------------------------------------------------------------
# World Cup-style advancement markers
# ---------------------------------------------------------------------------

def test_pool_advancement_markers_match_world_cup_stage_one_rules() -> None:
    """Top-N and rank-N rules should set the right qualifier markers in a pool group."""
    seed_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(12)).all())
        assert len(nations) == 12

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Pool Marker Test",
                "type": "international",
                "team_source": "national",
                "season": 2098,
                "phase": "intl_phase_i",
                "entry_config": {
                    "groups": [{"name": "Group A", "nation_ids": [nation.id for nation in nations]}],
                },
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Group Stage",
                        "format": "pool_play",
                        "config": {"groups": [{"name": "Group A"}], "games_per_pair": 1},
                        "groups": [{"name": "Group A"}],
                        "advancement_rules": [
                            {
                                "from_group": None,
                                "qualifier_type": "top_n",
                                "spots": 10,
                                "to_stage": 3,
                            },
                            {
                                "from_group": None,
                                "qualifier_type": "rank_n",
                                "spots": 11,
                                "to_stage": 2,
                            },
                        ],
                    },
                    {
                        "stage_number": 2,
                        "name": "Wildcard Group",
                        "format": "round_robin",
                        "config": {"groups": [{"name": "Wildcard Group"}], "group_name": "Wildcard Group"},
                        "groups": [{"name": "Wildcard Group"}],
                    },
                    {
                        "stage_number": 3,
                        "name": "Final Bracket",
                        "format": "double_elim",
                        "config": {"team_count": 64},
                    },
                ],
            },
        )
        db.commit()

        assemble_national_entries(db, tournament)
        db.commit()

        stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 1,
            )
        )
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        entries = list(
            db.scalars(
                select(TournamentEntry).where(
                    TournamentEntry.stage_id == stage.id,
                    TournamentEntry.group_id == group.id,
                )
            ).all()
        )
        assert len(entries) == 12

        # Materialize round-robin games for the group.
        for higher_index, higher in enumerate(entries):
            for lower in entries[higher_index + 1 :]:
                game = Game(
                    league_id=None,
                    tournament_id=tournament.id,
                    home_team_id=higher.team_id,
                    away_team_id=lower.team_id,
                    date=__import__("datetime").date(2098, 6, 1),
                    season=2098,
                    home_score=0,
                    away_score=0,
                    status="scheduled",
                )
                db.add(game)
                db.flush()
                db.add(
                    TournamentGame(
                        stage_id=stage.id,
                        group_id=group.id,
                        bracket_slot=f"{higher.team_id}-{lower.team_id}",
                        game_id=game.id,
                        round_number=1,
                        home_team_id=higher.team_id,
                        away_team_id=lower.team_id,
                    )
                )

        ordered = entries[:12]
        _set_group_head_to_head(db, stage, group, ordered)
        db.commit()

        rules = list(
            db.scalars(select(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id == stage.id)).all()
        )
        stage_entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
        markers = compute_pool_advancement_markers(db, stage, rules, stage_entries)
        standings = compute_pool_standing_map(db, stage, stage_entries)

        rank_by_team = {team_id: rank for team_id, rank in standings.items()}
        # Plain: 1st gets "z", places 2-10 get "v", 11th gets wildcard "wc"
        assert markers[ordered[0].team_id] == ["z"]
        assert markers[ordered[1].team_id] == ["v"]
        assert markers[ordered[9].team_id] == ["v"]
        wc_team_id = next(team_id for team_id, rank in standings.items() if rank == 11)
        assert markers[wc_team_id] == ["wc"]
        assert rank_by_team[ordered[0].team_id] == 1
        assert rank_by_team[ordered[9].team_id] == 10
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Head-to-head over run differential
# ---------------------------------------------------------------------------

def test_pool_standing_map_uses_head_to_head_over_run_differential() -> None:
    """When two teams tie on record, the one that won their direct matchup ranks higher."""
    seed_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(3)).all())
        assert len(nations) == 3

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "H2H Standing Test",
                "type": "international",
                "team_source": "national",
                "season": 2099,
                "phase": "intl_phase_i",
                "entry_config": {
                    "groups": [{"name": "Group A", "nation_ids": [nation.id for nation in nations]}],
                },
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Wildcard Group",
                        "format": "pool_play",
                        "config": {"groups": [{"name": "Group A"}], "games_per_pair": 1},
                        "groups": [{"name": "Group A"}],
                    },
                ],
            },
        )
        db.commit()

        assemble_national_entries(db, tournament)
        db.commit()

        stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 1,
            )
        )
        group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
        entries = list(
            db.scalars(
                select(TournamentEntry).where(
                    TournamentEntry.stage_id == stage.id,
                    TournamentEntry.group_id == group.id,
                )
            ).all()
        )
        assert len(entries) == 3
        leader, h2h_winner, h2h_loser = entries

        def _add_final_game(home: TournamentEntry, away: TournamentEntry, home_score: int, away_score: int) -> None:
            game = Game(
                league_id=None,
                tournament_id=tournament.id,
                home_team_id=home.team_id,
                away_team_id=away.team_id,
                date=__import__("datetime").date(2099, 6, 1),
                season=2099,
                home_score=home_score,
                away_score=away_score,
                status="final",
            )
            db.add(game)
            db.flush()
            db.add(
                TournamentGame(
                    stage_id=stage.id,
                    group_id=group.id,
                    bracket_slot=f"{home.team_id}-{away.team_id}",
                    game_id=game.id,
                    round_number=1,
                    home_team_id=home.team_id,
                    away_team_id=away.team_id,
                )
            )

        # Plain: leader beats both; h2h_winner beats h2h_loser in their direct game
        _add_final_game(leader, h2h_winner, 5, 1)
        _add_final_game(leader, h2h_loser, 5, 1)
        _add_final_game(h2h_winner, h2h_loser, 5, 3)
        db.commit()

        standings = compute_pool_standing_map(db, stage, entries)
        # Plain: final order should be leader, then h2h winner, then h2h loser
        assert standings[leader.team_id] == 1
        assert standings[h2h_winner.team_id] == 2
        assert standings[h2h_loser.team_id] == 3
    finally:
        db.close()
