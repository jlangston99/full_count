"""FILE GUIDE
This file checks how teams are placed into elimination brackets: split
brackets, interweaved pools, random draws, reseeding by seed number, and that
major international tournaments ship with the right seeding settings.
"""

from __future__ import annotations

from types import SimpleNamespace

from backend.seed_data import (
    afrc_spec,
    amrc_spec,
    bracket_seeding,
    league_playoff_bracket_config,
    pacific_international_league_spec,
    the_euro_spec,
    wac_spec,
    world_cup_spec,
)
from backend.sim.bracket_seeding import (
    assign_bracket_seeds_from_advances,
    format_pool_seed_label,
    order_teams_for_reseed,
    parse_bracket_seeding_config,
    uses_pool_seed_labels,
)


# ---------------------------------------------------------------------------
# Parsing legacy and explicit seeding configs
# ---------------------------------------------------------------------------

def test_parse_bracket_seeding_legacy_split_config() -> None:
    """Old split-bracket configs with winners/losers bands should parse as split_bracket."""
    config = {
        "entry_by_finish": {"1": "winners", "2": "losers"},
        "winners_seeds": 4,
    }
    parsed = parse_bracket_seeding_config(config)
    # Plain: entry_by_finish winners/losers implies a split bracket
    assert parsed.initial == "split_bracket"


def test_split_bracket_seed_map_three_band_middle() -> None:
    """SIM-362: entry_by_finish middle path gets seeds between winners and losers."""
    import random

    from backend.sim.bracket_seeding import BracketSeedingConfig, _split_bracket_seed_map

    entries = [
        SimpleNamespace(team_id=100 + rank, seed=None)
        for rank in range(1, 5)
    ]
    selected = [
        (entries[0], 1),
        (entries[1], 2),
        (entries[2], 3),
        (entries[3], 4),
    ]
    config = {
        "entry_by_finish": {"1": "winners", "2": "middle", "3": "losers", "4": "losers"},
        "winners_seeds": 4,
        "middle_seeds": 2,
    }
    seed_map = _split_bracket_seed_map(
        db=None,
        selected_with_rank=selected,
        config=config,
        start_seed=1,
        rng=random.Random(0),
        seeding=BracketSeedingConfig(
            initial="split_bracket",
            reseed_each_round=True,
            reseed_metric="entry_seed",
            shuffle_within_band=False,
            order_band_by_stage_record=False,
        ),
    )
    assert seed_map[101] == 1  # winners
    assert seed_map[102] == 5  # middle starts after winners_seeds
    assert seed_map[103] == 7  # losers after middle band
    assert seed_map[104] == 8


def test_parse_bracket_seeding_legacy_interweave() -> None:
    """Cross-pool interweave settings should parse as interweave seeding."""
    parsed = parse_bracket_seeding_config({"cross_pool_seeding": "interweave"})
    assert parsed.initial == "interweave"


def test_parse_bracket_seeding_explicit_random() -> None:
    """An explicit random seeding block should parse as random."""
    parsed = parse_bracket_seeding_config({"seeding": bracket_seeding(initial="random")})
    assert parsed.initial == "random"


def test_pool_rank_seed_label_uses_group_letter() -> None:
    """Dual-pool configs should expose A1/B8 style labels from entry_pool_groups."""
    pool_rank_config = {
        "entry_pool_groups": {"10": "A", "20": "B"},
        "seeding": {"initial": "pool_rank"},
    }
    assert format_pool_seed_label(1, 10, pool_rank_config) == "A1"
    assert format_pool_seed_label(8, 20, pool_rank_config) == "B8"
    assert format_pool_seed_label(1, 10, {}) is None

    cross_group_config = {
        "entry_pool_groups": {"20": "B"},
        "pairing": "cross_group_play_in",
    }
    assert format_pool_seed_label(8, 20, cross_group_config) == "B8"


def test_last_round_seed_label_uses_pool_finish_instead_of_global_seed() -> None:
    """Pool finish bands show group-place labels even though their bracket seeds are unique."""
    config = {
        "entry_pool_groups": {"10": "A", "20": "B"},
        "entry_pool_ranks": {"10": 1, "20": 2},
        "seeding": bracket_seeding(initial="last_round"),
    }
    assert format_pool_seed_label(1, 10, config) == "A1"
    assert format_pool_seed_label(7, 20, config) == "B2"
    assert uses_pool_seed_labels(config) is True


