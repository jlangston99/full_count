"""Create Tournament / later playoff series length and bracket repair."""

from __future__ import annotations

from sqlalchemy import func, select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import League, Team, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import seed_database
from backend.serializers import _bracket_games_payload, tournament_stage_payload
from backend.sim.postseason_entries import assemble_club_entries
from backend.sim.tournament_engine import (
    initialize_stage,
    repair_club_postseason_series_configs,
    simulate_bracket_round,
)


def _league_with_teams(db, *, n: int = 4) -> tuple[League, list[Team]]:
    league = db.scalar(select(League).order_by(League.id).limit(1))
    assert league is not None
    teams = list(db.scalars(select(Team).where(Team.league_id == league.id).limit(n)).all())
    assert len(teams) >= 2
    for index, team in enumerate(teams):
        team.wins = 100 - index
        team.losses = index
    db.flush()
    return league, teams


def test_create_tournament_postseason_honors_bo7_default_games() -> None:
    """Postseason I create expands default_games into rounds so sim schedules Bo7."""
    seed_database()
    db = SessionLocal()
    try:
        league, _teams = _league_with_teams(db)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Later League Playoffs Bo7",
                "type": "postseason_i",
                "team_source": "club",
                "season": 2099,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": {
                    "league_ids": [league.id],
                    "rules": [
                        {
                            "league_id": league.id,
                            "scope": "league",
                            "selection": "top_n",
                            "spots": 4,
                            "after": 0,
                        }
                    ],
                    "seeding": {"order": "rule_order", "bracket": "standard"},
                },
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {
                            "team_count": 1,
                            "seeded": True,
                            "default_games": 7,
                            "rounds": [],
                        },
                    }
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        assert stage.config["team_count"] == 4
        assert stage.config["default_games"] == 7
        assert stage.config["rounds"] == [
            {"round": 1, "games": 7},
            {"round": 2, "games": 7},
        ]
        assert stage.config["seeding"]["initial"] == "preserve_entry_seeds"
    finally:
        db.close()


def test_later_created_playoff_assembles_entries_and_schedules_bo7() -> None:
    """Mid-save Postseason I: standings entries + Bo7 series games after initialize."""
    seed_database()
    db = SessionLocal()
    try:
        league, teams = _league_with_teams(db, n=4)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Mid Save Playoffs",
                "type": "postseason_i",
                "team_source": "club",
                "season": 2098,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": {
                    "league_ids": [league.id],
                    "rules": [
                        {
                            "league_id": league.id,
                            "scope": "league",
                            "selection": "top_n",
                            "spots": 2,
                            "after": 0,
                        }
                    ],
                    "seeding": {"order": "rule_order", "bracket": "standard"},
                },
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Finals",
                        "format": "single_elim",
                        "config": {"team_count": 1, "seeded": True, "default_games": 7},
                    }
                ],
            },
        )
        db.commit()
        assemble_club_entries(db, tournament)
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        assert len(entries) == 2

        initialize_stage(db, stage.id)
        db.commit()
        db.refresh(stage)
        assert int(stage.config.get("team_count") or 0) >= 2
        assert int(stage.config.get("play_in_byes") or 0) == 0
        games = db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()
        assert len(games) == 1
        assert games[0].series_game_number == 1
        assert _round_series_is_seven(stage)

        payload = tournament_stage_payload(db, stage)
        assert payload["bracket_games"]
        assert any(row.get("best_of") == 7 for row in payload["bracket_games"])
    finally:
        db.close()


def _round_series_is_seven(stage: TournamentStage) -> bool:
    from backend.sim.tournament_engine import _round_series_length

    return _round_series_length(stage.config or {}, 1) == 7


