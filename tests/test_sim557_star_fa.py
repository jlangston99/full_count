"""SIM-557: soccer-market free agency for stars (overall 70+)."""

from __future__ import annotations

import random
from uuid import uuid4

from backend.database import SessionLocal
from backend.models import League, PlayerSeasonStats, PlayerSkills, Team
from backend.sim.free_agent_offers import NormalizedOffer
from backend.sim.free_agent_preferences import (
    STAR_OVERALL,
    GeographyContext,
    PlayerPreferences,
    PreferenceNos,
    PreferenceWeights,
    culture_score,
    map_legacy_fa_preferences,
    preferences_from_dict,
    resolve_geography,
    score_components,
    score_offer_utility,
    scoring_weights_for_overall,
)
from backend.sim.free_agency import run_free_agency
from tests.test_free_agency import (
    SEASON,
    _club,
    _league,
    _nation,
    _park,
    _player,
    _stock,
)


def _equal_prefs() -> dict:
    return PlayerPreferences(
        weights=PreferenceWeights(),
        hard_nos=PreferenceNos(),
        soft_nos=PreferenceNos(),
    ).to_dict()


def _money_heavy() -> PreferenceWeights:
    return PreferenceWeights(
        hometown=0.04,
        money=0.46,
        years=0.04,
        aav=0.40,
        league_prestige=0.03,
        culture=0.03,
    )


def _offer(*, team_id: int = 1, years: int = 4, aav: int = 18_000_000) -> NormalizedOffer:
    return NormalizedOffer(
        team_id=team_id,
        years=years,
        aav=aav,
        total=years * aav,
        payroll_band="elite",
        source="synthetic",
    )


def _geo(
    *,
    team_id: int = 1,
    prestige: int = 5,
    hometown_nation: bool = False,
    hometown_team: bool = False,
    win_pct: float = 0.5,
    trophies: int = 0,
) -> GeographyContext:
    return GeographyContext(
        player_nation_id=1,
        player_region="WORLD",
        player_continent=None,
        birth_city=None,
        team_id=team_id,
        team_nation_id=1 if hometown_nation else 2,
        team_city=None,
        league_region="WORLD",
        league_prestige=prestige,
        is_hometown_team=hometown_team,
        is_hometown_nation=hometown_nation,
        is_home_region=hometown_nation,
        location_changed=not hometown_nation,
        club_win_pct=win_pct,
        trophy_count=trophies,
    )


def _two_league_clubs(db, token: str) -> tuple[League, Team, League, Team]:
    top_league = _league(db, f"T{token}")
    top_league.prestige = 10
    top_league.name = f"Top League {token}"
    small_league = _league(db, f"S{token}")
    small_league.prestige = 3
    small_league.name = f"Small League {token}"
    top = _club(db, top_league, token, "Elite", "E")
    small = _club(db, small_league, token, "Minor", "M")
    db.flush()
    return top_league, top, small_league, small


def test_star_band_is_current_overall_70() -> None:
    assert STAR_OVERALL == 70
    ordinary = scoring_weights_for_overall(_money_heavy(), 69)
    star = scoring_weights_for_overall(_money_heavy(), 70)
    mixed = _money_heavy().normalized()
    assert abs(ordinary.money - mixed.money) < 1e-9
    assert abs(ordinary.league_prestige - mixed.league_prestige) < 1e-9
    assert star.league_prestige > star.money
    assert star.culture > star.money
    assert star.league_prestige > mixed.league_prestige


def test_ordinary_players_keep_mixed_weights() -> None:
    mixed = _money_heavy()
    scored = scoring_weights_for_overall(mixed, 55)
    assert scored.to_dict() == mixed.normalized().to_dict()


