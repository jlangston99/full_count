"""SIM-297: dual NT eligibility (birth + heritage) and city/state birthplace."""

from __future__ import annotations

import random

from sqlalchemy import select

from backend.birthplaces import choose_birthplace, format_birthplace, _cities_by_nation_source_id
from backend.database import SessionLocal
from backend.models import CurrentSeasonState, Nation, Player
from backend.roster_utils import (
    active_players_for_team,
    lock_player_to_national_team,
    player_eligible_for_nation,
    release_nt_year_locks,
    set_one_nt_per_year,
)
from backend.seed import seed_database
from backend.serializers import player_payload
from backend.sim.national_entries import get_or_create_national_team


def _player(**overrides) -> Player:
    fields = dict(
        name="Eligibility Test",
        team_id=None,
        position="CF",
        age=24,
        debut_age=20,
        peak_age=28,
        bats="R",
        throws="R",
        is_active=True,
    )
    fields.update(overrides)
    return Player(**fields)


def test_birth_nation_is_always_a_candidate_and_heritage_adds_the_second() -> None:
    birth_only = _player(nation_id=10, secondary_nation_id=None)
    assert player_eligible_for_nation(birth_only, 10)
    assert not player_eligible_for_nation(birth_only, 20)

    dual = _player(nation_id=10, secondary_nation_id=20)
    assert player_eligible_for_nation(dual, 10)
    assert player_eligible_for_nation(dual, 20)
    assert not player_eligible_for_nation(dual, 30)


def test_one_nt_per_year_blocks_the_other_nation_only_inside_the_window() -> None:
    player = _player(nation_id=10, secondary_nation_id=20)
    assert lock_player_to_national_team(player, 20, season=2000) is True
    assert player.nt_lock_season == 2000

    assert player_eligible_for_nation(player, 20, season=2000)
    assert not player_eligible_for_nation(player, 10, season=2000)
    assert lock_player_to_national_team(player, 10, season=2000) is False
    assert player.nt_locked_nation_id == 20

    # Next season the window is open again: birth and heritage both eligible.
    assert player_eligible_for_nation(player, 10, season=2001)
    assert player_eligible_for_nation(player, 20, season=2001)
    assert lock_player_to_national_team(player, 10, season=2001) is True
    assert player.nt_locked_nation_id == 10
    assert player.nt_lock_season == 2001


def test_lock_off_allows_both_nations_in_the_same_season() -> None:
    player = _player(nation_id=10, secondary_nation_id=20, nt_locked_nation_id=20, nt_lock_season=2000)
    assert player_eligible_for_nation(player, 10, season=2000, lock_enabled=False)
    assert player_eligible_for_nation(player, 20, season=2000, lock_enabled=False)
    fresh = _player(nation_id=10, secondary_nation_id=20)
    assert lock_player_to_national_team(fresh, 20, season=2000, lock_enabled=False) is False
    assert fresh.nt_locked_nation_id is None


def test_year_lock_pool_and_release_follow_the_current_season() -> None:
    seed_database()
    db = SessionLocal()
    try:
        mexico = db.scalar(select(Nation).where(Nation.name == "Mexico"))
        usa = db.scalar(select(Nation).where(Nation.name == "USA"))
        assert mexico is not None and usa is not None
        state = db.get(CurrentSeasonState, 1)
        assert state is not None
        season = state.season

        player = _player(
            name="Window Dual",
            nation_id=mexico.id,
            secondary_nation_id=usa.id,
        )
        db.add(player)
        db.flush()
        assert lock_player_to_national_team(player, usa.id, season=season) is True
        db.flush()

        usa_team = get_or_create_national_team(db, usa)
        mexico_team = get_or_create_national_team(db, mexico)
        assert any(row.id == player.id for row in active_players_for_team(db, usa_team))
        assert all(row.id != player.id for row in active_players_for_team(db, mexico_team))

        released = release_nt_year_locks(db, season + 1)
        assert released >= 1
        db.flush()
        db.refresh(player)
        assert player.nt_locked_nation_id is None
        # Pool query uses the live season, which is still the old year, so a cleared lock
        # puts the player back in both national pools.
        assert any(row.id == player.id for row in active_players_for_team(db, mexico_team))
        assert any(row.id == player.id for row in active_players_for_team(db, usa_team))

        lock_player_to_national_team(player, usa.id, season=season)
        db.flush()
        set_one_nt_per_year(db, False)
        assert any(row.id == player.id for row in active_players_for_team(db, mexico_team))
        assert any(row.id == player.id for row in active_players_for_team(db, usa_team))
    finally:
        db.rollback()
        db.close()


def test_birthplace_is_city_and_state_in_birth_or_heritage_country() -> None:
    dr_states = {row[1] for row in _cities_by_nation_source_id()[56]}
    us_states = {row[1] for row in _cities_by_nation_source_id()[206]}
    assert dr_states and us_states

    city, state = choose_birthplace(56, None, rng=random.Random(1))
    assert city and state
    assert state in dr_states
    assert format_birthplace(city, state) == f"{city}, {state}"

    found_dr = False
    found_us = False
    for seed in range(80):
        _city, picked_state = choose_birthplace(56, 206, rng=random.Random(seed))
        if picked_state in dr_states and picked_state not in us_states:
            found_dr = True
        if picked_state in us_states and picked_state not in dr_states:
            found_us = True
    assert found_dr and found_us


def test_player_payload_shows_birthplace_and_eligible_nts() -> None:
    player = _player(
        id=7,
        nation_id=10,
        secondary_nation_id=20,
        birth_city="San Pedro de Macorís",
        birth_state="San Pedro de Macorís",
    )
    primary = Nation(id=10, name="Dominican Republic", abbreviation="DOM", baseball_quality=5, population=1)
    secondary = Nation(id=20, name="USA", abbreviation="USA", baseball_quality=6, population=1)
    payload = player_payload(player, nation=primary, secondary_nation=secondary, season=2000)
    assert payload["birth_nation"] == "Dominican Republic"
    assert payload["birthplace"] == "San Pedro de Macorís, San Pedro de Macorís"
    assert [row["name"] for row in payload["eligible_nts"]] == ["Dominican Republic", "USA"]
    assert [row["role"] for row in payload["eligible_nts"]] == ["birth", "heritage"]
    assert all(row["available"] for row in payload["eligible_nts"])

    assert lock_player_to_national_team(player, 20, season=2000) is True
    locked = player_payload(player, nation=primary, secondary_nation=secondary, season=2000)
    by_name = {row["name"]: row["available"] for row in locked["eligible_nts"]}
    assert by_name["USA"] is True
    assert by_name["Dominican Republic"] is False
    assert locked["national_team_locked"] is True
