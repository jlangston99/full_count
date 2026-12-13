"""SIM-516: offer → player utility ranking in run_free_agency."""

from __future__ import annotations

import random
from uuid import uuid4

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import League, Player, TransactionLog
from backend.sim.free_agent_offers import (
    NormalizedOffer,
    build_synthetic_offer,
    create_or_replace_offer,
)
from backend.sim.free_agent_preferences import (
    GeographyContext,
    PlayerPreferences,
    PreferenceNos,
    PreferenceWeights,
    score_offer_utility,
)
from backend.sim.free_agency import run_free_agency, select_free_agent_for_hole
from tests.test_free_agency import (
    SEASON,
    _nation,
    _one_club,
    _park,
    _player,
    _stock,
    _two_clubs,
)


def _money_heavy_prefs() -> dict:
    return PlayerPreferences(
        weights=PreferenceWeights(
            hometown=0.02,
            money=0.48,
            years=0.02,
            aav=0.44,
            league_prestige=0.02,
            culture=0.02,
        ),
        hard_nos=PreferenceNos(),
        soft_nos=PreferenceNos(),
    ).to_dict()


def test_synthetic_offer_scales_with_prestige() -> None:
    low = League(name="Low", abbreviation="LOW", region="WORLD", type="Club", level="Pro", prestige=2)
    high = League(name="Hi", abbreviation="HI", region="WORLD", type="Club", level="Pro", prestige=10)
    from backend.models import Team

    low_team = Team(id=1, name="L", nick_name="L", abbreviation="L", country="X", city="A", league_id=1)
    high_team = Team(id=2, name="H", nick_name="H", abbreviation="H", country="X", city="B", league_id=2)
    low_offer = build_synthetic_offer(low_team, low)
    high_offer = build_synthetic_offer(high_team, high)
    assert 1 <= low_offer.years <= 4
    assert 1 <= high_offer.years <= 4
    assert high_offer.aav >= low_offer.aav
    assert high_offer.years >= low_offer.years
    assert low_offer.source == "synthetic"
    assert high_offer.payroll_band == "elite"


def test_hard_no_rejects_better_overall_club() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        league, team = _one_club(db, token)
        _stock(db, team, token, "Needy", missing={"SS"})
        star = _player(db, f"Star {token}", "SS", 90)
        scrub = _player(db, f"Scrub {token}", "SS", 40)
        star.fa_preferences = PlayerPreferences(
            weights=PreferenceWeights(),
            hard_nos=PreferenceNos(team_ids=(team.id,)),
            soft_nos=PreferenceNos(),
        ).to_dict()
        scrub.fa_preferences = _money_heavy_prefs()
        _park(db, {team.id}, {star.id, scrub.id})

        result = run_free_agency(db, SEASON, random.Random(516))
        db.refresh(star)
        db.refresh(scrub)

        assert scrub.team_id == team.id
        assert star.team_id is None
        assert result["from_pool"] == 1

        row = db.scalar(
            select(TransactionLog).where(
                TransactionLog.player_id == scrub.id,
                TransactionLog.event_type == "sign",
            )
        )
        assert row is not None
        assert row.payload.get("selected_over_overall") is True
        assert row.payload.get("offer") is not None
        assert row.payload.get("utility", {}).get("vetoed") is False
        assert any(
            item["player_id"] == star.id for item in row.payload.get("vetoes_skipped", [])
        )
    finally:
        db.rollback()
        db.close()


def test_min_prestige_hard_no_vetoes_low_league() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        league, team = _one_club(db, token)
        league.prestige = 3
        _stock(db, team, token, "Low", missing={"CF"})
        player = _player(db, f"Pride {token}", "CF", 80)
        player.fa_preferences = PlayerPreferences(
            weights=PreferenceWeights(),
            hard_nos=PreferenceNos(min_prestige=8),
            soft_nos=PreferenceNos(),
        ).to_dict()
        _park(db, {team.id}, {player.id})

        result = run_free_agency(db, SEASON, random.Random(517), allow_generate=False)
        db.refresh(player)
        assert player.team_id is None
        assert result["from_pool"] == 0
        assert result["generated"] == 0
    finally:
        db.rollback()
        db.close()


def test_soft_no_penalty_can_lose_to_clean_offer() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        league, team = _one_club(db, token)
        _stock(db, team, token, "Soft", missing={"SS"})
        expensive = _player(db, f"Expensive {token}", "SS", 88)
        value = _player(db, f"Value {token}", "SS", 70)
        expensive.fa_preferences = PlayerPreferences(
            weights=PreferenceWeights(
                hometown=0.05,
                money=0.35,
                years=0.05,
                aav=0.35,
                league_prestige=0.1,
                culture=0.1,
            ),
            hard_nos=PreferenceNos(),
            soft_nos=PreferenceNos(max_aav=5_000_000),
        ).to_dict()
        value.fa_preferences = expensive.fa_preferences
        create_or_replace_offer(
            db,
            team_id=team.id,
            player_id=expensive.id,
            season=SEASON,
            years=4,
            aav=20_000_000,
        )
        create_or_replace_offer(
            db,
            team_id=team.id,
            player_id=value.id,
            season=SEASON,
            years=4,
            aav=4_000_000,
        )
        _park(db, {team.id}, {expensive.id, value.id})

        result = run_free_agency(db, SEASON, random.Random(518))
        db.refresh(expensive)
        db.refresh(value)
        assert value.team_id == team.id
        assert expensive.team_id is None
        assert result["from_pool"] == 1
    finally:
        db.rollback()
        db.close()


