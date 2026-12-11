"""SIM-366: disabled National-team Elo recipes must not grant rungs or Elo reasons."""

from __future__ import annotations

from backend.bq_auto_adjust import (
    NationLadderFacts,
    collect_nation_ladder,
    eligible_level_from_facts,
    ladder_field_rows,
    milestone_reasons,
    run_bq_auto_adjust,
    update_bq_ladder,
)
from backend.database import SessionLocal
from backend.models import NationRating, WorldMeta
from tests._custom_ladder_fixture import author_custom_ladder, canonical_custom_rows
from tests.test_sim292_bq_ladder_v2 import _club, _league, _nation, _reset_db

_ELO_IDS = [str(row["id"]) for row in canonical_custom_rows() if row.get("kind") == "elo"]


def _disable_all_elo(db) -> None:
    if not _ELO_IDS:
        return
    update_bq_ladder(db, {key: {"enabled": False} for key in _ELO_IDS})


def test_disabled_elo_recipes_do_not_grant_rung_or_reason() -> None:
    rows = canonical_custom_rows()
    high_elo = NationLadderFacts(nt_elo=1950, nt_elo_games=12, nt_elo_level=4)
    assert eligible_level_from_facts(high_elo, rows=rows) == 4
    assert any(row["key"] == "national_team_elo" for row in milestone_reasons(high_elo, rows))
    turned_off = [
        {**row, "enabled": False} if row["id"] in _ELO_IDS else row for row in rows
    ]
    assert eligible_level_from_facts(high_elo, rows=turned_off) == 0
    assert milestone_reasons(high_elo, turned_off) == []

    with_league = NationLadderFacts(
        nt_elo=1950,
        nt_elo_games=12,
        nt_elo_level=4,
        has_domestic_league=True,
    )
    reasons = milestone_reasons(with_league, turned_off)
    assert [row["key"] for row in reasons] == ["professional_league"]
    assert eligible_level_from_facts(with_league, rows=turned_off) == 4


def test_offseason_report_skips_elo_when_recipes_unchecked() -> None:
    _reset_db(author_ladder=False)
    with SessionLocal() as db:
        author_custom_ladder(db)
        nation = _nation(db, name="Elo Land", abbreviation="ELO", baseball_quality=0)
        # Region must match the nation name for the found-league milestone.
        league = _league(db, name="Elo League", region="Elo Land", abbr="ELL")
        _club(db, name="Elo Club", country="Elo Land", league_id=league.id, abbr="ELC")
        db.add(NationRating(nation_id=nation.id, rating=1900, games_played=20, legacy_points=0))
        _disable_all_elo(db)
        meta = db.get(WorldMeta, 1)
        rows = ladder_field_rows(meta.bq_ladder)
        assert all(row["enabled"] is False for row in rows if row["key"] in _ELO_IDS)
        db.commit()

        preview = run_bq_auto_adjust(db, as_of_season=2005, dry_run=True)
        db.commit()
        db.refresh(nation)
        assert nation.baseball_quality == 0
        changed = next(row for row in preview["changed"] if row["name"] == "Elo Land")
        # Found-league / clubs still raise BQ; Elo must not be credited.
        assert changed["eligible"] == 4
        assert all(reason["key"] != "national_team_elo" for reason in changed["reasons"])
        assert any(reason["key"] == "professional_league" for reason in changed["reasons"])
        # The founding recipe keeps its supporting club count.
        assert any(reason["key"] == "clubs" for reason in changed["reasons"])

        # Elo-only nation: no other milestones → no Elo-driven climb.
        lone = _nation(db, name="Lone Elo", abbreviation="LON", baseball_quality=0)
        db.add(NationRating(nation_id=lone.id, rating=2100, games_played=40, legacy_points=0))
        db.commit()
        quiet = run_bq_auto_adjust(db, as_of_season=2005, dry_run=True)
        assert all(row["name"] != "Lone Elo" for row in quiet["changed"])
        snaps = {snap.name: snap.eligible_level for snap in collect_nation_ladder(db)}
        assert snaps["Lone Elo"] == 0

        # Re-enable Elo recipes → Elo rungs and reasons return.
        update_bq_ladder(db, {key: {"enabled": True} for key in _ELO_IDS})
        db.commit()
        restored = run_bq_auto_adjust(db, as_of_season=2005, dry_run=True)
        lone_row = next(row for row in restored["changed"] if row["name"] == "Lone Elo")
        assert lone_row["eligible"] == 6
        assert any(reason["key"] == "national_team_elo" for reason in lone_row["reasons"])