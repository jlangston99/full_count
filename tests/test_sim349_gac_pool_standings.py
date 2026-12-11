"""SIM-349: GAC / pool-stage standings when games were stored as bracket orphans."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import (
    Game,
    Nation,
    TournamentEntry,
    TournamentGame,
    TournamentGroup,
    TournamentStage,
)
from backend.seed import seed_database
from backend.serializers import tournament_stage_payload
from backend.sim.national_entries import get_or_create_national_team
from backend.sim.tournament_engine import repair_orphaned_pool_games, simulate_bracket_round


def _nation_team(db, country: str):
    nation = db.scalar(select(Nation).where(Nation.name == country))
    assert nation is not None, f"Nation not found: {country}"
    return nation, get_or_create_national_team(db, nation)


def _make_pool_stage(db, *, season: int = 2301):
    nations_and_teams = [
        _nation_team(db, "Japan"),
        _nation_team(db, "South Korea"),
        _nation_team(db, "Taiwan"),
        _nation_team(db, "Australia"),
    ]
    nations = [row[0] for row in nations_and_teams]
    teams = [row[1] for row in nations_and_teams]
    tournament = create_tournament_from_payload(
        db,
        {
            "name": "SIM-349 Pool Standings Cup",
            "abbreviation": "S349",
            "type": "gac",
            "team_source": "national",
            "season": season,
            "phase": "postseason_ii",
            "entry_config": {"nation_ids": [nation.id for nation in nations]},
            "stages": [
                {
                    "stage_number": 0,
                    "name": "GAC Qualifying Tiebreaker",
                    "format": "pool_play",
                    "groups": [{"name": "Qualifier Pool"}],
                    "config": {
                        "groups": [{"name": "Qualifier Pool"}],
                        "games_per_pair": 1,
                        "qualifying_tiebreaker": True,
                    },
                },
                {
                    "stage_number": 1,
                    "name": "Championship Bracket",
                    "format": "single_elim",
                    "config": {"team_count": 2, "seeded": True},
                },
            ],
        },
    )
    db.flush()
    stage = db.scalar(
        select(TournamentStage).where(
            TournamentStage.tournament_id == tournament.id,
            TournamentStage.stage_number == 0,
        )
    )
    assert stage is not None
    group = db.scalar(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id))
    assert group is not None
    for seed, team in enumerate(teams, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                group_id=group.id,
                team_id=team.id,
                seed=seed,
                status="active",
            )
        )
    db.flush()
    stage.status = "in_progress"
    stage.current_bracket_round = 1
    db.flush()
    return tournament, stage, group, teams


def _orphan_final(db, tournament, stage, home, away, *, home_score: int, away_score: int, round_number: int = 1):
    """Schedule a final pool game the broken GAC path way: group_id null + bracket slot."""
    game = Game(
        league_id=None,
        tournament_id=tournament.id,
        home_team_id=home.id,
        away_team_id=away.id,
        date=date(tournament.season, 10, round_number),
        season=tournament.season,
        home_score=home_score,
        away_score=away_score,
        status="final",
        game_type="tournament",
    )
    db.add(game)
    db.flush()
    db.add(
        TournamentGame(
            stage_id=stage.id,
            group_id=None,
            bracket_slot=f"R{round_number}-M{home.id}",
            game_id=game.id,
            round_number=round_number,
            home_team_id=home.id,
            away_team_id=away.id,
        )
    )
    db.flush()


def test_repair_orphaned_pool_games_reattaches_group_id() -> None:
    seed_database()
    db = SessionLocal()
    try:
        tournament, stage, group, teams = _make_pool_stage(db, season=2301)
        _orphan_final(db, tournament, stage, teams[0], teams[1], home_score=4, away_score=1)
        _orphan_final(db, tournament, stage, teams[2], teams[3], home_score=2, away_score=3, round_number=1)

        before = list(
            db.scalars(
                select(TournamentGame).where(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.group_id.is_(None),
                )
            ).all()
        )
        assert len(before) == 2

        repaired = repair_orphaned_pool_games(db, stage)
        assert repaired, "expected orphaned pool games to be reattached"
        remaining = list(
            db.scalars(
                select(TournamentGame).where(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.group_id.is_(None),
                )
            ).all()
        )
        assert remaining == []
        attached = list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all())
        assert len(attached) == 2
        assert all(row.group_id == group.id for row in attached)
        assert all(row.bracket_slot is None for row in attached)
    finally:
        db.close()


def test_stage_payload_repairs_orphans_and_exposes_standings() -> None:
    seed_database()
    db = SessionLocal()
    try:
        tournament, stage, group, teams = _make_pool_stage(db, season=2302)
        _orphan_final(db, tournament, stage, teams[0], teams[1], home_score=5, away_score=0)
        _orphan_final(db, tournament, stage, teams[0], teams[2], home_score=3, away_score=1, round_number=2)
        db.commit()

        payload = tournament_stage_payload(db, stage, tournament=tournament, include_games=True)
        assert payload["format"] == "pool_play"
        assert payload["bracket_games"] == []
        assert len(payload["groups"]) == 1
        pool = payload["groups"][0]
        assert pool["id"] == group.id
        assert len(pool["games"]) == 2
        assert len(pool["standings"]) == 4
        by_team = {row["team_id"]: row for row in pool["standings"]}
        assert by_team[teams[0].id]["wins"] == 2
        assert by_team[teams[0].id]["losses"] == 0
        assert by_team[teams[1].id]["wins"] == 0
        assert by_team[teams[1].id]["losses"] == 1
    finally:
        db.close()


def test_simulate_bracket_round_redirects_pool_stage() -> None:
    """Defense in depth: bracket entry point must not orphan pool games."""
    seed_database()
    db = SessionLocal()
    try:
        tournament, stage, group, teams = _make_pool_stage(db, season=2303)
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)):
            # Leave status pending so initialize runs through the redirect path.
            pass
        stage.status = "pending"
        stage.current_bracket_round = None
        db.flush()

        payload = simulate_bracket_round(db, stage.id, write_logs=False)
        db.flush()
        assert payload["format"] == "pool_play" or payload.get("stage_id") == stage.id
        orphans = list(
            db.scalars(
                select(TournamentGame).where(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.group_id.is_(None),
                )
            ).all()
        )
        assert orphans == []
        games = list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all())
        assert games
        assert all(row.group_id == group.id for row in games)
        # teams unused except for membership
        assert {entry.team_id for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id))} == {
            team.id for team in teams
        }
    finally:
        db.close()
