"""SIM-399: no-reseed fixed-path bracket advancement for large single-elim fields.

Olympics (256 teams) has 128 R1 slots. Lexicographic sort of ``R1-M*`` keys
puts M10 before M2 and mis-pairs later rounds even when reseed_each_round=False.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.sim.playoff_bracket import bracket_slot_sort_key
from backend.sim.tournament_engine import (
    _collect_round_winners,
    _initialize_bracket_round,
    initialize_stage,
)


def test_bracket_slot_sort_key_orders_match_index_numerically() -> None:
    slots = [f"R1-M{index}" for index in range(1, 17)]
    assert sorted(slots)[1] == "R1-M10"
    assert [slot for slot in sorted(slots, key=bracket_slot_sort_key)] == slots
    assert bracket_slot_sort_key("W-R2-M2") < bracket_slot_sort_key("W-R2-M10")
    assert bracket_slot_sort_key("B0-W-R1-M2") < bracket_slot_sort_key("B0-W-R1-M10")


def test_olympics_style_no_reseed_r2_follows_fixed_feeder_lanes() -> None:
    """32-team SE (16 R1 slots) with reseed off: R2-M5 is winners of R1-M9 + R1-M10.

    SIM-464: R1 uses NCAA locked geometry, so a favorites sweep yields 1v16 in
    R2-M1 (not 1v2). Lex-sort fix still requires R2-M5 = M9+M10 feeders.
    """
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(32)).all())
        assert len(teams) == 32
        seed_by_team = {teams[index].id: index + 1 for index in range(32)}

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-399 Olympics-style Fixed Path",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Olympic Tournament",
                        "format": "single_elim",
                        "config": {
                            "team_count": 32,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "preserve_entry_seeds",
                                "reseed_each_round": False,
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        for seed, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()
        initialize_stage(db, stage.id)
        db.commit()
        db.refresh(stage)

        # Favorites win every initialized R1 slot (NCAA locked geometry).
        r1_meta = {
            slot: meta
            for slot, meta in ((stage.config or {}).get("slot_meta") or {}).items()
            if str(slot).startswith("R1-M")
        }
        assert len(r1_meta) == 16
        series_wins = {}
        for slot, meta in r1_meta.items():
            higher = meta["higher_seed_id"]
            lower = meta["lower_seed_id"]
            series_wins[slot] = {str(higher): 1, str(lower): 0}

        config = dict(stage.config or {})
        config["series_wins"] = series_wins
        stage.config = config
        stage.current_bracket_round = 1
        flag_modified(stage, "config")
        db.commit()

        winners = _collect_round_winners(db, stage, 1)
        winner_seeds = [seed_by_team[team.id] for team in winners]
        # NCAA R1 favorites: 1,16,8,9,4,13,5,12,2,15,7,10,3,14,6,11
        assert winner_seeds == [1, 16, 8, 9, 4, 13, 5, 12, 2, 15, 7, 10, 3, 14, 6, 11]

        _initialize_bracket_round(db, stage, 2, winners)
        db.commit()
        db.refresh(stage)

        slot_meta = (stage.config or {}).get("slot_meta") or {}
        r2_m1 = slot_meta.get("R2-M1") or {}
        r2_m5 = slot_meta.get("R2-M5") or {}
        # Fixed path: R2-M1 = R1-M1+M2 winners; R2-M5 = R1-M9+M10 (lex sort would
        # pair M1 with M10 into R2-M1 instead). NCAA: those are 1v16 and 2v15.
        assert {seed_by_team[r2_m1["higher_seed_id"]], seed_by_team[r2_m1["lower_seed_id"]]} == {1, 16}
        assert {seed_by_team[r2_m5["higher_seed_id"]], seed_by_team[r2_m5["lower_seed_id"]]} == {2, 15}
        assert {1, 2} != {
            seed_by_team[r2_m1["higher_seed_id"]],
            seed_by_team[r2_m1["lower_seed_id"]],
        }
    finally:
        db.close()


def test_reseed_on_still_pairs_1vn_not_fixed_lanes() -> None:
    """Sanity: reseed_each_round=True still re-pairs by remaining seed (1vN)."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        seed_by_team = {teams[index].id: index + 1 for index in range(8)}
        team_by_seed = {index + 1: teams[index].id for index in range(8)}

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-399 Reseed On Sanity",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "single_elim",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "preserve_entry_seeds",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        for seed, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=seed,
                    status="active",
                )
            )
        db.commit()
        initialize_stage(db, stage.id)
        db.commit()
        db.refresh(stage)

        # Upset-heavy: survivors are seeds 8,5,6,3 (not adjacent feeder pairs).
        config = dict(stage.config or {})
        config["series_wins"] = {
            "R1-M1": {str(team_by_seed[8]): 1, str(team_by_seed[1]): 0},
            "R1-M2": {str(team_by_seed[5]): 1, str(team_by_seed[4]): 0},
            "R1-M3": {str(team_by_seed[6]): 1, str(team_by_seed[3]): 0},
            "R1-M4": {str(team_by_seed[7]): 1, str(team_by_seed[2]): 0},
        }
        stage.config = config
        stage.current_bracket_round = 1
        flag_modified(stage, "config")
        db.commit()

        winners = _collect_round_winners(db, stage, 1)
        _initialize_bracket_round(db, stage, 2, winners)
        db.commit()
        db.refresh(stage)

        slot_meta = (stage.config or {}).get("slot_meta") or {}
        r2_m1 = slot_meta.get("R2-M1") or {}
        r2_m2 = slot_meta.get("R2-M2") or {}
        # 1vN among remaining seeds 5,6,7,8 → 5v8 and 6v7 (not feeder-adjacent).
        assert {seed_by_team[r2_m1["higher_seed_id"]], seed_by_team[r2_m1["lower_seed_id"]]} == {5, 8}
        assert {seed_by_team[r2_m2["higher_seed_id"]], seed_by_team[r2_m2["lower_seed_id"]]} == {6, 7}
    finally:
        db.close()
