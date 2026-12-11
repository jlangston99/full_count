"""FILE GUIDE
This file checks the short news headlines shown when tournaments finish or
advance. It verifies champion headlines, tournament-complete messages, highlight
merging, and phase-advance announcements read correctly.
"""

from backend.database import SessionLocal
from backend.models import Team, Tournament, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.sim.headlines import (
    build_phase_advance_headline,
    build_tournament_finished_headline,
    build_tournament_round_headline,
    merge_highlights_into_payload,
)


# ---------------------------------------------------------------------------
# Shared setup — a completed bracket with a champion
# ---------------------------------------------------------------------------

def _bracket_setup(db):
    """Create a small completed playoff bracket with one champion team."""
    tournament = Tournament(
        season=2001,
        name="National League Playoffs",
        type="postseason_i",
        phase="postseason_i",
        status="in_progress",
    )
    db.add(tournament)
    db.flush()

    stage = TournamentStage(
        tournament_id=tournament.id,
        stage_number=1,
        name="Bracket",
        format="single_elimination",
        status="complete",
    )
    db.add(stage)
    db.flush()

    team = Team(name="Metro", nick_name="Stars", abbreviation="MET", country="USA")
    db.add(team)
    db.flush()

    db.add(
        TournamentEntry(
            tournament_id=tournament.id,
            stage_id=stage.id,
            team_id=team.id,
            seed=1,
            status="champion",
        )
    )
    db.flush()
    return tournament, stage, team


# ---------------------------------------------------------------------------
# Headline builders
# ---------------------------------------------------------------------------

def test_build_tournament_round_headline_for_stage_champion() -> None:
    """When a bracket stage completes, the headline should name the champion and postseason phase."""
    seed_database()
    db = SessionLocal()
    try:
        tournament, stage, team = _bracket_setup(db)
        headline, highlights = build_tournament_round_headline(
            db,
            tournament,
            stage,
            {"status": "complete"},
        )
        # Plain: headline text should mention Metro Stars and Postseason I
        assert "Metro Stars" in headline
        assert "Postseason I" in headline
        assert highlights[0]["type"] == "bracket_champion"
        assert highlights[0]["team_id"] == team.id
    finally:
        db.close()


def test_build_tournament_finished_headline() -> None:
    """When the whole tournament ends, the finished headline should crown the bracket winner."""
    seed_database()
    db = SessionLocal()
    try:
        tournament, stage, team = _bracket_setup(db)
        headline, highlights = build_tournament_finished_headline(db, tournament)
        assert "Metro Stars" in headline
        assert "Postseason I bracket" in headline
        assert highlights[0]["type"] == "tournament_champion"
        assert highlights[0]["team_id"] == team.id
    finally:
        db.close()


def test_merge_highlights_into_payload() -> None:
    """Highlight lists should merge into API payloads with the headline on top."""
    payload = merge_highlights_into_payload(
        {"message": "ignored"},
        "Champion crowned",
        [{"type": "bracket_champion", "headline": "Champion crowned"}],
    )
    # Plain: the merged payload should expose headline and highlight type
    assert payload["headline"] == "Champion crowned"
    assert payload["highlights"][0]["type"] == "bracket_champion"


def test_build_phase_advance_headline() -> None:
    """Phase-advance messages should pass through as headlines with phase metadata."""
    headline, highlights = build_phase_advance_headline("Moving on.", phase="postseason_i")
    assert headline == "Moving on."
    assert highlights[0]["type"] == "phase_advance"
    assert highlights[0]["detail"] == "postseason_i"
