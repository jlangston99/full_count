"""
FILE GUIDE — Geography catalog (cities for authoring)
=====================================================

API area: Searchable city lists from geography.xml for Create League / Entity Edit.

Example URLs:
  GET /api/geography/cities
  GET /api/geography/cities?country=Mexico
  GET /api/geography/cities?q=tok&limit=80

Who calls it:
  - CreateLeague.jsx and EntityEdit.jsx city searchable selects.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import Nation
from backend.team_location import list_geography_cities

router = APIRouter(prefix="/api/geography", tags=["geography"])


def _nation_abbreviations(db: Session) -> dict[str, str]:
    return {
        nation.name: (nation.abbreviation or "").strip()
        for nation in db.scalars(select(Nation)).all()
        if nation.name
    }


@router.get("/cities")
def get_cities(
    country: str | None = Query(default=None, description="Limit to one nation (catalog name or alias)"),
    q: str | None = Query(default=None, description="Case-insensitive substring filter"),
    limit: int = Query(default=100, ge=1, le=2000),
    db: Session = Depends(get_db),
) -> list[dict[str, str]]:
    """Return geography cities with country + abbreviation for typeahead selects."""
    cleaned_country = country.strip() if country else None
    cleaned_query = q.strip() if q else None

    # Avoid dumping the full ~85k city catalog without a country or search term.
    if not cleaned_country and not cleaned_query:
        return []

    # Global search needs a short query so the response stays bounded.
    if not cleaned_country and cleaned_query and len(cleaned_query) < 2:
        return []

    return list_geography_cities(
        country=cleaned_country,
        query=cleaned_query,
        limit=None if cleaned_country and not cleaned_query else limit,
        country_abbreviations=_nation_abbreviations(db),
    )
