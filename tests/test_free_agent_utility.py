"""SIM-517: preference-engine regression — hard nos, weight tilts, empty pool."""

from __future__ import annotations

import random
from uuid import uuid4

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import Player, TransactionLog
from backend.sim.free_agent_offers import (
    NormalizedOffer,
    create_or_replace_offer,
)
from backend.sim.free_agent_preferences import (
    SOFT_PENALTY,
    SOFT_PENALTY_CAP,
    GeographyContext,
    PlayerPreferences,
    PreferenceNos,
    PreferenceWeights,
    culture_score,
    hard_no_vetoes,
    score_components,
    score_offer_utility,
    soft_no_penalty,
)
from backend.sim.free_agency import run_free_agency, select_free_agent_for_hole
from tests.test_free_agency import (
    SEASON,
    _one_club,
    _park,
    _player,
    _stock,
)


def _neutral_geo(*, team_id: int = 1, prestige: int = 5) -> GeographyContext:
    return GeographyContext(
        player_nation_id=None,
        player_region=None,
        player_continent=None,
        birth_city=None,
        team_id=team_id,
        team_nation_id=None,
        team_city=None,
        league_region=None,
        league_prestige=prestige,
        is_hometown_team=False,
        is_hometown_nation=False,
        is_home_region=False,
        location_changed=True,
    )


def _offer(
    *,
    team_id: int = 1,
    years: int = 3,
    aav: int = 5_000_000,
) -> NormalizedOffer:
    return NormalizedOffer(
        team_id=team_id,
        years=years,
        aav=aav,
        total=years * aav,
        payroll_band="middle",
        source="synthetic",
    )


def test_soft_no_penalties_are_pinned_and_capped() -> None:
    assert SOFT_PENALTY == {
        "geography": 0.30,
        "prestige_years": 0.20,
        "money": 0.25,
    }
    assert SOFT_PENALTY_CAP == 0.75

    prefs = PlayerPreferences(
        soft_nos=PreferenceNos(
            hometown_team=True,
            min_prestige=9,
            max_aav=1_000_000,
        )
    )
    geo = _neutral_geo(prestige=4)
    geo = GeographyContext(
        player_nation_id=geo.player_nation_id,
        player_region=geo.player_region,
        player_continent=geo.player_continent,
        birth_city=geo.birth_city,
        team_id=geo.team_id,
        team_nation_id=geo.team_nation_id,
        team_city=geo.team_city,
        league_region=geo.league_region,
        league_prestige=geo.league_prestige,
        is_hometown_team=True,
        is_hometown_nation=geo.is_hometown_nation,
        is_home_region=geo.is_home_region,
        location_changed=geo.location_changed,
    )
    penalty, reasons = soft_no_penalty(prefs, _offer(aav=8_000_000), geo)
    assert "soft_hometown_team" in reasons
    assert "soft_min_prestige" in reasons
    assert "soft_max_aav" in reasons
    assert "soft_location_change" not in reasons
    assert penalty == SOFT_PENALTY_CAP
    assert (
        SOFT_PENALTY["geography"]
        + SOFT_PENALTY["prestige_years"]
        + SOFT_PENALTY["money"]
        == SOFT_PENALTY_CAP
    )


def test_hard_no_blocks_better_overall_club_signing() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, team = _one_club(db, token)
        _stock(db, team, token, "Hole", missing={"SS"})
        star = _player(db, f"Star {token}", "SS", 95)
        backup = _player(db, f"Backup {token}", "SS", 50)
        star.fa_preferences = PlayerPreferences(
            hard_nos=PreferenceNos(team_ids=(team.id,)),
        ).to_dict()
        backup.fa_preferences = PlayerPreferences().to_dict()
        _park(db, {team.id}, {star.id, backup.id})

        result = run_free_agency(db, SEASON, random.Random(5171))
        db.refresh(star)
        db.refresh(backup)

        assert backup.team_id == team.id
        assert star.team_id is None
        assert result["from_pool"] == 1
        assert result["generated"] == 0
    finally:
        db.rollback()
        db.close()


