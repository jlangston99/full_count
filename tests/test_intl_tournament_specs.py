"""FILE GUIDE
This file checks that every major international tournament is seeded correctly
and that each tournament template (Euro, World Cup, WBC, MAC, etc.) has the
right group sizes, bracket formats, advancement counts, and seeding rules.
"""

from __future__ import annotations

from sqlalchemy import select

from backend.database import SessionLocal
from backend.models import QualifierSpot, Tournament, TournamentStage
from backend.seed import seed_database
from backend.seed_data import (
    AFRC_ADVANCE_PER_GROUP,
    AFRC_BRACKET_TEAMS,
    BIG_TEN_FINAL_GAMES,
    BIG_TEN_FINAL_HANDICAP_WINS,
    EURO_ADVANCE_PER_GROUP,
    EURO_AUTO_ADVANCE_PER_GROUP,
    EURO_BRACKET_TEAMS,
    EURO_ENTRY_BY_FINISH,
    EURO_PLAY_IN_BOTTOM_RANKS,
    EURO_PLAY_IN_MIDDLE_RANKS,
    EURO_PLAY_IN_TEAMS,
    EURO_WINNERS_SEEDS,
    MAC_BRACKET_TEAMS,
    MAC_STAGE1_ADVANCE_PER_POOL,
    MAC_STAGE2_ADVANCE_PER_POOL,
    PIL_BRACKET_TEAMS,
    PIL_DIRECT_ADVANCE,
    PIL_GROUP_NATIONS,
    PIL_WILDCARD_ADVANCE,
    PIL_WILDCARD_RANK,
    USAP_ADVANCE,
    USAP_BRACKET_TEAMS,
    USAP_ENTRY_BY_FINISH,
    USAP_WINNERS_SEEDS,
    WBC_POOL_ADVANCE,
    WORLD_CUP_BRACKET_TEAMS,
    WAC_PLAY_IN_BYES,
    afrc_spec,
    amrc_spec,
    big_ten_spec,
    middle_america_cup_spec,
    pacific_international_league_spec,
    the_euro_spec,
    united_southern_american_pennant_spec,
    wac_spec,
    wbc_spec,
    world_cup_spec,
    olympics_spec,
    OLYMPICS_BRACKET_TEAMS,
)


# ---------------------------------------------------------------------------
# Seeded tournaments in the database
# ---------------------------------------------------------------------------

def test_seeded_international_tournaments_exist() -> None:
    """After a forced seed, every major international tournament should exist with national teams."""
    seed_database(force=True)
    db = SessionLocal()
    try:
        expected = [
            "EURO",
            "AFRC",
            "WAC",
            "AMRC",
            "PIL",
            "BT",
            # "WC" gated out until redesigned for 256 nations (SIM-11)
            "MAC",
            "USAP",
            "WBC",
        ]
        for abbr in expected:
            tournament = db.scalar(select(Tournament).where(Tournament.abbreviation == abbr))
            # Plain: each abbreviation (EURO, WBC, etc.) must be present after seeding
            assert tournament is not None, f"Missing tournament {abbr}"
            assert tournament.team_source == "national"
            assert len(tournament.stages) >= 1
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Individual tournament template specs
# ---------------------------------------------------------------------------

def test_world_cup_recurs_every_two_years() -> None:
    """The World Cup should repeat every two years during international phase I."""
    from backend.tournament_recurrence import occurs_in_season

    spec = world_cup_spec()
    assert spec["recurrence_years"] == 2
    assert spec["phase"] == "intl_phase_i"
    assert occurs_in_season(2000, anchor_season=2000, recurrence_years=2, is_recurring=True)
    assert not occurs_in_season(2001, anchor_season=2000, recurrence_years=2, is_recurring=True)
    assert occurs_in_season(2002, anchor_season=2000, recurrence_years=2, is_recurring=True)


def test_olympics_256_bo1_random_fixed_bracket_every_four_years() -> None:
    """Olympics is an all-nations BO1 single-elim with random draw, no reseed, every 4 years."""
    from backend.tournament_recurrence import occurs_in_season

    spec = olympics_spec()
    assert spec["abbreviation"] == "OLY"
    assert spec["type"] == "international"
    assert spec["team_source"] == "national"
    assert spec["phase"] == "intl_phase_i"
    assert spec["recurrence_years"] == 4
    assert spec["prestige"] == 10
    assert spec["entry_config"] == {"source": "all_nations", "draw": "flat"}
    assert len(spec["stages"]) == 1
    bracket = spec["stages"][0]
    assert bracket["format"] == "single_elim"
    assert bracket["config"]["team_count"] == OLYMPICS_BRACKET_TEAMS == 256
    assert bracket["config"]["default_games"] == 1
    assert bracket["config"]["seeding"]["initial"] == "random"
    assert bracket["config"]["seeding"]["reseed_each_round"] is False
    assert occurs_in_season(2000, anchor_season=2000, recurrence_years=4, is_recurring=True)
    assert not occurs_in_season(2001, anchor_season=2000, recurrence_years=4, is_recurring=True)
    assert not occurs_in_season(2002, anchor_season=2000, recurrence_years=4, is_recurring=True)
    assert occurs_in_season(2004, anchor_season=2000, recurrence_years=4, is_recurring=True)


