"""SIM-449: backfill empty tournament abbreviations from name/logo."""

from backend.creation import (
    abbreviation_from_tournament_logo_path,
    repair_missing_tournament_abbreviations,
    suggested_tournament_abbreviation,
)
from backend.database import SessionLocal
from backend.models import Tournament


def test_abbreviation_from_logo_filename() -> None:
    assert (
        abbreviation_from_tournament_logo_path(
            "/static/logos/tournaments/world_cup_wc_8e2c70_000000.png"
        )
        == "WC"
    )
    assert (
        abbreviation_from_tournament_logo_path(
            "/static/logos/tournaments/Olympics_OLY_0081c8_fcb131.png"
        )
        == "OLY"
    )


def test_repair_fills_empty_abbreviations() -> None:
    db = SessionLocal()
    try:
        wc = Tournament(
            name="World Cup",
            abbreviation=None,
            type="international",
            team_source="national",
            season=2095,
            phase="intl_phase_ii",
            status="upcoming",
            logo_path="/static/logos/tournaments/world_cup_wc_8e2c70_000000.png",
        )
        olympics = Tournament(
            name="Olympics",
            abbreviation="",
            type="international",
            team_source="national",
            season=2096,
            phase="intl_phase_ii",
            status="upcoming",
            logo_path="/static/logos/tournaments/Olympics_OLY_0081c8.png",
        )
        keep = Tournament(
            name="Custom Cup",
            abbreviation="KEEP",
            type="international",
            team_source="national",
            season=2097,
            phase="intl_phase_ii",
            status="upcoming",
        )
        db.add_all([wc, olympics, keep])
        db.flush()

        assert suggested_tournament_abbreviation(wc) == "WC"
        assert repair_missing_tournament_abbreviations(db) is True
        assert wc.abbreviation == "WC"
        assert olympics.abbreviation == "OLY"
        assert keep.abbreviation == "KEEP"
        assert repair_missing_tournament_abbreviations(db) is False
    finally:
        db.rollback()
        db.close()
