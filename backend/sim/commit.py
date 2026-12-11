# =============================================================================
# FILE GUIDE — backend/sim/commit.py
# =============================================================================
# What this file does:
#   Saves simulation work to the database permanently. While games and seasons
#   run in memory, nothing is final until this "commit" step runs.
#
# In plain English:
#   Think of it as clicking "Save" after simulating. Optional maintenance can
#   rebuild team records or repair stuck brackets; the default path just commits.
#
# When it runs:
#   Typically called after a batch of simulation steps when the user or API
#   wants changes persisted.
# =============================================================================

from __future__ import annotations

from sqlalchemy.orm import Session


def commit_simulation(
    db: Session,
    *,
    recalculate_records: bool = False,
    repair_brackets: bool = False,
) -> None:
    """
    Persist simulation results.

    By default only commits the current session. Full record rebuilds and
    world-wide bracket repair are opt-in maintenance operations — they used to
    run on every sim step and scaled poorly with season history.
    """
    if recalculate_records:
        from backend.team_records import recalculate_team_records_from_games

        recalculate_team_records_from_games(db)

    if repair_brackets:
        from backend.sim.tournament_engine import repair_stuck_bracket_stages

        repair_stuck_bracket_stages(db)

    db.commit()

    # Tournament detail payloads go stale when scores / stage status change.
    from backend.tournament_detail_cache import clear_tournament_detail_cache

    clear_tournament_detail_cache()

    # Year-end overwrite quicksave (requested by calendar after season rollover).
    from backend.world_io import flush_year_end_quicksave_if_pending

    flush_year_end_quicksave_if_pending()