def test_the_euro_three_stage_play_in_config() -> None:
    """The Euro should run groups, cross-group play-in, then a 16-team split double-elim."""
    spec = the_euro_spec()
    group_stage, play_in_stage, bracket_stage = spec["stages"]
    assert len(spec["stages"]) == 3
    assert group_stage["config"]["games_per_pair"] == 1
    assert group_stage["advancement_rules"][0]["spots"] == EURO_AUTO_ADVANCE_PER_GROUP == 4
    play_in_rank_rules = [
        rule for rule in group_stage["advancement_rules"][1:] if rule["qualifier_type"] == "rank_n"
    ]
    assert len(play_in_rank_rules) == len(EURO_PLAY_IN_MIDDLE_RANKS) + len(EURO_PLAY_IN_BOTTOM_RANKS)
    assert {rule["spots"] for rule in play_in_rank_rules} == set(
        EURO_PLAY_IN_MIDDLE_RANKS + EURO_PLAY_IN_BOTTOM_RANKS
    )
    assert play_in_stage["format"] == "single_elim"
    play_in_config = play_in_stage["config"]
    assert play_in_config["team_count"] == EURO_PLAY_IN_TEAMS == 16
    assert play_in_config["pairing"] == "cross_group_play_in"
    assert play_in_config["middle_ranks"] == EURO_PLAY_IN_MIDDLE_RANKS
    assert play_in_config["bottom_ranks"] == EURO_PLAY_IN_BOTTOM_RANKS
    assert play_in_config["advance_after_round"] == 1
    assert play_in_config["default_games"] == 7
    assert play_in_stage["advancement_rules"][0]["qualifier_type"] == "round_winners"
    bracket_config = bracket_stage["config"]
    assert bracket_stage["format"] == "double_elim"
    assert bracket_config["team_count"] == EURO_BRACKET_TEAMS == 16
    assert bracket_config["winners_seeds"] == EURO_WINNERS_SEEDS == 8
    assert bracket_config["entry_by_finish"] == EURO_ENTRY_BY_FINISH
    assert EURO_ENTRY_BY_FINISH["1"] == "winners"
    assert EURO_ENTRY_BY_FINISH["4"] == "winners"
    assert "play_in_byes" not in bracket_config
    assert bracket_config["seeding"]["initial"] == "split_bracket"
    assert bracket_config["seeding"]["reseed_each_round"] is True
    assert EURO_ADVANCE_PER_GROUP == 12


def test_afrc_two_pool_single_elim() -> None:
    """Africa Regional Cup should use two pools feeding a 16-team single-elimination bracket."""
    spec = afrc_spec()
    group_stage, bracket_stage = spec["stages"]
    assert len(group_stage["config"]["groups"]) == 2
    assert group_stage["advancement_rules"][0]["spots"] == AFRC_ADVANCE_PER_GROUP == 8
    assert bracket_stage["format"] == "single_elim"
    assert bracket_stage["config"]["team_count"] == AFRC_BRACKET_TEAMS == 16
    assert bracket_stage["config"]["pairing"] == "cross_group_play_in"
    assert bracket_stage["config"]["middle_ranks"] == [1, 2, 3, 4]
    assert bracket_stage["config"]["bottom_ranks"] == [5, 6, 7, 8]
    assert bracket_stage["config"]["seeding"]["initial"] == "pool_rank"
    assert bracket_stage["config"]["seeding"]["reseed_each_round"] is False


def test_wac_play_in_byes_for_top_four() -> None:
    """West Asia Cup should give the top four seeds byes into a 12-team bracket."""
    spec = wac_spec()
    _, bracket_stage = spec["stages"]
    assert bracket_stage["config"]["team_count"] == 12
    assert bracket_stage["config"]["play_in_byes"] == WAC_PLAY_IN_BYES == 4
    assert bracket_stage["config"]["seeding"]["reseed_each_round"] is True


