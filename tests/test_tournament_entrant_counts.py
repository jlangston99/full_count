"""FILE GUIDE
This file checks how many teams a tournament expects at each stage. Counts can
come from configuration before entries exist, from actual entries after nations
join, and winner summaries should include logo and color branding fields.
"""

from __future__ import annotations

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import Nation, Team, Tournament, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.serializers import tournament_payload, tournament_stage_payload
from backend.creation import create_tournament_from_payload
from backend.tournament_entrant_counts import tournament_entrant_counts, tournament_total_entrants


# ---------------------------------------------------------------------------
# Configured vs estimated entrant counts
# ---------------------------------------------------------------------------

def test_national_tournament_configured_entrant_counts() -> None:
    """Before entries exist, counts should come from config; later stages may be estimated."""
    seed_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Entrant Count Test",
                "type": "international",
                "season": 2098,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [nations[0].id, nations[1].id]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Pools",
                        "format": "pool_play",
                        "groups": [{"name": "Pool A"}, {"name": "Pool B"}],
                    },
                    {
                        "stage_number": 2,
                        "name": "Bracket",
                        "format": "single_elim",
                        "config": {"team_count": 4},
                        "advancement_rules": [],
                    },
                ],
            },
        )
        db.flush()
        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number)
            ).all()
        )
        stages[0].advancement_rules  # ensure relationships load
        from backend.models import TournamentAdvancementRule

        db.add(
            TournamentAdvancementRule(
                from_stage_id=stages[0].id,
                to_stage_id=stages[1].id,
                qualifier_type="top_n",
                spots=1,
            )
        )
        db.flush()

        total, source = tournament_total_entrants(db, tournament, stages)
        # Plain: two nations configured — total 2, source "configured"
        assert total == 2
        assert source == "configured"

        counts = tournament_entrant_counts(db, tournament, stages)
        assert counts[stages[0].id] == (2, "configured")
        assert counts[stages[1].id] == (2, "estimated")

        payload = tournament_payload(tournament, db)
        assert payload["total_entrants"] == 2
        assert payload["entrant_count_source"] == "configured"

        stage_payload = tournament_stage_payload(db, stages[0], tournament=tournament, stages=stages, stage_counts=counts)
        assert stage_payload["entry_count"] == 2
        assert stage_payload["entry_count_source"] == "configured"
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Actual counts after entries are assembled
# ---------------------------------------------------------------------------

def test_actual_entrant_counts_after_entries_created() -> None:
    """After national entries are created, counts should switch to actual entrants."""
    seed_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Actual Entrant Count Test",
                "type": "international",
                "season": 2099,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [nations[0].id, nations[1].id]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final",
                        "format": "single_elim",
                        "config": {"team_count": 2, "rounds": [{"round": 1, "games": 1}]},
                    },
                ],
            },
        )
        db.flush()
        stage = db.scalar(
            select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)
        )
        from backend.sim.national_entries import assemble_national_entries

        assemble_national_entries(db, tournament)
        db.flush()

        total, source = tournament_total_entrants(db, tournament)
        assert total == 2
        assert source == "actual"

        entry_count = db.scalar(
            select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)
        )
        assert entry_count is not None
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Winner summary branding
# ---------------------------------------------------------------------------

def test_tournament_winner_summary_includes_team_logo_fields() -> None:
    """Tournament winner summaries should copy logo paths and team colors from team branding."""
    from backend.serializers import team_payload
    from backend.sim.tournament_entries import assemble_tournament_entries
    from backend.team_scope import is_national_team

    seed_database()
    db = SessionLocal()
    try:
        nations = list(db.scalars(select(Nation).order_by(Nation.id).limit(2)).all())
        assert len(nations) >= 1
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "Winner Logo Test Cup",
                "type": "international",
                "team_source": "national",
                "season": 2097,
                "phase": "intl_phase_i",
                "entry_config": {"nation_ids": [nations[0].id]},
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Final",
                        "format": "single_elim",
                        "config": {"team_count": 2, "rounds": [{"round": 1, "games": 1}]},
                    },
                ],
            },
        )
        assemble_tournament_entries(db, tournament)
        national_team = db.scalar(
            select(Team).where(Team.country == nations[0].name, Team.league_id.is_(None))
        )
        assert national_team is not None
        assert is_national_team(national_team)
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        entry = db.scalar(
            select(TournamentEntry).where(
                TournamentEntry.tournament_id == tournament.id,
                TournamentEntry.stage_id == stage.id,
                TournamentEntry.team_id == national_team.id,
            )
        )
        assert entry is not None
        entry.status = "champion"
        db.commit()

        payload = tournament_payload(tournament, db)
        winner = payload["winner_summary"]["recent_winner"]
        champion = payload["champion"]
        branding = team_payload(national_team, None)

        # Plain: winner block should mirror national team logo and colors
        assert winner["team_id"] == national_team.id
        assert winner["is_national"] is True
        assert winner["logo_path"] == branding["logo_path"]
        assert winner["logo_paths"] == branding["logo_paths"]
        assert winner["color_primary"] == branding["color_primary"]
        assert winner["color_secondary"] == branding["color_secondary"]
        assert champion is not None
        assert champion["team_id"] == national_team.id
        assert champion["logo_path"] == branding["logo_path"]
        assert champion["season"] == tournament.season
    finally:
        db.close()