def test_hometown_weight_tilts_outcome() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        league, team = _one_club(db, token)
        nation = _nation(db, token)
        nation.region = "WORLD"
        team.country = nation.name
        team.city = "Hometown"
        league.region = "WORLD"
        league.prestige = 5
        _stock(db, team, token, "Home", missing={"SS"})
        local = _player(db, f"Local {token}", "SS", 55, nation_id=nation.id)
        local.birth_city = "Hometown"
        tourist = _player(db, f"Tourist {token}", "SS", 85)
        local.fa_preferences = PlayerPreferences(
            weights=PreferenceWeights(
                hometown=0.7,
                money=0.05,
                years=0.05,
                aav=0.05,
                league_prestige=0.05,
                culture=0.1,
            ),
            hard_nos=PreferenceNos(),
            soft_nos=PreferenceNos(),
        ).to_dict()
        tourist.fa_preferences = PlayerPreferences(
            weights=PreferenceWeights(
                hometown=0.05,
                money=0.3,
                years=0.1,
                aav=0.3,
                league_prestige=0.15,
                culture=0.1,
            ),
            hard_nos=PreferenceNos(),
            soft_nos=PreferenceNos(),
        ).to_dict()
        _park(db, {team.id}, {local.id, tourist.id})

        # Same synthetic offers; hometown weight should prefer the local player.
        selected = select_free_agent_for_hole(db, team, "SS", SEASON, league=league)
        assert selected is not None
        player, breakdown, _meta = selected
        assert player.id == local.id
        assert breakdown.components["hometown"] >= 0.7
    finally:
        db.rollback()
        db.close()


def test_utility_selection_is_deterministic() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        league, team = _one_club(db, token)
        _stock(db, team, token, "Det", missing={"SS"})
        a = _player(db, f"A {token}", "SS", 70)
        b = _player(db, f"B {token}", "SS", 68)
        prefs = _money_heavy_prefs()
        a.fa_preferences = prefs
        b.fa_preferences = prefs
        create_or_replace_offer(
            db, team_id=team.id, player_id=a.id, season=SEASON, years=3, aav=6_000_000
        )
        create_or_replace_offer(
            db, team_id=team.id, player_id=b.id, season=SEASON, years=3, aav=7_000_000
        )
        _park(db, {team.id}, {a.id, b.id})

        first = select_free_agent_for_hole(db, team, "SS", SEASON, league=league)
        second = select_free_agent_for_hole(db, team, "SS", SEASON, league=league)
        assert first is not None and second is not None
        assert first[0].id == second[0].id
        assert first[0].id == b.id
        assert first[1].utility == second[1].utility
    finally:
        db.rollback()
        db.close()


def test_weak_club_still_signs_first_for_shared_position() -> None:
    """Same league: Culture then holes still let the needier club shop first."""
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league_row, needy, quiet = _two_clubs(db, token)
        _stock(db, needy, token, "Needy", missing={"SS", "CF"})
        _stock(db, quiet, token, "Quiet", missing={"SS"})
        star = _player(db, f"Star {token}", "SS", 90)
        scrub = _player(db, f"Scrub {token}", "SS", 40)
        center = _player(db, f"Center {token}", "CF", 70)
        for player in (star, scrub, center):
            player.fa_preferences = PlayerPreferences(
                weights=PreferenceWeights(),
                hard_nos=PreferenceNos(),
                soft_nos=PreferenceNos(),
            ).to_dict()
        _park(db, {needy.id, quiet.id}, {star.id, scrub.id, center.id})

        result = run_free_agency(db, SEASON, random.Random(519))
        for player in (star, scrub, center):
            db.refresh(player)

        assert star.team_id == needy.id
        assert center.team_id == needy.id
        assert scrub.team_id == quiet.id
        assert result["from_pool"] == 3
    finally:
        db.rollback()
        db.close()


def test_all_vetoed_generate_on_and_off() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        league, team = _one_club(db, token)
        _stock(db, team, token, "Veto", missing={"CL"})
        only = _player(db, f"Only {token}", "CL", 75)
        only.fa_preferences = PlayerPreferences(
            weights=PreferenceWeights(),
            hard_nos=PreferenceNos(team_ids=(team.id,)),
            soft_nos=PreferenceNos(),
        ).to_dict()
        _park(db, {team.id}, {only.id})

        blocked = run_free_agency(db, SEASON, random.Random(520), allow_generate=False)
        db.refresh(only)
        assert only.team_id is None
        assert blocked["from_pool"] == 0
        assert blocked["generated"] == 0

        filled = run_free_agency(db, SEASON, random.Random(521), allow_generate=True)
        db.refresh(only)
        assert only.team_id is None
        assert filled["from_pool"] == 0
        assert filled["generated"] == 1
    finally:
        db.rollback()
        db.close()


def test_score_offer_utility_hard_veto_is_negative_inf() -> None:
    offer = NormalizedOffer(
        team_id=9,
        years=3,
        aav=2_000_000,
        total=6_000_000,
        payroll_band="middle",
        source="synthetic",
    )
    prefs = PlayerPreferences(
        hard_nos=PreferenceNos(team_ids=(9,)),
    )
    geo = GeographyContext(
        player_nation_id=None,
        player_region=None,
        player_continent=None,
        birth_city=None,
        team_id=9,
        team_nation_id=None,
        team_city=None,
        league_region=None,
        league_prestige=5,
        is_hometown_team=False,
        is_hometown_nation=False,
        is_home_region=False,
        location_changed=True,
    )
    breakdown = score_offer_utility(prefs, offer, geo)
    assert breakdown.vetoed is True
    assert breakdown.utility == float("-inf")
    assert "hard_team" in breakdown.veto_reasons