def test_aav_weight_tilt_prefers_richer_offer() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        league, team = _one_club(db, token)
        _stock(db, team, token, "AAV", missing={"SS"})
        cheap = _player(db, f"Cheap {token}", "SS", 80)
        rich = _player(db, f"Rich {token}", "SS", 55)
        aav_prefs = PlayerPreferences(
            weights=PreferenceWeights(
                hometown=0.02,
                money=0.05,
                years=0.05,
                aav=0.80,
                league_prestige=0.04,
                culture=0.04,
            ),
        ).to_dict()
        cheap.fa_preferences = aav_prefs
        rich.fa_preferences = aav_prefs
        create_or_replace_offer(
            db,
            team_id=team.id,
            player_id=cheap.id,
            season=SEASON,
            years=3,
            aav=1_000_000,
        )
        create_or_replace_offer(
            db,
            team_id=team.id,
            player_id=rich.id,
            season=SEASON,
            years=3,
            aav=12_000_000,
        )
        _park(db, {team.id}, {cheap.id, rich.id})

        selected = select_free_agent_for_hole(db, team, "SS", SEASON, league=league)
        assert selected is not None
        player, breakdown, _meta = selected
        assert player.id == rich.id
        assert breakdown.components["aav"] > 0.5
    finally:
        db.rollback()
        db.close()


def test_culture_ranks_higher_win_pct_and_more_trophies() -> None:
    low = culture_score(0.400, 0)
    mid = culture_score(0.550, 2)
    high = culture_score(0.620, 8)
    assert high > mid > low
    assert culture_score(0.500, 5) > culture_score(0.500, 1)
    assert culture_score(0.600, 3) > culture_score(0.450, 3)

    prefs = PlayerPreferences(
        weights=PreferenceWeights(
            hometown=0.05,
            money=0.05,
            years=0.05,
            aav=0.05,
            league_prestige=0.05,
            culture=0.75,
        ),
    )
    offer = _offer()
    weak = GeographyContext(
        player_nation_id=None,
        player_region=None,
        player_continent=None,
        birth_city=None,
        team_id=1,
        team_nation_id=None,
        team_city=None,
        league_region=None,
        league_prestige=5,
        is_hometown_team=False,
        is_hometown_nation=False,
        is_home_region=False,
        location_changed=True,
        club_win_pct=0.410,
        trophy_count=0,
    )
    strong = GeographyContext(
        player_nation_id=None,
        player_region=None,
        player_continent=None,
        birth_city=None,
        team_id=2,
        team_nation_id=None,
        team_city=None,
        league_region=None,
        league_prestige=5,
        is_hometown_team=False,
        is_hometown_nation=False,
        is_home_region=False,
        location_changed=True,
        club_win_pct=0.640,
        trophy_count=6,
    )
    assert score_offer_utility(prefs, offer, strong).utility > score_offer_utility(prefs, offer, weak).utility
    assert score_components(prefs, offer, strong)["culture"] > score_components(prefs, offer, weak)["culture"]


def test_legacy_location_hard_no_no_longer_vetoes_relocation() -> None:
    prefs = PlayerPreferences(hard_nos=PreferenceNos(no_location_change=True))
    geo = _neutral_geo()
    assert geo.location_changed is True
    assert hard_no_vetoes(prefs, _offer(), geo) == []
    assert score_offer_utility(prefs, _offer(), geo).vetoed is False