def test_star_money_does_not_outrank_prestige_or_culture() -> None:
    prefs = PlayerPreferences(weights=_money_heavy())
    offer = _offer()
    top = _geo(prestige=10, win_pct=0.64, trophies=8)
    small_rich = _geo(team_id=2, prestige=3, win_pct=0.40, trophies=0)
    star_top = score_offer_utility(prefs, offer, top, overall=82)
    star_small = score_offer_utility(prefs, offer, small_rich, overall=82)
    ordinary_top = score_offer_utility(prefs, offer, top, overall=55)
    ordinary_small = score_offer_utility(prefs, offer, small_rich, overall=55)
    assert star_top.utility > star_small.utility
    # Ordinary money-heavy players can still prefer the rich weaker-league offer
    # when the money gap is large enough; the stored mixed weights stay in play.
    assert ordinary_small.components["money"] == ordinary_top.components["money"]
    weights = scoring_weights_for_overall(prefs.weights, 82)
    assert weights.money <= weights.league_prestige
    assert weights.money <= weights.culture
    assert weights.aav <= weights.league_prestige


def test_non_hometown_star_gets_no_prior_club_pull() -> None:
    prefs = PlayerPreferences()
    offer = _offer()
    prior_club = _geo(hometown_team=True, hometown_nation=False, prestige=3)
    ordinary = score_components(prefs, offer, prior_club, overall=55)
    star = score_components(prefs, offer, prior_club, overall=80)
    assert ordinary["hometown"] == 1.0
    assert star["hometown"] == 0.0


def test_hometown_nation_star_keeps_home_pull() -> None:
    prefs = PlayerPreferences()
    offer = _offer()
    home = _geo(hometown_nation=True, hometown_team=False, prestige=3)
    star = score_components(prefs, offer, home, overall=88)
    assert star["hometown"] == 0.7


def test_sim554_culture_mapping_stays() -> None:
    stored = {
        "version": 1,
        "weights": {
            "hometown": 0.30,
            "money": 0.10,
            "years": 0.10,
            "aav": 0.10,
            "league_prestige": 0.20,
            "location": 0.20,
        },
        "hard_nos": {"min_total": 13_000_000},
        "soft_nos": {},
        "location_care": False,
        "preferred_team_ids": [4],
        "preferred_nation_ids": [7],
        "preferred_regions": ["East"],
    }
    profile = preferences_from_dict(stored)
    mapped = map_legacy_fa_preferences(stored)
    assert abs(profile.weights.culture - 0.20) < 1e-9
    assert mapped["weights"]["culture"] == 0.20
    assert "location" not in mapped["weights"]
    assert culture_score(0.640, 6) > culture_score(0.410, 0)


def test_top_league_clubs_sign_before_lesser_leagues() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _top_league, top, _small_league, small = _two_league_clubs(db, token)
        _stock(db, top, token, "Elite", missing={"SS"})
        _stock(db, small, token, "Minor", missing={"SS", "CF", "CL"})
        star = _player(db, f"Star {token}", "SS", 90)
        scrub = _player(db, f"Scrub {token}", "SS", 42)
        center = _player(db, f"Center {token}", "CF", 48)
        closer = _player(db, f"Closer {token}", "CL", 44)
        for player in (star, scrub, center, closer):
            player.fa_preferences = _equal_prefs()
        _park(db, {top.id, small.id}, {star.id, scrub.id, center.id, closer.id})

        result = run_free_agency(db, SEASON, random.Random(5571))
        for player in (star, scrub, center, closer):
            db.refresh(player)

        assert star.team_id == top.id
        assert scrub.team_id == small.id
        assert center.team_id == small.id
        assert closer.team_id == small.id
        assert result["from_pool"] == 4
    finally:
        db.rollback()
        db.close()


