"""SIM-392: Super Test international tournament types and stages matrix."""

from __future__ import annotations

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import QualifierSpot, Tournament, TournamentStage
from backend.seed import reset_database
from backend.seed_data import (
    TEMPLATE_TOURNAMENT_SPECS,
    build_super_test_tournament_specs,
    olympics_spec,
    u21_world_cup_spec,
    worldwide_fight_spec,
)


BASELINE_INTL_ABBRS = {
    "EURO",
    "AFRC",
    "WAC",
    "AMRC",
    "PIL",
    "BT",
    "MAC",
    "USAP",
    "WBC",
}


def test_eight_league_intl_unchanged_without_olympics_or_youth() -> None:
    """full / eight-league TEMPLATE keeps baseline cups/WBC only (no OLY/WWF/U21)."""
    intl = [
        spec
        for spec in TEMPLATE_TOURNAMENT_SPECS
        if spec.get("type") == "international" and not spec.get("league_abbreviation")
    ]
    abbrs = {spec["abbreviation"] for spec in intl}
    assert BASELINE_INTL_ABBRS <= abbrs
    assert "OLY" not in abbrs
    assert "WWF" not in abbrs
    assert "U21" not in abbrs
    assert not any(spec.get("age_band") for spec in intl)


def test_super_test_intl_spec_matrix_shapes() -> None:
    """Super Test adds Olympics + U18/U21 while keeping baseline regionals/WBC."""
    specs = build_super_test_tournament_specs()
    by_abbr = {
        spec["abbreviation"]: spec
        for spec in specs
        if spec.get("type") == "international"
    }
    assert BASELINE_INTL_ABBRS <= set(by_abbr)

    oly = by_abbr["OLY"]
    assert oly == olympics_spec()
    assert oly["phase"] == "intl_phase_i"
    assert oly["recurrence_years"] == 4
    assert oly["entry_config"]["source"] == "all_nations"
    assert oly["stages"][0]["format"] == "single_elim"

    wwf = by_abbr["WWF"]
    assert wwf["age_band"] == "u18"
    assert wwf["recurrence_years"] == 2
    assert len(wwf["stages"]) == 2
    assert wwf["stages"][0]["format"] == "pool_play"
    assert wwf["stages"][1]["format"] == "single_elim"
    assert worldwide_fight_spec()["abbreviation"] == "WWF"

    u21 = by_abbr["U21"]
    assert u21["age_band"] == "u21"
    assert u21["recurrence_years"] == 2
    assert u21["stages"][0]["format"] == "pool_play"
    assert u21["stages"][1]["format"] == "best_of_series"
    assert u21_world_cup_spec()["abbreviation"] == "U21"

    euro = by_abbr["EURO"]
    assert len(euro["stages"]) == 3  # pool → play-in → DE
    mac = by_abbr["MAC"]
    assert len(mac["stages"]) >= 2  # multi-pool → bracket
    assert by_abbr["WBC"]["recurrence_years"] == 4


def test_super_test_seed_intl_olympics_youth_and_wbc_paths() -> None:
    """Seeded Super Test world authors Phase 6 intl rows; WBC still fed by regionals."""
    reset_database(seed_profile="super-test")
    db = SessionLocal()
    try:
        intl = list(
            db.scalars(
                select(Tournament).where(
                    Tournament.type == "international",
                    Tournament.is_recurring.is_(True),
                )
            ).all()
        )
        by_abbr = {t.abbreviation: t for t in intl}

        for abbr in BASELINE_INTL_ABBRS:
            assert abbr in by_abbr, f"missing baseline {abbr}"

        oly = by_abbr["OLY"]
        assert oly.team_source == "national"
        assert oly.phase == "intl_phase_i"
        assert oly.recurrence_years == 4
        assert oly.prestige == 10

        wwf = by_abbr["WWF"]
        assert wwf.age_band == "u18"
        assert wwf.age_year == 18
        assert wwf.recurrence_years == 2
        wwf_stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == wwf.id)
                .order_by(TournamentStage.stage_number)
            ).all()
        )
        assert [s.format for s in wwf_stages] == ["pool_play", "single_elim"]

        u21 = by_abbr["U21"]
        assert u21.age_band == "u21"
        assert u21.age_year == 21
        u21_stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == u21.id)
                .order_by(TournamentStage.stage_number)
            ).all()
        )
        assert [s.format for s in u21_stages] == ["pool_play", "best_of_series"]

        wbc = by_abbr["WBC"]
        feeder_spots = list(
            db.scalars(
                select(QualifierSpot).where(QualifierSpot.target_tournament_id == wbc.id)
            ).all()
        )
        assert feeder_spots, "WBC should receive regional winner berths"
        assert any(spot.qualifier_type == "tournament_winner" for spot in feeder_spots)
    finally:
        db.close()
