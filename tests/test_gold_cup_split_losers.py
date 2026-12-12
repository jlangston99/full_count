"""Gold Cup sized triple-elim split entry must seat the losers band and show a bracket."""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import seed_database
from backend.serializers import tournament_stage_payload
from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round


def test_thirty_two_team_three_band_seats_losers_play_in() -> None:
    """8 winners + 8 middle + 16 losers cannot open inside 4 L2 matches.

    The losers band plays L2-R0, and the stage payload includes those series
    so the bracket page is not empty.
    """
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(32)).all())
        assert len(teams) == 32
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Gold Cup Split Bracket",
                "type": "league_cup",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Gold Cup Bracket",
                        "format": "triple_elim",
                        "config": {
                            "team_count": 32,
                            "seeded": True,
                            "default_games": 1,
                            "winners_seeds": 8,
                            "middle_seeds": 8,
                            "play_in_byes": 8,
                            "entry_by_finish": {
                                "1": "winners",
                                "2": "middle",
                                "3": "losers",
                                "4": "losers",
                            },
                            "seeding": {
                                "initial": "split_bracket",
                                "reseed_each_round": False,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    group_id=None,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()

        initialize_stage(db, stage.id)
        db.commit()
        db.refresh(stage)

        config = stage.config or {}
        state = config.get("me_state") or {}
        slot_teams = state.get("slot_teams") or {}
        placed = {
            team_id
            for pair in slot_teams.values()
            for team_id in (pair or [])
            if team_id is not None
        }
        assert placed == {team.id for team in teams}

        play_in = [
            pair
            for slot_key, pair in slot_teams.items()
            if str(slot_key).startswith("L2-R0-")
        ]
        assert len(play_in) == 8
        assert all(pair and pair[0] is not None and pair[1] is not None for pair in play_in)
        loser_seeds = {
            seed_by_team[team_id]
            for pair in play_in
            for team_id in pair
        }
        assert loser_seeds == set(range(17, 33))

        l2_r1 = (config.get("me_slots") or {}).get("L2-R1-M1") or {}
        assert (l2_r1.get("source_a") or {}).get("kind") == "winner"
        assert str((l2_r1.get("source_a") or {}).get("slot") or "").startswith("L2-R0-")

        payload = tournament_stage_payload(db, stage, tournament=tournament, include_games=True)
        bracket_games = payload.get("bracket_games") or []
        play_in_rows = [row for row in bracket_games if str(row.get("bracket_slot") or "").startswith("L2-R0-")]
        assert len(play_in_rows) == 8
        assert all(
            (row.get("game") or {}).get("away_team") and (row.get("game") or {}).get("home_team")
            for row in play_in_rows
        )
        assert all(row.get("round_label") == "Losers Play-In" for row in play_in_rows)

        winners_openers = [
            row for row in bracket_games if str(row.get("bracket_slot") or "").startswith("W-R1-")
        ]
        middle_openers = [
            row for row in bracket_games if str(row.get("bracket_slot") or "").startswith("L1-R1-")
        ]
        assert winners_openers
        assert middle_openers
        assert all(
            (row.get("game") or {}).get("away_team") or (row.get("game") or {}).get("home_team")
            for row in winners_openers + middle_openers
        )

        wave_zero = (config.get("me_waves") or [[]])[0]
        assert all(f"L2-R0-M{index}" in wave_zero for index in range(1, 9))

        result = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        assert not result.get("stuck")
        db.refresh(stage)
        play_in_games = list(
            db.scalars(
                select(TournamentGame).where(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.bracket_slot.like("L2-R0-%"),
                )
            ).all()
        )
        assert len(play_in_games) == 8

        scheduled_prefixes = set()
        for _ in range(16):
            db.refresh(stage)
            games = list(
                db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()
            )
            scheduled_slots = [str(game.bracket_slot or "") for game in games if game.bracket_slot]
            if (
                any(slot.startswith("W-R2-") for slot in scheduled_slots)
                and any(slot.startswith("L1-R2-") for slot in scheduled_slots)
                and any(slot.startswith("L2-R1-") for slot in scheduled_slots)
            ):
                break
            result = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            assert not result.get("stuck"), result

        db.refresh(stage)
        games = list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all())
        wr2_slots = {
            game.bracket_slot
            for game in games
            if str(game.bracket_slot or "").startswith("W-R2-")
        }
        l1_r2_slots = {
            game.bracket_slot
            for game in games
            if str(game.bracket_slot or "").startswith("L1-R2-")
        }
        l2_r1_slots = {
            game.bracket_slot
            for game in games
            if str(game.bracket_slot or "").startswith("L2-R1-")
        }
        assert wr2_slots
        assert l1_r2_slots
        assert l2_r1_slots
        assert (stage.config or {}).get("me_state", {}).get("current_wave_index", 0) >= 1

        wr2_teams = {
            team_id
            for slot_key, pair in ((stage.config or {}).get("me_state") or {}).get("slot_teams", {}).items()
            if str(slot_key).startswith("W-R2-")
            for team_id in (pair or [])
            if team_id is not None
        }
        two_team_wr2 = [
            pair
            for slot_key, pair in ((stage.config or {}).get("me_state") or {}).get("slot_teams", {}).items()
            if str(slot_key).startswith("W-R2-") and pair and pair[0] is not None and pair[1] is not None
        ]
        assert len(two_team_wr2) == 4
        assert {seed_by_team[team_id] for team_id in wr2_teams} == set(range(1, 9))
    finally:
        db.close()
