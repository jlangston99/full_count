"""SIM-303: one national-team switch mode at a time."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import CurrentSeasonState, Nation, NationalTeamAppearance, Player, WorldMeta
from backend.nt_switch import (
    describe_nt_lock,
    policy_from_meta,
    set_nt_switch_policy,
)
from backend.roster_utils import (
    active_players_for_team,
    player_eligible_for_nation,
    record_nt_lineup_appearance,
    release_nt_year_locks,
    set_one_nt_per_year,
)
from backend.serializers import player_payload
from backend.sim.national_entries import get_or_create_national_team


def _player(**overrides) -> Player:
    fields = dict(
        name="Switch Test",
        team_id=None,
        position="CF",
        age=24,
        debut_age=20,
        peak_age=28,
        bats="R",
        throws="R",
        is_active=True,
        nation_id=10,
        secondary_nation_id=20,
    )
    fields.update(overrides)
    return Player(**fields)


def test_old_boolean_maps_to_by_year_or_off() -> None:
    assert policy_from_meta(None) == ("season", None)
    assert policy_from_meta(WorldMeta(id=1, name="Old", kind="save", one_nt_per_year=True))[0] == "season"
    assert policy_from_meta(WorldMeta(id=1, name="Old", kind="save", one_nt_per_year=False)) == ("off", None)
    explicit = WorldMeta(
        id=1,
        name="New",
        kind="save",
        one_nt_per_year=True,
        nt_switch_mode="cooldown",
        nt_switch_param=3,
    )
    assert policy_from_meta(explicit) == ("cooldown", 3)


def test_by_year_blocks_only_the_current_season() -> None:
    player = _player(nt_locked_nation_id=10, nt_lock_season=2000)
    assert player_eligible_for_nation(player, 10, season=2000)
    assert not player_eligible_for_nation(player, 20, season=2000)
    assert player_eligible_for_nation(player, 20, season=2001)


def test_cooldown_x_1_blocks_the_following_season_unlike_by_year() -> None:
    player = _player()
    appearances = [(10, 2000, 1)]
    # By year: the other nation is open the next season.
    locked = _player(nt_locked_nation_id=10, nt_lock_season=2000)
    assert player_eligible_for_nation(locked, 20, season=2001, mode="season")
    # Cooldown of 1 still blocks that next season. It opens the season after.
    assert not player_eligible_for_nation(
        player, 20, season=2001, mode="cooldown", param=1, appearances=appearances
    )
    assert player_eligible_for_nation(
        player, 20, season=2002, mode="cooldown", param=1, appearances=appearances
    )
    # Playing the same nation again does not move the anchor.
    again = [(10, 2000, 1), (10, 2001, 2)]
    assert player_eligible_for_nation(
        player, 20, season=2002, mode="cooldown", param=1, appearances=again
    )
    # Appearing for the other nation starts a new cooldown.
    switched = [(10, 2000, 1), (20, 2002, 3)]
    assert not player_eligible_for_nation(
        player, 10, season=2003, mode="cooldown", param=1, appearances=switched
    )
    assert player_eligible_for_nation(
        player, 10, season=2004, mode="cooldown", param=1, appearances=switched
    )
    assert player_eligible_for_nation(
        player, 20, season=2002, mode="cooldown", param=1, appearances=switched
    )


def test_lifetime_locks_the_first_nation() -> None:
    player = _player()
    assert player_eligible_for_nation(player, 10, season=2000, mode="lifetime")
    assert player_eligible_for_nation(player, 20, season=2000, mode="lifetime")
    appearances = [(20, 2000, 1)]
    assert player_eligible_for_nation(player, 20, season=2005, mode="lifetime", appearances=appearances)
    assert not player_eligible_for_nation(player, 10, season=2005, mode="lifetime", appearances=appearances)


def test_until_age_allows_same_year_switches_then_locks_the_last_nation() -> None:
    young = _player(age=24)
    appearances = [(10, 2000, 1)]
    assert player_eligible_for_nation(
        young, 20, season=2000, mode="until_age", param=25, appearances=appearances
    )
    older = _player(age=25)
    assert player_eligible_for_nation(older, 10, season=2004, mode="until_age", param=25)
    assert player_eligible_for_nation(older, 20, season=2004, mode="until_age", param=25)
    last = [(10, 2000, 1), (20, 2002, 2)]
    assert player_eligible_for_nation(
        older, 20, season=2004, mode="until_age", param=25, appearances=last
    )
    assert not player_eligible_for_nation(
        older, 10, season=2004, mode="until_age", param=25, appearances=last
    )


def test_max_switches_counts_consecutive_nt_seasons_and_zero_matches_lifetime() -> None:
    player = _player()
    first = [(10, 2000, 1)]
    # Same season is not a switch, so the other nation is still open.
    assert player_eligible_for_nation(
        player, 20, season=2000, mode="max_switches", param=1, appearances=first
    )
    both_same_year = [(10, 2000, 1), (20, 2000, 2)]
    assert player_eligible_for_nation(
        player, 10, season=2001, mode="max_switches", param=1, appearances=both_same_year
    )
    # 2000's nation is the first cup (10). 2001 for 20 is the one allowed switch.
    switched = [(10, 2000, 1), (20, 2001, 3)]
    assert not player_eligible_for_nation(
        player, 10, season=2002, mode="max_switches", param=1, appearances=switched
    )
    assert player_eligible_for_nation(
        player, 20, season=2002, mode="max_switches", param=1, appearances=switched
    )

    lifetime = [(10, 2000, 1)]
    for mode, param in (("lifetime", None), ("max_switches", 0)):
        assert player_eligible_for_nation(player, 10, season=2003, mode=mode, param=param, appearances=lifetime)
        assert not player_eligible_for_nation(
            player, 20, season=2003, mode=mode, param=param, appearances=lifetime
        )


def test_player_page_states_the_lock_and_keeps_both_nations() -> None:
    birth = Nation(id=10, name="Dominican Republic", abbreviation="DR", baseball_quality=5, population=1)
    heritage = Nation(id=20, name="USA", abbreviation="USA", baseball_quality=6, population=1)
    player = _player(age=26)
    payload = player_payload(
        player,
        nation=birth,
        secondary_nation=heritage,
        season=2001,
        nt_mode="cooldown",
        nt_param=1,
        nt_appearances=[(10, 2000, 1)],
    )
    assert [entry["name"] for entry in payload["nationalities"]] == ["Dominican Republic", "USA"]
    assert payload["nt_lock_label"] == "DR until 2002"
    by_name = {row["name"]: row["available"] for row in payload["eligible_nts"]}
    assert by_name["Dominican Republic"] is True
    assert by_name["USA"] is False

    life = player_payload(
        player,
        nation=birth,
        secondary_nation=heritage,
        season=2001,
        nt_mode="lifetime",
        nt_appearances=[(10, 2000, 1)],
    )
    assert life["nt_lock_label"] == "lifetime lock"
    assert [entry["name"] for entry in life["nationalities"]] == ["Dominican Republic", "USA"]

    switches = player_payload(
        player,
        nation=birth,
        secondary_nation=heritage,
        season=2002,
        nt_mode="max_switches",
        nt_param=1,
        nt_appearances=[(10, 2000, 1), (20, 2001, 2)],
    )
    assert switches["nt_lock_label"] == "1 of 1 switches used"
    labels = {10: "DR", 20: "USA"}
    assert (
        describe_nt_lock(
            _player(age=22),
            mode="until_age",
            param=25,
            season=2000,
            appearances=[],
            nation_labels=labels,
        )
        == "Free to switch until age 25"
    )


def test_bad_cooldown_is_rejected() -> None:
    db = SessionLocal()
    try:
        with pytest.raises(ValueError):
            set_nt_switch_policy(db, "cooldown", 0, param_set=True)
    finally:
        db.rollback()
        db.close()


def test_pool_and_log_follow_the_selected_mode() -> None:
    db = SessionLocal()
    try:
        meta = db.get(WorldMeta, 1)
        if meta is None:
            meta = WorldMeta(id=1, name="Switch World", kind="save", one_nt_per_year=True)
            db.add(meta)
            db.flush()
        state = db.get(CurrentSeasonState, 1)
        if state is None:
            state = CurrentSeasonState(id=1, season=2000, current_phase="league")
            db.add(state)
            db.flush()
        season = int(state.season)

        birth = Nation(name="Switchland", abbreviation="SL", baseball_quality=4, population=1)
        heritage = Nation(name="Heritageia", abbreviation="HE", baseball_quality=4, population=1)
        db.add_all([birth, heritage])
        db.flush()
        player = _player(
            name="Pool Switch",
            nation_id=birth.id,
            secondary_nation_id=heritage.id,
            age=24,
        )
        db.add(player)
        db.flush()
        birth_team = get_or_create_national_team(db, birth)
        heritage_team = get_or_create_national_team(db, heritage)

        set_one_nt_per_year(db, False)
        assert policy_from_meta(db.get(WorldMeta, 1))[0] == "off"
        assert any(row.id == player.id for row in active_players_for_team(db, birth_team))
        assert any(row.id == player.id for row in active_players_for_team(db, heritage_team))

        set_one_nt_per_year(db, True)
        assert policy_from_meta(db.get(WorldMeta, 1))[0] == "season"
        assert record_nt_lineup_appearance(db, player, birth.id, season) is True
        db.refresh(player)
        assert player.nt_locked_nation_id == birth.id
        assert player.nt_lock_season == season
        assert db.scalar(
            select(NationalTeamAppearance).where(
                NationalTeamAppearance.player_id == player.id,
                NationalTeamAppearance.nation_id == birth.id,
                NationalTeamAppearance.season == season,
            )
        ) is not None
        assert all(row.id != player.id for row in active_players_for_team(db, heritage_team))

        set_nt_switch_policy(db, "cooldown", 1, param_set=True)
        # The year-lock columns still describe this season, and the log anchors the cooldown.
        assert all(row.id != player.id for row in active_players_for_team(db, heritage_team))
        released = release_nt_year_locks(db, season + 1)
        assert released == 0
        state.season = season + 1
        db.flush()
        assert all(row.id != player.id for row in active_players_for_team(db, heritage_team))
        state.season = season + 2
        db.flush()
        assert any(row.id == player.id for row in active_players_for_team(db, heritage_team))

        set_nt_switch_policy(db, "lifetime")
        assert all(row.id != player.id for row in active_players_for_team(db, heritage_team))
        assert any(row.id == player.id for row in active_players_for_team(db, birth_team))
    finally:
        db.rollback()
        db.close()
