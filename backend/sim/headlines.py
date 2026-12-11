# =============================================================================
# FILE GUIDE — backend/sim/headlines.py
# =============================================================================
# What this file does:
#   Writes short news-style headlines and "highlight" cards when the season
#   calendar advances — tournament rounds finish, champions are crowned, or
#   the game moves to a new phase (e.g. league → postseason).
#
# In plain English:
#   After simulation steps, the UI shows a headline like "Yankees win
#   Postseason I — League Championship." This file builds those messages
#   and bundles them into the API response payload.
# =============================================================================

from __future__ import annotations

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.models import Team, Tournament, TournamentEntry, TournamentStage


# -----------------------------------------------------------------------------
# Phase display names
# -----------------------------------------------------------------------------

PHASE_LABELS = {
    "offseason": "Offseason",
    "intl_phase_i": "International Phase I",
    "intl_phase_ii": "International Phase II",
    "intl_phase_iii": "International Phase III",
    "preseason_phase_i": "Preseason I",
    "preseason_phase_ii": "Preseason II",
    "preseason_phase_iii": "Preseason III",
    "league": "League",
    "postseason_i": "Postseason I",
    "postseason_ii": "Postseason II",
    "gac": "GAC",
    "playoffs": "Postseason I",
}


# -----------------------------------------------------------------------------
# Internal lookups
# -----------------------------------------------------------------------------


def _team_display(team: Team) -> str:
    """Format a team as 'City Nickname' for headlines."""
    return f"{team.name} {team.nick_name}".strip()


def _phase_label(tournament: Tournament) -> str:
    """Human-readable label for the tournament's calendar phase."""
    return PHASE_LABELS.get(tournament.phase or "", tournament.type or "Tournament")


def _stage_champion(db: Session, stage_id: int) -> Team | None:
    """Return the team marked champion for a completed tournament stage."""
    entry = db.scalar(
        select(TournamentEntry).where(
            and_(TournamentEntry.stage_id == stage_id, TournamentEntry.status == "champion"),
        )
    )
    if entry is None:
        return None
    return db.get(Team, entry.team_id)


def _tournament_champion(db: Session, tournament_id: int) -> Team | None:
    """Return the overall tournament champion from the latest stage."""
    entry = db.scalar(
        select(TournamentEntry)
        .join(TournamentStage, TournamentStage.id == TournamentEntry.stage_id)
        .where(
            and_(
                TournamentStage.tournament_id == tournament_id,
                TournamentEntry.status == "champion",
            )
        )
        .order_by(TournamentStage.stage_number.desc())
    )
    if entry is None:
        return None
    return db.get(Team, entry.team_id)


def _highlight(
    *,
    headline: str,
    highlight_type: str,
    team: Team | None = None,
    tournament: Tournament | None = None,
    stage: TournamentStage | None = None,
    detail: str | None = None,
) -> dict:
    """Build one highlight object for the simulation results feed."""
    item = {
        "type": highlight_type,
        "headline": headline,
        "detail": detail,
    }
    if team is not None:
        item["team_id"] = team.id
        item["team_name"] = _team_display(team)
    if tournament is not None:
        item["tournament_id"] = tournament.id
        item["tournament_name"] = tournament.name
        item["phase"] = tournament.phase
    if stage is not None:
        item["stage_id"] = stage.id
        item["stage_name"] = stage.name
    return item


# -----------------------------------------------------------------------------
# Public headline builders
# -----------------------------------------------------------------------------


def build_tournament_round_headline(
    db: Session,
    tournament: Tournament,
    stage: TournamentStage,
    details: dict,
) -> tuple[str, list[dict]]:
    """Build headline and highlights after simulating a tournament round or stage."""
    highlights: list[dict] = []
    phase_label = _phase_label(tournament)
    stage_status = details.get("status") or stage.status
    round_num = details.get("round")

    if stage_status == "complete":
        champion = _stage_champion(db, stage.id)
        if champion is not None:
            event_name = tournament.name
            if (getattr(tournament, "family_key", None) or "") == "wbl" and int(
                getattr(tournament, "family_tier", 0) or 0
            ) == 1:
                from backend.wbl import FAMILY_NAME

                event_name = FAMILY_NAME
            headline = f"{_team_display(champion)} win {phase_label} — {event_name}"
            highlights.append(
                _highlight(
                    headline=headline,
                    highlight_type="bracket_champion",
                    team=champion,
                    tournament=tournament,
                    stage=stage,
                    detail=f"{stage.name} champion",
                )
            )
            return headline, highlights

        headline = f"{tournament.name}: {stage.name} complete"
        highlights.append(
            _highlight(
                headline=headline,
                highlight_type="stage_complete",
                tournament=tournament,
                stage=stage,
            )
        )
        return headline, highlights

    if details.get("round_complete") and round_num is not None:
        headline = f"{tournament.name}: {phase_label} Round {round_num} complete"
        highlights.append(
            _highlight(
                headline=headline,
                highlight_type="bracket_round",
                tournament=tournament,
                stage=stage,
                detail=f"Round {round_num}",
            )
        )
        return headline, highlights

    headline = f"{tournament.name}: {stage.name} — games simulated"
    return headline, highlights


def build_tournament_finished_headline(db: Session, tournament: Tournament) -> tuple[str, list[dict]]:
    """Build headline when an entire tournament is marked complete."""
    highlights: list[dict] = []
    phase_label = _phase_label(tournament)
    champion = _tournament_champion(db, tournament.id)
    if champion is not None:
        headline = f"{_team_display(champion)} win {phase_label} bracket — {tournament.name}"
        highlights.append(
            _highlight(
                headline=headline,
                highlight_type="tournament_champion",
                team=champion,
                tournament=tournament,
                detail=f"{phase_label} champion",
            )
        )
        return headline, highlights

    headline = f"{tournament.name} complete"
    highlights.append(
        _highlight(
            headline=headline,
            highlight_type="tournament_complete",
            tournament=tournament,
        )
    )
    return headline, highlights


def build_phase_advance_headline(message: str, *, phase: str | None = None) -> tuple[str, list[dict]]:
    """Build headline when the season calendar moves to a new phase."""
    label = PHASE_LABELS.get(phase or "", phase or "Season")
    headline = message or f"{label} phase advanced"
    return headline, [_highlight(headline=headline, highlight_type="phase_advance", detail=phase)]


def merge_highlights_into_payload(payload: dict, headline: str, highlights: list[dict]) -> dict:
    """Attach headline and highlight list to a simulation step response dict."""
    payload = dict(payload)
    payload["headline"] = headline
    if highlights:
        payload["highlights"] = highlights
    return payload
