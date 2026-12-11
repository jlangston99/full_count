"""SIM-389: Super Test Phase 3 pro/reg structure lab (flat + imbalances)."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select, text

from backend.database import SessionLocal, engine, init_db
from backend.models import Base, Game, League, LeagueDivision, LeagueSubLeague, RelegationRule, Team
from backend.seed import create_league_world, create_relegation_rules
from backend.seed_data import (
    SUPER_TEST_RELEGATION_RULES,
    TEMPLATE_LEAGUE_SPECS,
    build_super_test_league_specs,
    temporary_seed_profile,
)
from backend.sim.relegation import process_season_end


def _wipe() -> None:
    init_db()
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        Base.metadata.drop_all(bind=conn)
        conn.execute(text("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(bind=engine)
    from backend.database import _ensure_schema_upgrades

    _ensure_schema_upgrades()


def _structure(db, abbr: str) -> tuple[list[str], dict[str, list[str]]]:
    league = db.scalar(select(League).where(League.abbreviation == abbr))
    assert league is not None, abbr
    subs = list(
        db.scalars(select(LeagueSubLeague).where(LeagueSubLeague.league_id == league.id).order_by(LeagueSubLeague.id))
    )
    by_sub: dict[str, list[str]] = {}
    for sub in subs:
        divs = list(
            db.scalars(
                select(LeagueDivision)
                .where(LeagueDivision.subleague_id == sub.id)
                .order_by(LeagueDivision.id)
            )
        )
        by_sub[sub.name] = [row.name for row in divs]
    return [sub.name for sub in subs], by_sub


def _seed_ladder(db, *, season: int, league_id: int, teams: list[Team]) -> list[Team]:
    ranked = sorted(teams, key=lambda row: row.id)
    for index, better in enumerate(ranked):
        for worse in ranked[index + 1 :]:
            db.add(
                Game(
                    season=season,
                    date=date(season, 6, 1),
                    home_team_id=better.id,
                    away_team_id=worse.id,
                    home_score=5,
                    away_score=1,
                    status="final",
                    league_id=league_id,
                    game_type="regular",
                )
            )
    return ranked


def test_super_test_specs_cover_structure_matrix() -> None:
    specs = build_super_test_league_specs()
    by_abbr = {row["abbreviation"]: row for row in specs}
    assert len(TEMPLATE_LEAGUE_SPECS) == 8
    assert set(by_abbr) >= {"PBL", "TAL", "ESL", "ABC", "BFA", "NABL", "CCAA", "LSAB", "NORD", "NORD2", "ESL2", "NABL2", "LSAB2"}

    nord = by_abbr["NORD"]
    assert list(nord["subleagues"].keys()) == ["NORD"]
    assert nord["subleagues"]["NORD"] == ["NORD"]
    assert len(nord["teams"]) == 8

    esl = by_abbr["ESL"]
    esl2 = by_abbr["ESL2"]
    assert len(esl["subleagues"]["ESL"]) == 2
    assert len(esl2["subleagues"]["ESL2"]) == 3

    nabl = by_abbr["NABL"]
    nabl2 = by_abbr["NABL2"]
    assert set(nabl["subleagues"]) == {"East", "West"}
    assert list(nabl2["subleagues"].keys()) == ["NABL2"]
    assert len(nabl2["subleagues"]["NABL2"]) == 2

    lsab = by_abbr["LSAB"]
    lsab2 = by_abbr["LSAB2"]
    assert len(lsab["subleagues"]["LSAB"]) == 2
    assert len(lsab2["subleagues"]["LSAB2"]) == 2

    assert SUPER_TEST_RELEGATION_RULES
    pairs = {(row["from_league"], row["to_league"], row["rule_type"]) for row in SUPER_TEST_RELEGATION_RULES}
    assert ("NORD", "NORD2", "bottom_n") in pairs
    assert ("NORD2", "NORD", "top_n") in pairs
    assert ("ESL", "ESL2", "bottom_n") in pairs
    assert ("NABL", "NABL2", "bottom_n") in pairs
    assert ("LSAB", "LSAB2", "bottom_n") in pairs


def test_super_test_seed_builds_ladders_and_moves_flat_pair() -> None:
    _wipe()
    with temporary_seed_profile("super-test"):
        with SessionLocal() as db:
            lookup = create_league_world(db)
            create_relegation_rules(db, lookup)
            db.commit()

            assert set(lookup) >= {"NORD", "NORD2", "ESL", "ESL2", "NABL", "NABL2", "LSAB", "LSAB2"}

            nord_subs, nord_divs = _structure(db, "NORD")
            nord2_subs, nord2_divs = _structure(db, "NORD2")
            assert nord_subs == ["NORD"] and nord_divs == {"NORD": ["NORD"]}
            assert nord2_subs == ["NORD2"] and nord2_divs == {"NORD2": ["NORD2"]}

            esl_subs, esl_divs = _structure(db, "ESL")
            esl2_subs, esl2_divs = _structure(db, "ESL2")
            assert len(esl_divs[esl_subs[0]]) == 2
            assert len(esl2_divs[esl2_subs[0]]) == 3

            nabl_subs, _ = _structure(db, "NABL")
            nabl2_subs, nabl2_divs = _structure(db, "NABL2")
            assert set(nabl_subs) == {"East", "West"}
            assert nabl2_subs == ["NABL2"] and len(nabl2_divs["NABL2"]) == 2

            rules = db.scalars(select(RelegationRule)).all()
            assert len(rules) >= len(SUPER_TEST_RELEGATION_RULES)
            assert any(rule.rule_type == "wildcard" for rule in rules)

            nord = lookup["NORD"]["league"]
            nord2 = lookup["NORD2"]["league"]
            ranked_nord = _seed_ladder(db, season=2000, league_id=nord.id, teams=lookup["NORD"]["teams"])
            ranked_nord2 = _seed_ladder(db, season=2000, league_id=nord2.id, teams=lookup["NORD2"]["teams"])
            db.flush()

            result = process_season_end(2000, db)
            db.commit()

            worst_nord = ranked_nord[-1]
            best_nord2 = ranked_nord2[0]
            db.refresh(worst_nord)
            db.refresh(best_nord2)
            assert any(move["movement"] == "relegated" for move in result["applied_moves"])
            assert any(move["movement"] == "promoted" for move in result["applied_moves"])
            assert worst_nord.league_id == nord2.id
            assert best_nord2.league_id == nord.id
            assert worst_nord.division_id is not None
            assert best_nord2.division_id is not None
