"""SIM-514: free-agency preference schema, generation, and safe backfill."""

from __future__ import annotations

import random
from uuid import uuid4

from backend.database import SessionLocal
from backend.models import Player
from backend.sim.free_agent_preferences import (
    WEIGHT_KEYS,
    PlayerPreferences,
    PreferenceNos,
    PreferenceWeights,
    backfill_player_preferences,
    ensure_player_preferences,
    generate_preferences,
    map_legacy_fa_preferences,
    preferences_from_dict,
)
from backend.sim.free_agency import (
    normalize_free_agent_pool,
    query_free_agents,
    run_free_agency,
)
from tests.test_free_agency import SEASON, _one_club, _park, _player, _stock


def test_seeded_generation_is_deterministic_and_weights_are_normalized() -> None:
    first = generate_preferences(random.Random(514))
    second = generate_preferences(random.Random(514))
    other = generate_preferences(random.Random(515))

    assert first.to_dict() == second.to_dict()
    assert first.to_dict() != other.to_dict()
    assert set(first.to_dict()["weights"]) == set(WEIGHT_KEYS)
    assert abs(sum(first.weights.to_dict().values()) - 1.0) < 1e-9


def test_legacy_location_weight_maps_onto_culture_without_wiping_other_fields() -> None:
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
        "hard_nos": {"min_total": 13_000_000, "no_location_change": True},
        "soft_nos": {"hometown_nation": True},
        "location_care": False,
        "preferred_team_ids": [4],
        "preferred_nation_ids": [7],
        "preferred_regions": ["East"],
    }
    profile = preferences_from_dict(stored)
    mapped = map_legacy_fa_preferences(stored)

    assert abs(profile.weights.culture - 0.20) < 1e-9
    assert abs(profile.weights.hometown - 0.30) < 1e-9
    assert profile.hard_nos.min_total == 13_000_000
    assert profile.hard_nos.no_location_change is True
    assert profile.soft_nos.hometown_nation is True
    assert profile.preferred_team_ids == (4,)
    assert mapped["weights"]["culture"] == 0.20
    assert "location" not in mapped["weights"]
    assert mapped["hard_nos"]["min_total"] == 13_000_000
    assert mapped["preferred_nation_ids"] == [7]


def test_hard_and_soft_nos_are_distinct_and_round_trip() -> None:
    profile = PlayerPreferences(
        weights=PreferenceWeights(hometown=0.5, money=0.2),
        hard_nos=PreferenceNos(hometown_team=True, min_prestige=8),
        soft_nos=PreferenceNos(min_years=2, max_years=5, no_location_change=True),
        location_care=True,
        preferred_nation_ids=(7,),
    )
    stored = preferences_from_dict(profile.to_dict())

    assert stored.hard_nos.hometown_team is True
    assert stored.hard_nos.min_prestige == 8
    assert stored.soft_nos.min_years == 2
    assert stored.soft_nos.max_years == 5
    assert stored.soft_nos.no_location_change is True
    assert stored.hard_nos != stored.soft_nos
    assert stored.location_care is True
    assert stored.preferred_nation_ids == (7,)
    assert stored.to_dict() == profile.to_dict()


def test_legacy_player_is_backfilled_once_and_stays_stable() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        player = _player(db, f"Legacy {token}", "SS", 60, status="pro")
        player.fa_preferences = None
        db.flush()

        first = ensure_player_preferences(player, rng=random.Random(99))
        db.flush()
        stored = dict(player.fa_preferences)
        second = ensure_player_preferences(player, rng=random.Random(123))
        db.flush()

        assert isinstance(stored["weights"], dict)
        assert set(stored["weights"]) == set(WEIGHT_KEYS)
        assert stored["hard_nos"] is not None
        assert stored["soft_nos"] is not None
        assert first.to_dict() == second.to_dict()
        assert player.fa_preferences == stored
        assert backfill_player_preferences(db) == 0
    finally:
        db.rollback()
        db.close()


def test_free_agent_pool_backfills_legacy_rows_and_exposes_preferences() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, team = _one_club(db, token)
        _stock(db, team, token, "Club", missing={"SS"})
        unsigned = _player(db, f"Unsigned {token}", "SS", 80, status="pro")
        unsigned.fa_preferences = None
        _park(db, {team.id}, {unsigned.id})
        normalize_free_agent_pool(db, rng=random.Random(514))

        rows = query_free_agents(db, season=SEASON, limit=100000)
        row = next(item for item in rows if item["id"] == unsigned.id)
        db.refresh(unsigned)

        assert row["fa_preferences"] is not None
        assert row["fa_preferences"]["weights"]
        assert row["fa_preferences"]["hard_nos"] is not None
        assert row["fa_preferences"]["soft_nos"] is not None
        assert unsigned.fa_preferences == row["fa_preferences"]
    finally:
        db.rollback()
        db.close()


def test_new_generated_players_receive_preferences_and_greedy_fa_is_unchanged() -> None:
    token = uuid4().hex[:8]
    db = SessionLocal()
    try:
        _league, team = _one_club(db, token)
        _stock(db, team, token, "Needy", missing={"CL"})
        _park(db, {team.id}, set())

        result = run_free_agency(db, SEASON, random.Random(514))
        assert result["generated"] == 1

        debut = db.query(Player).filter(Player.team_id == team.id, Player.position == "CL").one()
        assert debut.fa_preferences is not None
        assert set(debut.fa_preferences["weights"]) == set(WEIGHT_KEYS)
        # Empty pool still generates a debut; utility ranking does not invent FAs.
        assert result["from_pool"] == 0
        assert result["signings"] == 1
    finally:
        db.rollback()
        db.close()