def test_amrc_random_first_round_draw() -> None:
    """Americas Regional Cup should use triple elimination with a random first-round draw."""
    spec = amrc_spec()
    bracket_stage = spec["stages"][0]
    assert bracket_stage["format"] == "triple_elim"
    assert bracket_stage["config"]["seeding"]["initial"] == "random"


def test_pil_wildcard_round_robin_into_sixteen_team_bo7_bracket() -> None:
    """PIL sends group 4th-placers to a wildcard round robin whose winner takes the 16th seed."""
    spec = pacific_international_league_spec()
    assert len(PIL_GROUP_NATIONS) == 5
    group_stage, wildcard_stage, bracket_stage = spec["stages"]
    assert len(group_stage["config"]["groups"]) == 5
    top_rule, wildcard_rule = group_stage["advancement_rules"]
    assert top_rule["qualifier_type"] == "top_n"
    assert top_rule["spots"] == PIL_DIRECT_ADVANCE == 3
    assert top_rule["to_stage"] == 3
    assert wildcard_rule["qualifier_type"] == "rank_n"
    assert wildcard_rule["spots"] == PIL_WILDCARD_RANK == 4
    assert wildcard_rule["to_stage"] == 2
    assert wildcard_stage["format"] == "round_robin"
    assert wildcard_stage["advancement_rules"][0]["spots"] == PIL_WILDCARD_ADVANCE == 1
    assert wildcard_stage["advancement_rules"][0]["to_stage"] == 3
    assert bracket_stage["format"] == "single_elim"
    assert bracket_stage["config"]["team_count"] == PIL_BRACKET_TEAMS == 16
    assert bracket_stage["config"]["default_games"] == 7
    assert bracket_stage["config"]["seeding"]["initial"] == "last_round"


def test_big_ten_triple_round_robin_final() -> None:
    """Big Ten plays triple round-robin groups then a BO7 final with a 1-0 head start."""
    spec = big_ten_spec()
    group_stage, final_stage = spec["stages"]
    assert group_stage["config"]["games_per_pair"] == 3
    assert final_stage["config"]["team_count"] == 2
    assert final_stage["config"]["default_games"] == BIG_TEN_FINAL_GAMES == 7
    assert final_stage["config"]["higher_seed_series_handicap"] == BIG_TEN_FINAL_HANDICAP_WINS == 1


# ---------------------------------------------------------------------------
# WBC and World Cup wiring
# ---------------------------------------------------------------------------

def test_wbc_qualifier_spots_wired_on_seed() -> None:
    """Seeding should connect WBC qualifier spots to regional winners (WC berth deferred)."""
    seed_database(force=True)
    db = SessionLocal()
    try:
        wbc = db.scalar(select(Tournament).where(Tournament.abbreviation == "WBC"))
        assert wbc is not None
        assert wbc.phase == "intl_phase_iii"

        spots = list(
            db.scalars(select(QualifierSpot).where(QualifierSpot.target_tournament_id == wbc.id)).all()
        )
        # 8 regional winners + defending champion (World Cup berth gated out in SIM-11).
        assert len(spots) == 9
        assert any(spot.qualifier_type == "defending_champion" for spot in spots)
        winner_sources = {
            spot.source_tournament_id
            for spot in spots
            if spot.qualifier_type == "tournament_winner"
        }
        assert len(winner_sources) == 8

        pool_stage = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == wbc.id,
                TournamentStage.stage_number == 1,
            )
        )
        assert pool_stage is not None
        assert pool_stage.config["games_per_pair"] == 3
        assert wbc_spec()["stages"][0]["advancement_rules"][0]["spots"] == WBC_POOL_ADVANCE == 4
    finally:
        db.close()


