"""FILE GUIDE
SIM-301 rule pack v3: defaults leave leagues unchanged; roster caps, count
scales, pitch-change gates, drop-third-strike, defense shapes, and constant park.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.main import app
from backend.rule_pack import (
    RulePackError,
    count_outcome_scales,
    default_rule_pack,
    field_slots_for_shape,
    overlay_pack,
    pack_to_dict,
    parse_rule_value,
)
from backend.roster_limits import (
    RosterCounts,
    RosterLimitError,
    choose_list_for_new_player,
    validate_minimums,
    validate_roster_addition,
)
from backend.sim import manager_ai
from backend.sim.engine import PitchingStaffState, LineupEntry, resolve_pa


client = TestClient(app)


def test_sim301_defaults_match_pre_existing_behavior() -> None:
    pack = default_rule_pack()
    data = pack_to_dict(pack)
    assert data["roster_limit_mode"] == "total"
    assert data["active_roster_min"] == 0
    assert data["active_roster_max"] == 0
    assert data["active_pitchers_min"] == 0
    assert data["active_pitchers_max"] == 0
    assert data["active_hitters_min"] == 0
    assert data["active_hitters_max"] == 0
    assert data["reserve_roster_max"] == 0
    assert data["constant_ballpark"] is False
    assert data["league_ballpark_id"] is None
    assert data["balls_for_walk"] == 4
    assert data["strikes_for_strikeout"] == 3
    assert data["max_pitches_per_game"] == 0
    assert data["min_batters_faced"] == 0
    assert data["pitcher_reentry"] == "banned"
    assert data["lose_dh_when_starter_leaves"] is False
    assert data["drop_third_strike"] is False
    assert data["defense_shape"] == "standard"
    walk_scale, k_scale = count_outcome_scales(pack)
    assert walk_scale == 1.0
    assert k_scale == 1.0


def test_sim301_count_scales_and_ranges() -> None:
    assert parse_rule_value("balls_for_walk", 3) == 3
    assert parse_rule_value("strikes_for_strikeout", 2) == 2
    try:
        parse_rule_value("balls_for_walk", 7)
        assert False, "expected range error"
    except RulePackError:
        pass
    walk_scale, k_scale = count_outcome_scales(replace(default_rule_pack(), balls_for_walk=2, strikes_for_strikeout=2))
    assert walk_scale == 2.0
    assert k_scale == 1.5


def test_sim301_constant_ballpark_requires_id() -> None:
    try:
        overlay_pack(default_rule_pack(), {"constant_ballpark": True})
        assert False, "expected park id required"
    except RulePackError:
        pass
    pack = overlay_pack(default_rule_pack(), {"constant_ballpark": True, "league_ballpark_id": 12})
    assert pack.constant_ballpark is True
    assert pack.league_ballpark_id == 12


def test_sim301_defense_shapes() -> None:
    assert field_slots_for_shape("standard") == ("C", "1B", "2B", "3B", "SS", "LF", "CF", "RF")
    assert len(field_slots_for_shape("four_outfield")) == 8
    assert "LCF" in field_slots_for_shape("four_outfield")
    assert "4B" in field_slots_for_shape("five_infield")
    assert "CF" not in field_slots_for_shape("five_infield")

    players = [SimpleNamespace(id=i, position=pos) for i, pos in enumerate(["C", "1B", "2B", "SS", "LF", "CF", "RF", "DH"], start=1)]
    mapped = manager_ai.assign_defensive_positions(players, uses_dh=True, pitcher=None, defense_shape="four_outfield")
    slots = set(mapped.values())
    assert "DH" in slots
    assert "LCF" in slots or "RCF" in slots


def test_sim301_roster_caps_reject_over_max() -> None:
    pack = replace(default_rule_pack(), roster_limit_mode="total", active_roster_max=2, reserve_roster_max=1)
    counts = RosterCounts(active_total=2, active_pitchers=1, active_hitters=1, reserve_total=0)
    try:
        validate_roster_addition(pack, counts, roster_list="active", as_pitcher=True)
        assert False, "expected active cap"
    except RosterLimitError:
        pass
    assert choose_list_for_new_player(pack, counts, as_pitcher=False) == "reserve"
    full = RosterCounts(active_total=2, active_pitchers=1, active_hitters=1, reserve_total=1)
    try:
        choose_list_for_new_player(pack, full, as_pitcher=True)
        assert False, "expected both lists full"
    except RosterLimitError:
        pass


def test_sim301_roster_minimums_report_only() -> None:
    pack = replace(default_rule_pack(), active_roster_min=18)
    problems = validate_minimums(pack, RosterCounts(active_total=10))
    assert problems
    assert validate_minimums(default_rule_pack(), RosterCounts(active_total=0)) == []


def test_sim301_min_batters_faced_blocks_voluntary_change() -> None:
    starter = LineupEntry(player=SimpleNamespace(id=1, name="Starter", position="SP"), skills=SimpleNamespace(overall=50, stamina=50), stats=SimpleNamespace())
    reliever = LineupEntry(player=SimpleNamespace(id=2, name="Reliever", position="RP"), skills=SimpleNamespace(overall=55, stamina=40), stats=SimpleNamespace())
    staff = PitchingStaffState(team=SimpleNamespace(id=1), current=starter, bullpen=[reliever])
    staff.rule_pack = replace(default_rule_pack(), min_batters_faced=3)
    staff.batters_faced[1] = 1
    assert staff.maybe_change_pitcher(inning=5, score_diff=-4) is None
    staff.batters_faced[1] = 3
    # Even with BF met, AI may still keep the pitcher; force via pitch cap path.
    staff.rule_pack = replace(default_rule_pack(), min_batters_faced=3, max_pitches_per_game=1)
    staff.outs_recorded[1] = 9
    staff.hits_allowed[1] = 5
    staff.walks_allowed[1] = 5
    changed = staff.maybe_change_pitcher(inning=5, score_diff=0)
    assert changed is not None
    assert changed.player.id == 2


def test_sim301_pitcher_reentry_returns_outgoing() -> None:
    starter = LineupEntry(player=SimpleNamespace(id=1, name="Starter", position="SP"), skills=SimpleNamespace(overall=50, stamina=50), stats=SimpleNamespace())
    reliever = LineupEntry(player=SimpleNamespace(id=2, name="Reliever", position="RP"), skills=SimpleNamespace(overall=55, stamina=40), stats=SimpleNamespace())
    staff = PitchingStaffState(team=SimpleNamespace(id=1), current=starter, bullpen=[reliever])
    staff.rule_pack = replace(default_rule_pack(), pitcher_reentry="allowed", max_pitches_per_game=1)
    staff.outs_recorded[1] = 12
    staff.hits_allowed[1] = 8
    staff.walks_allowed[1] = 8
    staff.maybe_change_pitcher(inning=6, score_diff=0)
    assert any(entry.player.id == 1 for entry in staff.bullpen)


def test_sim301_catalog_includes_new_keys() -> None:
    response = client.get("/api/world/rule-pack")
    assert response.status_code == 200, response.text
    pack = response.json()["pack"]
    assert pack["balls_for_walk"] == 4
    assert pack["defense_shape"] == "standard"
    assert pack["pitcher_reentry"] == "banned"
    assert pack["active_roster_max"] == 0


def test_sim301_resolve_pa_defaults_still_roll() -> None:
    batter = SimpleNamespace(eye=50, contact=50, power=50)
    pitcher = {"velocity": 50.0, "control": 50.0, "stuff": 50.0, "stamina": 50.0, "defense": 50.0}
    import random

    rng = random.Random(0)
    outcome = resolve_pa(batter, pitcher, 0.7, rng)
    assert outcome in {"walk", "hbp", "strikeout", "out", "single", "double", "triple", "hr", "sf"}
