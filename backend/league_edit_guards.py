"""
FILE GUIDE — Offseason guards for create↔edit league parity (SIM-23 children)
=============================================================================
What this file does:
    Shared checks for structure/schedule/playoffs edits that may only run during
    the offseason phase, plus a preview of whether the next sim step enters
    offseason (for the first-entry warn + go-back UX).

Who calls it:
    ``backend.updates`` when applying schedule (and future structure/playoff)
    PATCH fields; ``backend.routers.season`` for season-state flags.
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.models import CurrentSeasonState, Tournament
from backend.sim.calendar import LEGACY_PHASE_ALIASES


OFFSEASON_ONLY_DETAIL = (
    "Schedule, structure, and playoff config can only be edited during the offseason. "
    "Advance into offseason to change league schedule settings — mid-season regenerate is not allowed."
)


def normalize_phase(phase: str | None) -> str | None:
    """Map legacy phase aliases to canonical names."""
    if phase is None:
        return None
    return LEGACY_PHASE_ALIASES.get(phase, phase)


def get_current_phase(db: Session) -> str | None:
    """Return the live simulation phase, or None if season state is missing."""
    state = db.get(CurrentSeasonState, 1)
    if state is None:
        return None
    return normalize_phase(state.current_phase)


def is_offseason(db: Session) -> bool:
    """True when the world clock is in the offseason phase."""
    return get_current_phase(db) == "offseason"


def require_offseason(db: Session, *, detail: str | None = None) -> CurrentSeasonState:
    """
    Raise HTTP 400 unless the current phase is offseason.

    Returns the season-state row when allowed so callers can use season/year.
    """
    state = db.get(CurrentSeasonState, 1)
    if state is None:
        raise HTTPException(status_code=400, detail="Current season state is not initialized.")
    if normalize_phase(state.current_phase) != "offseason":
        raise HTTPException(status_code=400, detail=detail or OFFSEASON_ONLY_DETAIL)
    return state


def _incomplete_tournaments_for_phase(db: Session, season: int, phase: str) -> list[Tournament]:
    return list(
        db.scalars(
            select(Tournament)
            .where(
                and_(
                    Tournament.season == season,
                    Tournament.phase == phase,
                    Tournament.status != "complete",
                )
            )
            .order_by(Tournament.id)
        ).all()
    )


def next_event_enters_offseason(db: Session) -> bool:
    """
    True when the next ``advance_next_event`` step would move the clock into offseason.

    Matches calendar behavior: empty postseason_ii / gac, or finishing the last
    incomplete tournament in those phases (no remaining stages), rolls into offseason.
    """
    from backend.models import TournamentStage

    state = db.get(CurrentSeasonState, 1)
    if state is None:
        return False
    phase = normalize_phase(state.current_phase)
    if phase not in {"postseason_ii", "gac"}:
        return False

    incomplete = _incomplete_tournaments_for_phase(db, state.season, phase)
    if not incomplete:
        return True
    if len(incomplete) != 1:
        return False

    tournament = incomplete[0]
    remaining_stage = db.scalar(
        select(TournamentStage.id).where(
            and_(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.status != "complete",
            )
        )
    )
    # Plain: finishing this tournament (no stages left) completes the phase → offseason.
    return remaining_stage is None