def test_pool_seed_label_prefers_recorded_pool_rank() -> None:
    """When pool ranks are stored, labels use finish-in-group not remapped seeds."""
    config = {
        "entry_pool_groups": {"10": "A"},
        "entry_pool_ranks": {"10": 1},
        "seeding": {"initial": "pool_rank"},
    }
    # Plain: bracket seed may differ; label still reflects pool finish A1.
    assert format_pool_seed_label(99, 10, config) == "A1"


# ---------------------------------------------------------------------------
# Seed assignment and reseeding order
# ---------------------------------------------------------------------------

def test_last_round_assigns_by_finish_rank_bands() -> None:
    """Teams advancing from the last pool round should land in seeds by their finish rank."""
    entries = [
        (SimpleNamespace(team_id=10, seed=1), 1),
        (SimpleNamespace(team_id=11, seed=2), 1),
        (SimpleNamespace(team_id=12, seed=3), 2),
    ]
    from_stage = SimpleNamespace(tournament_id=1)
    to_stage = SimpleNamespace(id=2)
    config = {"seeding": bracket_seeding(initial="last_round", shuffle_within_band=False)}
    seed_map = assign_bracket_seeds_from_advances(
        db=None,  # type: ignore[arg-type]
        from_stage=from_stage,  # type: ignore[arg-type]
        to_stage=to_stage,  # type: ignore[arg-type]
        selected_with_rank=entries,  # type: ignore[arg-type]
        config=config,
    )
    # Plain: three teams should get seeds 1, 2, and 3 with the 2nd-place finisher on seed 3
    assert set(seed_map.values()) == {1, 2, 3}
    assert seed_map[12] == 3
    # No group identifiers are available in this test, so there is nothing to label.
    assert "entry_pool_groups" not in config
    assert uses_pool_seed_labels(config) is True
    assert format_pool_seed_label(seed_map[10], 10, config) is None


def test_pool_rank_records_groups_for_labels() -> None:
    """pool_rank advancement should keep pool finish as seed and record group letters."""
    entries = [
        (SimpleNamespace(team_id=10, seed=1, group_id=None), 1),
        (SimpleNamespace(team_id=20, seed=2, group_id=None), 8),
    ]
    from_stage = SimpleNamespace(tournament_id=1)
    to_stage = SimpleNamespace(id=2)
    config = {
        "pairing": "cross_group_play_in",
        "seeding": bracket_seeding(initial="pool_rank", reseed_each_round=False),
        "entry_pool_groups": {"10": "A", "20": "B"},
    }
    seed_map = assign_bracket_seeds_from_advances(
        db=None,  # type: ignore[arg-type]
        from_stage=from_stage,  # type: ignore[arg-type]
        to_stage=to_stage,  # type: ignore[arg-type]
        selected_with_rank=entries,  # type: ignore[arg-type]
        config=config,
    )
    assert seed_map == {10: 1, 20: 8}
    assert uses_pool_seed_labels(config) is True
    assert format_pool_seed_label(1, 10, config) == "A1"
    assert format_pool_seed_label(8, 20, config) == "B8"


def test_pool_rank_uses_partner_placement_for_four_pools() -> None:
    entries = [
        (SimpleNamespace(team_id=group * 10 + rank, seed=None, group_id=group), rank)
        for group in range(4)
        for rank in range(1, 5)
    ]

    class FakeSession:
        def get(self, _model, group_id):
            return SimpleNamespace(name=f"Group {chr(ord('A') + group_id)}")

    config = {
        "seeding": {"initial": "pool_rank", "pool_placement": "POOL_PARTNER"},
    }
    seed_map = assign_bracket_seeds_from_advances(
        db=FakeSession(),  # type: ignore[arg-type]
        from_stage=SimpleNamespace(tournament_id=1),  # type: ignore[arg-type]
        to_stage=SimpleNamespace(id=2),  # type: ignore[arg-type]
        selected_with_rank=entries,  # type: ignore[arg-type]
        config=config,
    )
    assert len(set(seed_map.values())) == 16
    assert format_pool_seed_label(seed_map[1], 1, config) == "A1"
    assert format_pool_seed_label(seed_map[14], 14, config) == "B4"


