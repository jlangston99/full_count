"""SIM-390: Super Test pro/reg playoff scenario matrix (seed-level)."""

from __future__ import annotations

from sqlalchemy import select

from backend.berth_recipes import league_table_gac_spots
from backend.models import League, Tournament, TournamentAdvancementRule, TournamentStage
from backend.seed import reset_database
from backend.seed_data import (
    TEMPLATE_LEAGUE_SPECS,
    TEMPLATE_TOURNAMENT_SPECS,
    build_super_test_tournament_specs,
)
from backend.database import SessionLocal


def test_eight_league_playoffs_unchanged_by_super_test_matrix() -> None:
    """full / eight-league profile keeps the original 8× div+WC playoffs."""
    playoffs = [
        spec
        for spec in TEMPLATE_TOURNAMENT_SPECS
        if spec.get("type") == "postseason_i" and spec.get("league_abbreviation")
    ]
    assert len(playoffs) == 8
    assert {spec["league_abbreviation"] for spec in playoffs} == {
        lg["abbreviation"] for lg in TEMPLATE_LEAGUE_SPECS
    }
    tal = next(spec for spec in playoffs if spec["league_abbreviation"] == "TAL")
    assert any(
        rule.get("scope") == "division" for rule in (tal.get("entry_config") or {}).get("rules") or []
    )


def test_super_test_playoff_spec_matrix_shapes() -> None:
    """Authored Super Test tournament specs cover P-01…P-06 / P-08 across tiers."""
    specs = build_super_test_tournament_specs()
    by_league = {
        spec["league_abbreviation"]: spec
        for spec in specs
        if spec.get("type") == "postseason_i" and spec.get("league_abbreviation")
    }

    assert "LSAB" not in by_league  # P-06: no playoffs

    tal_rules = by_league["TAL"]["entry_config"]["rules"]
    assert len(tal_rules) == 1
    assert tal_rules[0]["scope"] == "league"
    assert tal_rules[0]["selection"] == "top_n"
    assert tal_rules[0]["spots"] == 4

    nabl = by_league["NABL"]
    assert len(nabl["stages"]) == 2
    assert nabl["stages"][0]["name"] == "Subleague Playoffs"
    assert nabl["stages"][0]["config"].get("independent_bracket_count") == 2
    assert nabl["stages"][1]["name"] == "Final 2"
    seeding = nabl["entry_config"]["seeding"]
    assert seeding.get("group_by_subleague") is True

    esl_cfg = by_league["ESL"]["stages"][0]["config"]
    assert esl_cfg.get("encourage_divisional_matchups") is True
    assert not esl_cfg.get("avoid_divisional_matchups")

    pbl_cfg = by_league["PBL"]["stages"][0]["config"]
    assert pbl_cfg.get("avoid_divisional_matchups") is True

    # Lower-tier shapes present without GAC berths (Phase 5 expands).
    assert by_league["NORD2"]["gac_qualifiers"] == []
    assert by_league["ESL2"]["gac_qualifiers"] == []
    assert by_league["LSAB2"]["stages"][0]["config"].get("encourage_divisional_matchups") is True


def test_super_test_seed_playoffs_and_lsab_table_berths() -> None:
    """Seeded Super Test world: diversified playoffs + LSAB table GAC path."""
    reset_database(seed_profile="super-test")
    db = SessionLocal()
    try:
        leagues = {lg.abbreviation: lg for lg in db.scalars(select(League)).all()}
        assert "LSAB" in leagues
        assert "NABL" in leagues
        assert "NORD2" in leagues
        assert "LSAB2" in leagues

        playoffs = list(
            db.scalars(
                select(Tournament).where(
                    Tournament.type == "postseason_i",
                    Tournament.is_recurring.is_(True),
                )
            ).all()
        )
        by_league_id = {t.league_id: t for t in playoffs if t.league_id is not None}
        assert leagues["LSAB"].id not in by_league_id

        tal = by_league_id[leagues["TAL"].id]
        rules = (tal.entry_config or {}).get("rules") or []
        assert rules and rules[0].get("selection") == "top_n" and rules[0].get("scope") == "league"

        nabl = by_league_id[leagues["NABL"].id]
        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == nabl.id)
                .order_by(TournamentStage.stage_number.asc())
            ).all()
        )
        assert len(stages) == 2
        assert stages[0].name == "Subleague Playoffs"
        assert (stages[0].config or {}).get("independent_bracket_count") == 2
        adv = list(
            db.scalars(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == stages[0].id
                )
            ).all()
        )
        assert len(adv) == 1
        assert adv[0].to_stage_id == stages[1].id
        assert adv[0].qualifier_type == "winner"

        table_spots = league_table_gac_spots(db, leagues["LSAB"].id)
        assert table_spots
        assert int(table_spots[0].spots or 0) == 2
    finally:
        db.close()


def test_eight_league_seed_still_has_lsab_playoffs() -> None:
    """Regression: eight-league / full still crowns LSAB via playoffs, no table berth."""
    reset_database(seed_profile="full")
    db = SessionLocal()
    try:
        lsab = db.scalar(select(League).where(League.abbreviation == "LSAB"))
        assert lsab is not None
        playoff = db.scalar(
            select(Tournament).where(
                Tournament.league_id == lsab.id,
                Tournament.type == "postseason_i",
            )
        )
        assert playoff is not None
        assert not league_table_gac_spots(db, lsab.id)
        assert len(list(db.scalars(select(League)).all())) == 8
    finally:
        db.close()
