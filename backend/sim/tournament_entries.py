# =============================================================================
# FILE GUIDE — backend/sim/tournament_entries.py
# =============================================================================
# What this file does:
#   The main router for filling a tournament with teams before play begins.
#   It looks at tournament type and configuration, then delegates to the right
#   specialist (national teams, club playoffs, GAC qualifiers, WBC, etc.).
#
# In plain English:
#   When a tournament is about to start, someone has to decide *which teams
#   are in it*. This file does that once — if entries already exist, it
#   leaves them alone.
# =============================================================================

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Tournament, TournamentEntry
from backend.sim.national_entries import assemble_national_entries
from backend.sim.postseason_entries import assemble_club_entries


def assemble_tournament_entries(db: Session, tournament: Tournament) -> Tournament:
    """Populate tournament entries based on team_source and tournament type.

    Club postseason assembly may refresh an unplayed field (see assemble_club_entries);
    other sources still skip when entries already exist.
    """
    if tournament.team_source == "club" and tournament.entry_config:
        return assemble_club_entries(db, tournament)

    if getattr(tournament, "family_key", None) == "wbl" or getattr(tournament, "type", None) == "wbl":
        from backend.wbl import assemble_wbl_entries

        return assemble_wbl_entries(db, tournament)

    existing = db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)).all()
    if existing:
        return tournament

    from backend.qualifier_targets import spots_targeting_tournament

    inbound = spots_targeting_tournament(db, tournament)
    if (
        tournament.type == "gac"
        or tournament.name == "World Baseball Classic"
        or tournament.abbreviation == "WBC"
        or inbound
    ):
        from backend.sim.tournament_engine import assemble_tournament_from_qualifiers

        return assemble_tournament_from_qualifiers(db, tournament)
    if tournament.team_source == "national":
        assembled = assemble_national_entries(db, tournament)
        if tournament.age_band:
            from backend.sim.youth_tournaments import ensure_youth_rosters

            ensure_youth_rosters(db, assembled)
        return assembled
    return tournament