def test_same_pool_sets_byes_and_pairs_remaining_finishes_within_pool() -> None:
    from backend.sim.playoff_bracket import play_in_first_round_pairings

    selected = [
        (SimpleNamespace(team_id=group * 10 + rank, seed=None, group_id=group), rank)
        for group in range(2)
        for rank in range(1, 4)
    ]

    class FakeSession:
        def get(self, _model, group_id):
            return SimpleNamespace(name=f"Group {chr(ord('A') + group_id)}")

    config = {
        "seeding": {"initial": "pool_rank", "pool_placement": "SAME_POOL"},
    }
    seed_map = assign_bracket_seeds_from_advances(
        db=FakeSession(),  # type: ignore[arg-type]
        from_stage=SimpleNamespace(tournament_id=1),  # type: ignore[arg-type]
        to_stage=SimpleNamespace(id=2),  # type: ignore[arg-type]
        selected_with_rank=selected,  # type: ignore[arg-type]
        config=config,
    )
    assert config["play_in_byes"] == 2
    entries = [
        SimpleNamespace(team_id=team_id, seed=seed)
        for team_id, seed in seed_map.items()
    ]
    teams = {team_id: SimpleNamespace(id=team_id) for team_id in seed_map}
    pairs = play_in_first_round_pairings(entries, teams, play_in_byes=2)  # type: ignore[arg-type]
    assert {frozenset((home.id, away.id)) for home, away in pairs} == {
        frozenset((2, 3)),
        frozenset((12, 13)),
    }


def test_club_power_is_used_for_advance_seeds(monkeypatch) -> None:
    from backend import club_power_ratings

    entries = [
        (SimpleNamespace(team_id=10, seed=None), 2),
        (SimpleNamespace(team_id=20, seed=None), 1),
    ]

    class FakeSession:
        def get(self, _model, team_id):
            return SimpleNamespace(id=team_id, name=f"Team {team_id}")

    monkeypatch.setattr(
        club_power_ratings,
        "rating_lookup",
        lambda _db: {10: {"power_rating": 1000}, 20: {"power_rating": 1200}},
    )
    seed_map = assign_bracket_seeds_from_advances(
        db=FakeSession(),  # type: ignore[arg-type]
        from_stage=SimpleNamespace(tournament_id=1),  # type: ignore[arg-type]
        to_stage=SimpleNamespace(id=2),  # type: ignore[arg-type]
        selected_with_rank=entries,  # type: ignore[arg-type]
        config={"seeding": {"initial": "club_power"}},
    )
    assert seed_map == {20: 1, 10: 2}


def test_pool_avoid_generalizes_to_eight_pools_without_duplicate_seed_slots() -> None:
    from backend.sim.playoff_bracket import cross_pool_interweave_seed_map

    selected = [
        (SimpleNamespace(team_id=group * 10 + rank, group_id=group), rank)
        for group in range(8)
        for rank in range(1, 5)
    ]
    seed_map = cross_pool_interweave_seed_map(selected, placement="POOL_AVOID")
    assert len(seed_map) == 32
    assert set(seed_map.values()) == set(range(1, 33))


def test_last_round_can_order_each_band_by_stage_record_then_run_diff() -> None:
    """World Cup-style bands use stage W-L, run differential, then random."""
    entries = [
        (SimpleNamespace(team_id=10, seed=1), 1),
        (SimpleNamespace(team_id=11, seed=2), 1),
        (SimpleNamespace(team_id=12, seed=3), 1),
        (SimpleNamespace(team_id=13, seed=4), 1),
        (SimpleNamespace(team_id=14, seed=5), 2),
    ]
    games = {
        1: SimpleNamespace(status="final", game_type="tournament", home_team_id=10, away_team_id=100, home_score=2, away_score=1),
        2: SimpleNamespace(status="final", game_type="tournament", home_team_id=10, away_team_id=101, home_score=2, away_score=1),
        3: SimpleNamespace(status="final", game_type="tournament", home_team_id=11, away_team_id=102, home_score=10, away_score=0),
        4: SimpleNamespace(status="final", game_type="tournament", home_team_id=12, away_team_id=103, home_score=4, away_score=1),
        5: SimpleNamespace(status="final", game_type="tournament", home_team_id=12, away_team_id=104, home_score=3, away_score=1),
        6: SimpleNamespace(status="final", game_type="tournament", home_team_id=13, away_team_id=105, home_score=2, away_score=1),
        7: SimpleNamespace(status="final", game_type="tournament", home_team_id=13, away_team_id=106, home_score=2, away_score=1),
    }

    class FakeScalars:
        def all(self):
            return [SimpleNamespace(game_id=game_id) for game_id in games]

    class FakeSession:
        def scalars(self, _query):
            return FakeScalars()

        def get(self, _model, game_id):
            return games.get(game_id)

    config = {
        "seeding": bracket_seeding(
            initial="last_round",
            order_band_by_stage_record=True,
        )
    }
    seed_map = assign_bracket_seeds_from_advances(
        db=FakeSession(),  # type: ignore[arg-type]
        from_stage=SimpleNamespace(tournament_id=1, id=7),  # type: ignore[arg-type]
        to_stage=SimpleNamespace(id=2),  # type: ignore[arg-type]
        selected_with_rank=entries,  # type: ignore[arg-type]
        config=config,
    )

    assert seed_map[12] == 1  # 2-0, +5
    assert {seed_map[10], seed_map[13]} == {2, 3}  # both 2-0, +2: random
    assert seed_map[11] == 4  # 1-0 ranks behind both 2-0 records despite +10
    assert seed_map[14] == 5  # the second-place band remains after first-place