def test_hometown_component_still_prefers_hometown_club_then_nation_then_region() -> None:
    prefs = PlayerPreferences()
    offer = _offer()
    away = _neutral_geo()
    region = GeographyContext(
        player_nation_id=away.player_nation_id,
        player_region=away.player_region,
        player_continent=away.player_continent,
        birth_city=away.birth_city,
        team_id=away.team_id,
        team_nation_id=away.team_nation_id,
        team_city=away.team_city,
        league_region=away.league_region,
        league_prestige=away.league_prestige,
        is_hometown_team=False,
        is_hometown_nation=False,
        is_home_region=True,
        location_changed=False,
    )
    nation = GeographyContext(
        player_nation_id=away.player_nation_id,
        player_region=away.player_region,
        player_continent=away.player_continent,
        birth_city=away.birth_city,
        team_id=away.team_id,
        team_nation_id=away.team_nation_id,
        team_city=away.team_city,
        league_region=away.league_region,
        league_prestige=away.league_prestige,
        is_hometown_team=False,
        is_hometown_nation=True,
        is_home_region=True,
        location_changed=False,
    )
    club = GeographyContext(
        player_nation_id=away.player_nation_id,
        player_region=away.player_region,
        player_continent=away.player_continent,
        birth_city=away.birth_city,
        team_id=away.team_id,
        team_nation_id=away.team_nation_id,
        team_city=away.team_city,
        league_region=away.league_region,
        league_prestige=away.league_prestige,
        is_hometown_team=True,
        is_hometown_nation=True,
        is_home_region=True,
        location_changed=False,
    )
    assert score_components(prefs, offer, club)["hometown"] == 1.0
    assert score_components(prefs, offer, nation)["hometown"] == 0.7
    assert score_components(prefs, offer, region)["hometown"] == 0.4
    assert score_components(prefs, offer, away)["hometown"] == 0.0


def test_prestige_weight_tilts_utility_between_leagues() -> None:
    prefs = PlayerPreferences(
        weights=PreferenceWeights(
            hometown=0.05,
            money=0.05,
            years=0.05,
            aav=0.05,
            league_prestige=0.75,
            culture=0.05,
        ),
    )
    offer = _offer()
    low = score_offer_utility(prefs, offer, _neutral_geo(prestige=2))
    high = score_offer_utility(prefs, offer, _neutral_geo(prestige=10))

    assert not low.vetoed and not high.vetoed
    assert high.utility > low.utility
    assert high.components["league_prestige"] == 1.0
    assert low.components["league_prestige"] == 0.2


def test_empty_pool_generates_debut_with_preferences() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, team = _one_club(db, token)
        _stock(db, team, token, "Empty", missing={"CL"})
        _park(db, {team.id}, set())

        result = run_free_agency(db, SEASON, random.Random(5172))
        assert result["from_pool"] == 0
        assert result["generated"] == 1
        assert result["signings"] == 1

        debut = db.query(Player).filter(
            Player.team_id == team.id, Player.position == "CL"
        ).one()
        assert debut.fa_preferences is not None
        assert "weights" in debut.fa_preferences
        assert "hard_nos" in debut.fa_preferences
    finally:
        db.rollback()
        db.close()


def test_sign_payload_carries_utility_contract_for_why_signed() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, team = _one_club(db, token)
        _stock(db, team, token, "Why", missing={"SS"})
        winner = _player(db, f"Winner {token}", "SS", 60)
        vetoed = _player(db, f"Vetoed {token}", "SS", 90)
        winner.fa_preferences = PlayerPreferences().to_dict()
        vetoed.fa_preferences = PlayerPreferences(
            hard_nos=PreferenceNos(team_ids=(team.id,)),
        ).to_dict()
        _park(db, {team.id}, {winner.id, vetoed.id})

        run_free_agency(db, SEASON, random.Random(5173))
        row = db.scalar(
            select(TransactionLog).where(
                TransactionLog.player_id == winner.id,
                TransactionLog.event_type == "sign",
            )
        )
        assert row is not None
        payload = row.payload if isinstance(row.payload, dict) else {}
        utility = payload.get("utility") or {}
        offer = payload.get("offer") or {}

        assert payload.get("selected_over_overall") is True
        assert set(utility) >= {
            "score",
            "components",
            "soft_penalty",
            "soft_reasons",
            "veto_reasons",
            "bonuses",
            "vetoed",
        }
        assert utility["vetoed"] is False
        assert isinstance(utility["components"], dict)
        assert set(utility["components"]) >= {
            "hometown",
            "money",
            "years",
            "aav",
            "league_prestige",
            "culture",
        }
        assert set(offer) >= {
            "team_id",
            "years",
            "aav",
            "total",
            "payroll_band",
            "source",
        }
        assert any(
            item.get("player_id") == vetoed.id
            for item in payload.get("vetoes_skipped", [])
        )
    finally:
        db.rollback()
        db.close()
