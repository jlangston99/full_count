"""Final-stage champion wins over intermediate multi-elim bracket champions."""

from __future__ import annotations

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import Team, Tournament, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.serializers import _tournament_winner_summary, team_name, tournament_payload
from backend.sim.tournament_engine import (
    _tournament_champion_team,
    sync_advanced_entry_statuses,
)
from backend.tournament_history import build_tournament_history


def test_winner_summary_prefers_final_stage_champion_over_intermediate() -> None:
    """Stage-3-style bracket champions must not overwrite the Final Bracket winner."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(3)).all())
        assert len(teams) == 3
        early_a, early_b, final_champ = teams

        tournament = Tournament(
            name="Champion Resolve Cup",
            abbreviation="CRC",
            type="international",
            team_source="club",
            season=2005,
            phase="intl_phase_i",
            status="complete",
            is_recurring=True,
            recurrence_years=1,
        )
        db.add(tournament)
        db.flush()

        playoff = TournamentStage(
            tournament_id=tournament.id,
            stage_number=3,
            name="Playoff Brackets",
            format="double_elim",
            status="complete",
            config={"team_count": 2, "independent_bracket_count": 2},
        )
        final = TournamentStage(
            tournament_id=tournament.id,
            stage_number=5,
            name="Final Bracket",
            format="double_elim",
            status="complete",
            config={"team_count": 2},
        )
        db.add_all([playoff, final])
        db.flush()

        # Intermediate independent-bracket winners stay marked champion (WC Stage 3 bug).
        for team in (early_a, early_b):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=playoff.id,
                    team_id=team.id,
                    seed=1,
                    status="champion",
                )
            )
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=final.id,
                    team_id=team.id,
                    seed=2,
                    status="eliminated",
                )
            )
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=final.id,
                team_id=final_champ.id,
                seed=1,
                status="champion",
            )
        )
        # Insert St-Helena-style later so unordered last-write would pick the wrong team.
        db.flush()
        db.commit()

        assert team_name(_tournament_champion_team(db, tournament.id)) == team_name(final_champ)

        summary = _tournament_winner_summary(db, tournament)
        assert summary is not None
        assert summary["recent_winner"]["team_id"] == final_champ.id
        assert summary["most_common_winner"]["team_id"] == final_champ.id
        assert summary["most_common_winner"]["count"] == 1

        payload = tournament_payload(tournament, db)
        assert payload["champion"] is not None
        assert payload["champion"]["team_id"] == final_champ.id
        assert payload["champion"]["season"] == tournament.season

        history = build_tournament_history(db, tournament)
        assert len(history) == 1
        assert history[0]["top_four"][0]["team_id"] == final_champ.id
        assert history[0]["champion_championships"] == 1

        # Repair path: intermediate champions that advanced become "advanced".
        assert sync_advanced_entry_statuses(db) is True
        db.commit()
        playoff_statuses = {
            entry.team_id: entry.status
            for entry in db.scalars(
                select(TournamentEntry).where(TournamentEntry.stage_id == playoff.id)
            ).all()
        }
        assert playoff_statuses[early_a.id] == "advanced"
        assert playoff_statuses[early_b.id] == "advanced"
        final_entry = db.scalar(
            select(TournamentEntry).where(
                TournamentEntry.stage_id == final.id,
                TournamentEntry.team_id == final_champ.id,
            )
        )
        assert final_entry is not None
        assert final_entry.status == "champion"
    finally:
        db.close()


def test_edition_champion_is_per_tournament_not_series_recent() -> None:
    """List/detail champion is this edition's final-stage winner; series recent stays separate."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.is_not(None)).limit(2)).all())
        assert len(teams) == 2
        older_champ, newer_champ = teams

        older = Tournament(
            name="Edition Champ Cup",
            abbreviation="ECC",
            type="international",
            team_source="club",
            season=2010,
            phase="intl_phase_i",
            status="complete",
            is_recurring=True,
            recurrence_years=1,
        )
        newer = Tournament(
            name="Edition Champ Cup",
            abbreviation="ECC",
            type="international",
            team_source="club",
            season=2011,
            phase="intl_phase_i",
            status="complete",
            is_recurring=True,
            recurrence_years=1,
        )
        unfinished = Tournament(
            name="Edition Champ Cup",
            abbreviation="ECC",
            type="international",
            team_source="club",
            season=2012,
            phase="intl_phase_i",
            status="in_progress",
            is_recurring=True,
            recurrence_years=1,
        )
        db.add_all([older, newer, unfinished])
        db.flush()

        for tournament, champ in ((older, older_champ), (newer, newer_champ)):
            stage = TournamentStage(
                tournament_id=tournament.id,
                stage_number=1,
                name="Final",
                format="single_elim",
                status="complete",
                config={"team_count": 2},
            )
            db.add(stage)
            db.flush()
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=champ.id,
                    seed=1,
                    status="champion",
                )
            )
        db.flush()
        db.commit()

        older_payload = tournament_payload(older, db)
        newer_payload = tournament_payload(newer, db)
        unfinished_payload = tournament_payload(unfinished, db)

        assert older_payload["champion"]["team_id"] == older_champ.id
        assert newer_payload["champion"]["team_id"] == newer_champ.id
        assert unfinished_payload["champion"] is None

        # Series rollup still points at the newest crowned edition.
        assert older_payload["winner_summary"]["recent_winner"]["team_id"] == newer_champ.id
        assert older_payload["winner_summary"]["recent_winner"]["season"] == 2011
        assert older_payload["winner_summary"]["most_common_winner"]["count"] == 1
    finally:
        db.close()
