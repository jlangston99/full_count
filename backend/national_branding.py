"""
FILE GUIDE — national team logo and color sync
==============================================
What this file does:
    Refreshes logo paths and team colors for national team shells by looking up
    matching nation logo files on disk. Keeps the UI consistent when logos are added.

Who calls it:
    Seed/repair routines and nation-related API endpoints after logo assets change.

Key concepts:
    - National team shell: a Team row with no league, named after its country.
    - Logo variants: main, small, insignia, wordmark, alt, throwback, plus home/away tags, in static/logos/nations/.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.logo_utils import clear_logo_caches, resolve_logo_path, resolve_logo_variants
from backend.models import Nation, Team
from backend.team_scope import is_national_team


def refresh_national_team_branding(db: Session, team: Team) -> bool:
    """Re-resolve nation logo assets for an existing national team shell."""
    if not is_national_team(team):
        return False

    nation = db.scalar(select(Nation).where(Nation.name == team.country))
    abbreviation = team.abbreviation or (nation.abbreviation if nation else None)
    logo_path, color_primary, color_secondary = resolve_logo_path("nations", team.name, abbreviation)
    variants = resolve_logo_variants("nations", team.name, abbreviation)
    resolved_main = variants.get("main") or logo_path

    changed = False
    if resolved_main and team.logo_path != resolved_main:
        team.logo_path = resolved_main
        changed = True
    if color_primary and team.color_primary != color_primary:
        team.color_primary = color_primary
        changed = True
    if color_secondary and team.color_secondary != color_secondary:
        team.color_secondary = color_secondary
        changed = True
    return changed


def refresh_all_national_team_branding(db: Session) -> bool:
    """Refresh branding for every national team; clear logo cache first."""
    clear_logo_caches()
    changed = False
    teams = db.scalars(select(Team).where(Team.league_id.is_(None))).all()
    for team in teams:
        if refresh_national_team_branding(db, team):
            changed = True
    return changed
