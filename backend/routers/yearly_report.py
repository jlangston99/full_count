"""
FILE GUIDE — yearly report API (SIM-342)
========================================
GET /api/yearly-report/seasons
GET /api/yearly-report/season/{year}
GET /api/yearly-report/{year}                    (alias)
GET /api/yearly-report/season/{year}/csv/nations
GET /api/yearly-report/season/{year}/csv/clubs
GET /api/yearly-report/{year}/csv/nations        (alias)
GET /api/yearly-report/{year}/csv/clubs          (alias)

Serves the season-end yearly report and CSV appendix exports.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.yearly_report import (
    clubs_csv_text,
    get_yearly_report,
    list_yearly_report_seasons,
    nations_csv_text,
)

router = APIRouter(prefix="/api/yearly-report", tags=["yearly-report"])


def _require_report(db: Session, year: int) -> dict:
    payload = get_yearly_report(db, year, backfill=True)
    if payload is None:
        raise HTTPException(status_code=404, detail="Yearly report not available for this season.")
    return payload


@router.get("/seasons")
def get_yearly_report_seasons(db: Session = Depends(get_db)) -> dict:
    """List seasons that have a stored yearly report, newest first."""
    return {"seasons": list_yearly_report_seasons(db)}


@router.get("/season/{year}")
@router.get("/{year}")
def get_yearly_report_for_season(year: int, db: Session = Depends(get_db)) -> dict:
    """Return the yearly report for one completed world season."""
    return _require_report(db, year)


@router.get("/season/{year}/csv/nations")
@router.get("/{year}/csv/nations")
def get_nations_csv(year: int, db: Session = Depends(get_db)) -> Response:
    """CSV export of nation history codes for the yearly report appendix."""
    payload = _require_report(db, year)
    body = nations_csv_text(payload)
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="yearly-report-{year}-nations.csv"'},
    )


@router.get("/season/{year}/csv/clubs")
@router.get("/{year}/csv/clubs")
def get_clubs_csv(year: int, db: Session = Depends(get_db)) -> Response:
    """CSV export of club history codes (with division colors) for the appendix."""
    payload = _require_report(db, year)
    body = clubs_csv_text(payload)
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="yearly-report-{year}-clubs.csv"'},
    )