def test_best_of_series_continues_after_game_one_when_bo7() -> None:
    """best_of_series with default_games=7 must not complete after a single win."""
    seed_database()
    db = SessionLocal()
    try:
        league, teams = _league_with_teams(db, n=2)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Bo7 Series Final",
                "type": "postseason_i",
                "team_source": "club",
                "season": 2097,
                "phase": "postseason_i",
                "league_id": league.id,
                "entry_config": {
                    "league_ids": [league.id],
                    "rules": [
                        {
                            "league_id": league.id,
                            "scope": "league",
                            "selection": "top_n",
                            "spots": 2,
                            "after": 0,
                        }
                    ],
                },
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final",
                        "format": "best_of_series",
                        "config": {"default_games": 7, "rounds": []},
                    }
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        assert stage.config["matchups"] == [{"games": 7}]
        for seed, team in enumerate(teams[:2], start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()
        initialize_stage(db, stage.id)
        db.commit()
        result = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        assert result.get("round_complete") is False
        assert stage.status == "in_progress"
        game_count = db.scalar(
            select(func.count()).select_from(TournamentGame).where(TournamentGame.stage_id == stage.id)
        )
        assert game_count >= 2
    finally:
        db.close()


def test_single_elim_bracket_payload_shows_matchups_while_in_progress() -> None:
    """Bracket API keeps showing R1 (and TBD later rounds) once games exist."""
    seed_database()
    db = SessionLocal()
    try:
        league, teams = _league_with_teams(db, n=4)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Bracket In Progress",
                "type": "postseason_i",
                "team_source": "club",
                "season": 2096,
                "phase": "postseason_i",
                "league_id": league.id,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {"team_count": 4, "seeded": True, "default_games": 7},
                    }
                ],
            },
        )
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        for seed, team in enumerate(teams[:4], start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()
        initialize_stage(db, stage.id)
        db.commit()
        games = list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)))
        payload = _bracket_games_payload(db, stage, games)
        slots = {row["bracket_slot"] for row in payload}
        assert any(slot.startswith("R1-M") for slot in slots)
        assert any(slot.startswith("R2-M") for slot in slots)
        assert all(row.get("best_of") == 7 for row in payload if row.get("bracket_slot", "").startswith("R1"))
    finally:
        db.close()


def test_repair_resims_ghost_complete_playoffs_with_no_games() -> None:
    """Complete + zero games + cloned series_wins should reopen and produce real games."""
    seed_database()
    db = SessionLocal()
    try:
        league, teams = _league_with_teams(db, n=2)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Ghost Complete Playoffs",
                "type": "postseason_i",
                "team_source": "club",
                "season": 2096,
                "phase": "postseason_i",
                "league_id": league.id,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "best_of_series",
                        "config": {
                            "team_count": 2,
                            "seeded": True,
                            "default_games": 7,
                            "matchups": [{"games": 7}],
                        },
                    }
                ],
            },
        )
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        for seed, team in enumerate(teams[:2], start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        # Prior-year series_wins (wrong teams) with no TournamentGames.
        stage.config = {
            "team_count": 2,
            "seeded": True,
            "default_games": 7,
            "matchups": [{"games": 7}],
            "series_wins": {"S1": {"99901": 4, "99902": 1}},
        }
        stage.status = "complete"
        tournament.status = "complete"
        db.commit()

        assert repair_club_postseason_series_configs(db) is True
        db.commit()
        db.refresh(stage)
        db.refresh(tournament)
        assert stage.status == "complete"
        assert tournament.status == "complete"
        games = list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)))
        assert len(games) >= 4
        series_wins = (stage.config or {}).get("series_wins") or {}
        assert "S1" in series_wins
        assert set(series_wins["S1"]).issubset({str(teams[0].id), str(teams[1].id)})
        champion = db.scalar(
            select(TournamentEntry).where(
                TournamentEntry.stage_id == stage.id,
                TournamentEntry.status == "champion",
            )
        )
        assert champion is not None
    finally:
        db.close()


def test_repair_fixes_team_count_one_play_in_bye_brackets() -> None:
    """Repair ESL-style team_count=1 / play_in_byes=1 empty brackets."""
    seed_database()
    db = SessionLocal()
    try:
        league, teams = _league_with_teams(db, n=2)
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Broken Bye Playoffs",
                "type": "postseason_i",
                "team_source": "club",
                "season": 2095,
                "phase": "postseason_i",
                "league_id": league.id,
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoffs",
                        "format": "single_elim",
                        "config": {
                            "team_count": 2,
                            "seeded": True,
                            "default_games": 7,
                            "rounds": [{"round": 1, "games": 7}],
                        },
                    }
                ],
            },
        )
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        for seed, team in enumerate(teams[:2], start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        # Simulate the broken authoring state found in Olympic.sim ESL.
        stage.config = {
            "team_count": 1,
            "seeded": True,
            "default_games": 7,
            "rounds": [{"round": 1, "games": 7}],
            "series_wins": {},
            "play_in_byes": 1,
            "slot_meta": {},
        }
        stage.status = "in_progress"
        tournament.status = "in_progress"
        db.commit()

        assert repair_club_postseason_series_configs(db) is True
        db.commit()
        db.refresh(stage)
        assert stage.config["team_count"] == 2
        assert int(stage.config.get("play_in_byes") or 0) == 0
        games = db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()
        assert len(games) >= 1
    finally:
        db.close()