def test_non_hometown_star_does_not_land_small_while_top_club_has_hole() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        top_league, top, small_league, small = _two_league_clubs(db, token)
        nation = _nation(db, token)
        small.country = nation.name
        small_league.region = "WORLD"
        _stock(db, top, token, "Elite", missing={"SS"})
        _stock(db, small, token, "Minor", missing={"SS", "CF"})
        star = _player(db, f"Visitor {token}", "SS", 86)
        filler = _player(db, f"Filler {token}", "SS", 40)
        center = _player(db, f"Center {token}", "CF", 41)
        for player in (star, filler, center):
            player.fa_preferences = _equal_prefs()
        db.add(
            PlayerSeasonStats(
                player_id=star.id,
                season=SEASON - 1,
                team_id=small.id,
            )
        )
        _park(db, {top.id, small.id}, {star.id, filler.id, center.id})

        geo = resolve_geography(db, star, small, small_league)
        assert geo.is_hometown_nation is False
        assert geo.is_hometown_team is True
        assert score_components(
            PlayerPreferences(),
            _offer(team_id=small.id),
            geo,
            overall=86,
        )["hometown"] == 0.0

        run_free_agency(db, SEASON, random.Random(5572))
        db.refresh(star)
        db.refresh(filler)
        assert star.team_id == top.id
        assert filler.team_id == small.id
        assert top_league.prestige > small_league.prestige
    finally:
        db.rollback()
        db.close()


def test_hometown_nation_star_may_stay() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _top_league, top, small_league, small = _two_league_clubs(db, token)
        home = _nation(db, token)
        small.country = home.name
        small_league.region = "WORLD"
        _stock(db, top, token, "Elite", missing={"SS"})
        _stock(db, small, token, "Home", missing={"SS"})
        traveler = _player(db, f"Traveler {token}", "SS", 91)
        local = _player(db, f"LocalStar {token}", "SS", 74, nation_id=home.id)
        traveler.fa_preferences = _equal_prefs()
        local.fa_preferences = PlayerPreferences(
            weights=PreferenceWeights(
                hometown=0.55,
                money=0.09,
                years=0.06,
                aav=0.06,
                league_prestige=0.12,
                culture=0.12,
            ),
            hard_nos=PreferenceNos(),
            soft_nos=PreferenceNos(),
        ).to_dict()
        _park(db, {top.id, small.id}, {traveler.id, local.id})

        home_geo = resolve_geography(db, local, small, small_league)
        assert home_geo.is_hometown_nation is True
        assert score_components(
            PlayerPreferences(),
            _offer(team_id=small.id),
            home_geo,
            overall=74,
        )["hometown"] >= 0.7

        run_free_agency(db, SEASON, random.Random(5573))
        db.refresh(traveler)
        db.refresh(local)
        assert traveler.team_id == top.id
        assert local.team_id == small.id
    finally:
        db.rollback()
        db.close()


def test_ordinary_players_still_sign_in_weaker_leagues() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _top_league, top, _small_league, small = _two_league_clubs(db, token)
        _stock(db, top, token, "Elite", missing={"SS"})
        _stock(db, small, token, "Minor", missing={"SS"})
        star = _player(db, f"Star {token}", "SS", 84)
        role = _player(db, f"Role {token}", "SS", 52)
        star.fa_preferences = _equal_prefs()
        role.fa_preferences = _equal_prefs()
        _park(db, {top.id, small.id}, {star.id, role.id})

        run_free_agency(db, SEASON, random.Random(5574))
        db.refresh(star)
        db.refresh(role)
        assert star.team_id == top.id
        assert role.team_id == small.id
    finally:
        db.rollback()
        db.close()


def test_current_season_overall_makes_a_developed_star() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        player = _player(db, f"Bloom {token}", "SS", 64)
        db.add(
            PlayerSkills(
                player_id=player.id,
                season=SEASON - 1,
                overall=64,
                defense=64,
            )
        )
        current_row = db.query(PlayerSkills).filter(
            PlayerSkills.player_id == player.id,
            PlayerSkills.season == SEASON,
        ).one()
        current_row.overall = 74
        current_row.defense = 74
        db.flush()
        from backend.sim.free_agency import _overalls

        current = _overalls(db, [player], SEASON).get(player.id)
        prior = _overalls(db, [player], SEASON - 1).get(player.id)
        assert current == 74
        assert prior == 64
        weights = scoring_weights_for_overall(_money_heavy(), current)
        assert weights.league_prestige > weights.money
        grown = scoring_weights_for_overall(_money_heavy(), prior)
        assert grown.to_dict() == _money_heavy().normalized().to_dict()
    finally:
        db.rollback()
        db.close()