def test_world_cup_bracket_size() -> None:
    """World Cup funnels all nations through five stages into a 64-team final bracket."""
    from backend.seed_data import (
        WORLD_CUP_GROUP_COUNT,
        WORLD_CUP_STAGE1_DIRECT_RANKS,
        WORLD_CUP_STAGE1_PLAYIN_RANKS,
        WORLD_CUP_STAGE2_GROUP_COUNT,
        WORLD_CUP_STAGE2_PLAYIN_RANKS,
        WORLD_CUP_STAGE3_BRACKETS,
        WORLD_CUP_STAGE3_TEAMS,
        WORLD_CUP_STAGE4_ADVANCE,
    )

    spec = world_cup_spec()
    assert len(spec["stages"]) == 5
    stage1, stage2, stage3, stage4, stage5 = spec["stages"]

    assert len(stage1["config"]["groups"]) == WORLD_CUP_GROUP_COUNT == 19
    assert stage1["advancement_rules"][0]["spots"] == WORLD_CUP_STAGE1_DIRECT_RANKS == 3
    assert stage1["advancement_rules"][0]["to_stage"] == 5
    rank_rules = [rule for rule in stage1["advancement_rules"] if rule["qualifier_type"] == "rank_n"]
    assert [rule["spots"] for rule in rank_rules] == WORLD_CUP_STAGE1_PLAYIN_RANKS
    assert all(rule["to_stage"] == 2 for rule in rank_rules)

    assert len(stage2["config"]["groups"]) == WORLD_CUP_STAGE2_GROUP_COUNT == 3
    assert stage2["advancement_rules"][0]["spots"] == 1
    assert stage2["advancement_rules"][0]["to_stage"] == 5
    stage2_ranks = [rule for rule in stage2["advancement_rules"] if rule["qualifier_type"] == "rank_n"]
    assert [rule["spots"] for rule in stage2_ranks] == WORLD_CUP_STAGE2_PLAYIN_RANKS

    assert stage3["format"] == "double_elim"
    assert stage3["config"]["team_count"] == WORLD_CUP_STAGE3_TEAMS == 24
    assert stage3["config"]["independent_bracket_count"] == WORLD_CUP_STAGE3_BRACKETS == 6
    assert stage3["config"]["teams_per_bracket"] == 4
    assert stage3["config"]["opening_seed_allocation"] == "world_cup_pots"
    assert stage3["config"]["seeding"]["initial"] == "last_round"
    assert stage3["config"]["seeding"]["reseed_each_round"] is False
    assert stage3["advancement_rules"][0]["qualifier_type"] == "winner"
    assert stage3["advancement_rules"][0]["spots"] == 6
    assert stage3["advancement_rules"][0]["to_stage"] == 4

    assert stage4["format"] == "round_robin"
    assert stage4["advancement_rules"][0]["spots"] == WORLD_CUP_STAGE4_ADVANCE == 4
    assert stage4["advancement_rules"][0]["to_stage"] == 5

    assert stage5["config"]["team_count"] == WORLD_CUP_BRACKET_TEAMS == 64


def test_amrc_and_wac_formats() -> None:
    """Americas Regional uses triple-elim; West Asia uses one group then a 12-team bracket."""
    amrc = amrc_spec()
    assert amrc["stages"][0]["format"] == "triple_elim"
    assert amrc["stages"][0]["config"]["team_count"] == 4

    wac = wac_spec()
    assert len(wac["stages"][0]["config"]["groups"]) == 1
    assert wac["stages"][1]["config"]["team_count"] == 12


def test_mac_three_stage_all_winners_double_elim() -> None:
    """Middle America Cup: opening pools → final groups → 8-team double-elim (all start in winners)."""
    spec = middle_america_cup_spec()
    opening, final_groups, bracket = spec["stages"]
    assert len(opening["config"]["groups"]) == 2
    assert opening["config"]["games_per_pair"] == 2
    assert opening["advancement_rules"][0]["spots"] == MAC_STAGE1_ADVANCE_PER_POOL == 12
    assert len(final_groups["config"]["groups"]) == 4
    assert final_groups["config"]["games_per_pair"] == 3
    assert final_groups["advancement_rules"][0]["spots"] == MAC_STAGE2_ADVANCE_PER_POOL == 2
    assert bracket["format"] == "double_elim"
    assert bracket["config"]["team_count"] == MAC_BRACKET_TEAMS == 8
    assert "winners_seeds" not in bracket["config"]
    assert "entry_by_finish" not in bracket["config"]
    assert bracket["config"]["seeding"]["initial"] == "last_round"


def test_usap_single_pool_split_double_elim() -> None:
    """USAP uses one pool feeding an eight-team split double-elimination bracket."""
    spec = united_southern_american_pennant_spec()
    group_stage, bracket = spec["stages"]
    assert len(group_stage["config"]["groups"]) == 1
    assert group_stage["config"]["games_per_pair"] == 2
    assert group_stage["advancement_rules"][0]["spots"] == USAP_ADVANCE == 8
    assert bracket["format"] == "double_elim"
    assert bracket["config"]["team_count"] == USAP_BRACKET_TEAMS == 8
    assert bracket["config"]["winners_seeds"] == USAP_WINNERS_SEEDS == 4
    assert USAP_ENTRY_BY_FINISH["4"] == "winners"
    assert USAP_ENTRY_BY_FINISH["5"] == "losers"
