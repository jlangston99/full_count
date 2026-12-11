"""SIM-350: U18→WWF and WBL-*→XII-* abbreviations plus calendar order."""

from sqlalchemy import select

from backend.creation import repair_u18_abbreviation_to_wwf
from backend.database import SessionLocal
from backend.models import BerthRecipe, QualifierSpot, SeasonSchedule, Tournament
from backend.sim.season_schedule import (
    KIND_GAC,
    KIND_LEAGUE,
    KIND_PLAYOFFS,
    KIND_TOURNAMENT,
    repair_wwf_league_playoff_gac_order,
    schedule_rows,
)
from backend.wbl import (
    conference_abbreviation,
    legacy_conference_abbreviation,
    repair_wbl_abbreviations_to_xii,
    series_key_for_tier,
)


def test_conference_abbreviation_is_xii() -> None:
    assert conference_abbreviation(1) == "XII-I"
    assert conference_abbreviation(2) == "XII-II"
    assert conference_abbreviation(13) == "XII-XIII"
    assert series_key_for_tier(1) == "abbr:xii-i"
    assert legacy_conference_abbreviation(1) == "WBL-I"


def test_repair_rewrites_wbl_abbr_and_series_keys() -> None:
    db = SessionLocal()
    try:
        season = 2099
        t1 = Tournament(
            name="Big XII Tables I",
            abbreviation="WBL-I",
            type="wbl",
            team_source="national",
            season=season,
            phase="intl_phase_i",
            status="upcoming",
            family_key="wbl",
            family_tier=1,
        )
        t2 = Tournament(
            name="Big XII Tables II",
            abbreviation="WBL-II",
            type="wbl",
            team_source="national",
            season=season,
            phase="intl_phase_i",
            status="upcoming",
            family_key="wbl",
            family_tier=2,
        )
        db.add_all([t1, t2])
        db.flush()
        spot = QualifierSpot(
            target_season=season,
            source_tournament_id=t1.id,
            qualifier_type="finish_band",
            spots=4,
            target_series_key="abbr:wbl-ii",
            status="pending",
        )
        recipe = BerthRecipe(
            source_tournament_id=t1.id,
            kind="finish_band",
            spots=4,
            target_series_key="abbr:wbl-i",
        )
        db.add_all([spot, recipe])
        db.flush()

        assert repair_wbl_abbreviations_to_xii(db) is True
        assert t1.abbreviation == "XII-I"
        assert t2.abbreviation == "XII-II"
        assert spot.target_series_key == "abbr:xii-ii"
        assert recipe.target_series_key == "abbr:xii-i"
        assert repair_wbl_abbreviations_to_xii(db) is False
    finally:
        db.rollback()
        db.close()


def test_repair_u18_to_wwf() -> None:
    db = SessionLocal()
    try:
        youth = Tournament(
            name="WorldWide Fight",
            abbreviation="U18",
            type="international",
            team_source="national",
            season=2098,
            phase="preseason_phase_iii",
            status="upcoming",
            age_band="u18",
        )
        gac = Tournament(
            name="Global Assembly of Champions",
            abbreviation="U18",
            type="gac",
            team_source="club",
            season=2098,
            phase="postseason_ii",
            status="upcoming",
        )
        db.add_all([youth, gac])
        db.flush()
        spot = QualifierSpot(
            target_season=2098,
            source_tournament_id=youth.id,
            qualifier_type="tournament_winner",
            spots=1,
            target_series_key="abbr:u18",
            status="pending",
        )
        db.add(spot)
        db.flush()

        assert repair_u18_abbreviation_to_wwf(db) is True
        assert youth.abbreviation == "WWF"
        assert gac.abbreviation == "U18"  # owned by repair_gac_abbreviation
        assert spot.target_series_key == "abbr:wwf"
    finally:
        db.rollback()
        db.close()


def test_repair_wwf_before_league_playoffs_gac() -> None:
    db = SessionLocal()
    try:
        season = 2097
        wwf = Tournament(
            name="WorldWide Fight",
            abbreviation="WWF",
            type="international",
            team_source="national",
            season=season,
            phase="preseason_phase_iii",
            status="upcoming",
            age_band="u18",
        )
        db.add(wwf)
        db.flush()
        # Intentionally wrong: League before WWF, GAC before Playoffs.
        rows = [
            SeasonSchedule(season=season, schedule_index=0, kind="offseason", status="pending"),
            SeasonSchedule(season=season, schedule_index=1, kind=KIND_LEAGUE, status="pending"),
            SeasonSchedule(
                season=season,
                schedule_index=2,
                kind=KIND_TOURNAMENT,
                tournament_id=wwf.id,
                status="pending",
            ),
            SeasonSchedule(season=season, schedule_index=3, kind=KIND_GAC, status="pending"),
            SeasonSchedule(season=season, schedule_index=4, kind=KIND_PLAYOFFS, status="pending"),
        ]
        db.add_all(rows)
        db.flush()

        assert repair_wwf_league_playoff_gac_order(db) is True
        ordered = schedule_rows(db, season)
        kinds = [row.kind for row in ordered]
        wwf_at = next(i for i, row in enumerate(ordered) if row.tournament_id == wwf.id)
        league_at = kinds.index(KIND_LEAGUE)
        playoffs_at = kinds.index(KIND_PLAYOFFS)
        gac_at = kinds.index(KIND_GAC)
        assert wwf_at < league_at < playoffs_at < gac_at
        assert repair_wwf_league_playoff_gac_order(db) is False
    finally:
        db.rollback()
        db.close()