def test_reseed_orders_by_entry_seed() -> None:
    """When reseeding each round by entry seed, lowest seed numbers should pair first."""
    teams = [
        SimpleNamespace(id=1, name="A", wins=0, losses=0),
        SimpleNamespace(id=2, name="B", wins=0, losses=0),
        SimpleNamespace(id=3, name="C", wins=0, losses=0),
        SimpleNamespace(id=4, name="D", wins=0, losses=0),
    ]

    class FakeScalars:
        def all(self):
            return [
                SimpleNamespace(team_id=1, seed=4),
                SimpleNamespace(team_id=2, seed=1),
                SimpleNamespace(team_id=3, seed=3),
                SimpleNamespace(team_id=4, seed=2),
            ]

    class FakeSession:
        def scalars(self, _query):
            return FakeScalars()

    stage = SimpleNamespace(tournament_id=1, id=5, current_bracket_round=2)
    config = {"seeding": bracket_seeding(reseed_each_round=True, reseed_metric="entry_seed")}
    ordered = order_teams_for_reseed(FakeSession(), stage, teams, config)  # type: ignore[arg-type]
    # Plain: order should follow entry seeds 1, 2, 3, 4
    assert [team.id for team in ordered] == [2, 4, 3, 1]


# ---------------------------------------------------------------------------
# Seeded tournament specs include seeding blocks
# ---------------------------------------------------------------------------

def test_seed_specs_include_explicit_seeding_blocks() -> None:
    """Major tournament templates should declare initial seeding mode and reseed behavior."""
    euro = the_euro_spec()["stages"][2]["config"]["seeding"]
    assert euro["initial"] == "split_bracket"
    assert euro["reseed_each_round"] is True

    afrc = afrc_spec()["stages"][1]["config"]["seeding"]
    assert afrc["initial"] == "pool_rank"
    assert afrc["reseed_each_round"] is False
    assert afrc_spec()["stages"][1]["config"]["default_games"] == 7
    assert afrc_spec()["stages"][1]["config"]["pairing"] == "cross_group_play_in"

    wac = wac_spec()["stages"][1]["config"]
    assert wac["default_games"] == 7
    assert wac["play_in_byes"] == 4
    assert wac["seeding"]["initial"] == "last_round"
    assert wac["seeding"]["reseed_each_round"] is True

    amrc = amrc_spec()["stages"][0]["config"]["seeding"]
    assert amrc["initial"] == "random"
    assert amrc["reseed_each_round"] is True

    world_cup = next(
        stage["config"]["seeding"]
        for stage in world_cup_spec()["stages"]
        if stage["name"] == "Final Bracket"
    )
    assert world_cup["initial"] == "last_round"
    assert world_cup["order_band_by_stage_record"] is True

    playoff = league_playoff_bracket_config()["seeding"]
    assert playoff["initial"] == "preserve_entry_seeds"
    assert playoff["reseed_each_round"] is True

    pil = pacific_international_league_spec()["stages"][2]["config"]
    assert pil["seeding"]["initial"] == "last_round"
    assert uses_pool_seed_labels(pil) is True
    assert pil.get("pairing") != "cross_group_play_in"

    gac_style = league_playoff_bracket_config(reseed_each_round=True)
    assert gac_style["seeding"]["reseed_each_round"] is True
