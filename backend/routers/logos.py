"""
FILE GUIDE — Missing logo asset audit
=====================================

API area: Which leagues, teams, nations, and tournaments lack image files on disk.

Example URLs:
  GET /api/logos/missing   — count + list of entities with no logo variants
  GET /api/logos/resolve   — suggest logo path + colors for create forms

Who calls it:
  - LogoMissingBanner.jsx — yellow banner at top of app listing entities that
    need PNG files under `static/logos/{folder}/`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.logo_utils import logo_fully_missing, resolve_logo_path, resolve_logo_variants
from backend.models import League, Nation, Team, Tournament
from backend.serializers import _host_league_for_tournament
from backend.test_artifacts import is_test_tournament
from backend.team_scope import is_national_team
from backend.wbl import FAMILY_LOGO_ABBR, FAMILY_LOGO_NAME, uses_family_logo


router = APIRouter(prefix="/api/logos", tags=["logos"])

VALID_LOGO_FOLDERS = frozenset({"leagues", "teams", "tournaments", "nations", "ballparks"})


def _missing_entry(*, entity_type: str, entity_id: int, name: str, folder: str, nick: str | None) -> dict:
    return {
        "entity_type": entity_type,
        "entity_id": entity_id,
        "name": name,
        "folder": folder,
        "expected_path": f"static/logos/{folder}/",
    }


# =============================================================================
# Logo resolve (create-form autofill)
# =============================================================================


def _empty_logo_resolve() -> dict:
    return {
        "logo_path": None,
        "color_primary": None,
        "color_secondary": None,
        "variants": None,
    }


@router.get("/resolve")
def resolve_logo_for_form(
    folder: str = Query(..., description="leagues | teams | tournaments | nations"),
    name: str = Query("", description="Entity display name"),
    nick: str | None = Query(None, description="Team nickname for folder=teams"),
    abbreviation: str | None = Query(None, description="Abbreviation for leagues/tournaments/nations"),
) -> dict:
    """
    Suggest a logo path (and brand colors) for create forms when a disk match exists.

    Reuses resolve_logo_path / resolve_logo_variants. Skips lookup when the name is
    shorter than three characters and no nick/abbreviation is provided.
    """
    normalized_folder = folder.strip().lower()
    if normalized_folder not in VALID_LOGO_FOLDERS:
        raise HTTPException(status_code=400, detail=f"Invalid folder: {folder}")

    trimmed_name = name.strip()
    nick_name = (nick or abbreviation or "").strip() or None
    if len(trimmed_name) < 3 and not nick_name:
        return _empty_logo_resolve()

    logo_path, primary, secondary = resolve_logo_path(normalized_folder, trimmed_name, nick_name)
    if not logo_path:
        return _empty_logo_resolve()

    variants = resolve_logo_variants(normalized_folder, trimmed_name, nick_name)
    return {
        "logo_path": logo_path,
        "color_primary": primary,
        "color_secondary": secondary,
        "variants": variants or None,
    }


# =============================================================================
# Missing logo inventory
# =============================================================================


@router.get("/missing")
def list_missing_logos(db: Session = Depends(get_db)) -> dict:
    """
    Report entities with zero logo variant files on disk (main, small, insig, wordmark, alt, throwback, home, away).

    The banner shows a count and the first few names; each item tells the user
    which folder to drop PNGs into (leagues/, teams/, nations/, tournaments/).
    """
    missing: list[dict] = []

    for league in db.scalars(select(League).order_by(League.name)).all():
        if logo_fully_missing("leagues", league.name, league.abbreviation):
            missing.append(
                _missing_entry(
                    entity_type="league",
                    entity_id=league.id,
                    name=league.name,
                    folder="leagues",
                    nick=league.abbreviation,
                )
            )

    for team in db.scalars(select(Team).order_by(Team.name)).all():
        if is_national_team(team):
            folder = "nations"
            nick = team.abbreviation
        else:
            folder = "teams"
            nick = team.nick_name
        if logo_fully_missing(folder, team.name, nick):
            missing.append(
                _missing_entry(
                    entity_type="national_team" if folder == "nations" else "team",
                    entity_id=team.id,
                    name=team.name if folder == "nations" else f"{team.name} {team.nick_name}".strip(),
                    folder=folder,
                    nick=nick,
                )
            )

    for nation in db.scalars(select(Nation).order_by(Nation.name)).all():
        if logo_fully_missing("nations", nation.name, nation.abbreviation):
            missing.append(
                _missing_entry(
                    entity_type="nation",
                    entity_id=nation.id,
                    name=nation.name,
                    folder="nations",
                    nick=nation.abbreviation,
                )
            )

    for tournament in db.scalars(select(Tournament).order_by(Tournament.name, Tournament.season)).all():
        if is_test_tournament(tournament):
            continue
        if not tournament.logo_path and _host_league_for_tournament(tournament, db) is not None:
            continue
        abbreviation = tournament.abbreviation or (
            "WBC" if tournament.name == "World Baseball Classic" else None
        )
        missing_logo = logo_fully_missing("tournaments", tournament.name, abbreviation)
        if missing_logo and uses_family_logo(tournament):
            missing_logo = logo_fully_missing("tournaments", FAMILY_LOGO_NAME, FAMILY_LOGO_ABBR)
        if missing_logo:
            missing.append(
                _missing_entry(
                    entity_type="tournament",
                    entity_id=tournament.id,
                    name=f"{tournament.name} ({tournament.season})",
                    folder="tournaments",
                    nick=abbreviation,
                )
            )

    deduped: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in missing:
        key = (item["folder"], item["name"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)

    # Plain: { count, items[] } — each item has entity_type, name, expected_path.
    return {"count": len(deduped), "items": deduped}
