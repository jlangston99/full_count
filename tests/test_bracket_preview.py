"""FILE GUIDE
This file checks the bracket preview shown before games are played. Users should
see scheduled first-round matchups for double-elimination brackets, and later
rounds should appear in the API after simulation advances the bracket.
"""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Nation, Team, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.serializers import tournament_stage_payload
from backend.sim.national_entries import assemble_national_entries


# ---------------------------------------------------------------------------
# Pre-game bracket preview
# ---------------------------------------------------------------------------

def test_double_elim_stage_exposes_bracket_preview_before_games() -> None:
    """Before any games, an 8-team double-elim stage should list winners-bracket round-one slots."""
    seed_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(8)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Bracket Preview Test",
                "type": "international",
                "season": 2101,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [nation.id for nation in nations]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 7,
                            "rounds": [{"round": 1, "games": 3}],
                        },
                    },
                ],
            },
        )
        db.flush()
        assemble_national_entries(db, tournament)
        db.flush()

        stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 1,
            )
        )
        assert stage is not None
        assert db.scalar(select(TournamentEntry.id).where(TournamentEntry.stage_id == stage.id)) is not None

        payload = tournament_stage_payload(db, stage)
        # Plain: entries and bracket games should exist with winners round-one slots
        assert payload["entries"]
        assert payload["bracket_games"]
        assert all(row["game"] is not None for row in payload["bracket_games"])
        assert any(row["bracket_slot"].startswith("W-R1-M") for row in payload["bracket_games"])
        assert {row["best_of"] for row in payload["bracket_games"] if row["bracket_round"] == 1} == {3}
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Bracket display after partial simulation
# ---------------------------------------------------------------------------

def test_double_elim_payload_includes_later_rounds_after_simulation() -> None:
    """After play-in and round one finish, the API should show winners round-two matchups."""
    from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round

    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(24)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Euro Bracket Round Display Test",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Championship Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 24,
                            "seeded": True,
                            "default_games": 1,
                            "play_in_byes": 8,
                            "winners_seeds": 16,
                            "entry_by_finish": {
                                str(rank): ("winners" if rank <= 8 else "losers") for rank in range(1, 13)
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 1,
            )
        )
        assert stage is not None
        for seed, team in enumerate(teams, start=1):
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

        for _ in range(40):
            db.refresh(stage)
            if stage.status == "complete":
                break
            state = (stage.config or {}).get("me_state", {})
            slot_winners = state.get("slot_winners", {})
            if all(f"W-R1-M{index}" in slot_winners for index in range(1, 17)):
                break
            simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()

        payload = tournament_stage_payload(db, stage)
        slots = {row["bracket_slot"] for row in payload["bracket_games"] if row.get("bracket_slot")}
        # Plain: winners round two should appear in the bracket payload
        assert any(slot.startswith("W-R2-M") for slot in slots), sorted(slots)
        assert any(row.get("bracket_round") == 2 for row in payload["bracket_games"])
    finally:
        db.close()
