"""SIM-464: NCAA locked-bracket geometry when reseed_each_round is False."""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.sim.multi_elim_bracket import build_double_elim_blueprint
from backend.sim.playoff_bracket import (
    fixed_tree_bracket_pairings,
    locked_bracket_pairings,
    ncaa_bracket_seed_order,
    standard_bracket_pairings,
)
from backend.sim.tournament_engine import (
    _collect_round_winners,
    _initialize_bracket_round,
    initialize_stage,
)


def _team(seed: int) -> SimpleNamespace:
    return SimpleNamespace(id=seed, division_id=None, seed=seed)


def test_ncaa_bracket_seed_order_power_of_two() -> None:
    assert ncaa_bracket_seed_order(4) == [1, 4, 2, 3]
    assert ncaa_bracket_seed_order(8) == [1, 8, 4, 5, 2, 7, 3, 6]
    assert ncaa_bracket_seed_order(16) == [1, 16, 8, 9, 4, 13, 5, 12, 2, 15, 7, 10, 3, 14, 6, 11]


def test_locked_bracket_pairings_same_matchups_ncaa_slot_order() -> None:
    teams = [_team(seed) for seed in range(1, 9)]
    locked = [(a.id, b.id) for a, b in locked_bracket_pairings(teams)]  # type: ignore[arg-type]
    standard = [(a.id, b.id) for a, b in standard_bracket_pairings(teams)]  # type: ignore[arg-type]
    assert locked == [(1, 8), (4, 5), (2, 7), (3, 6)]
    assert set(locked) == set(standard)
    assert locked != standard


def test_favorites_sweep_fixed_tree_meets_in_final_only() -> None:
    """8-team locked R1 + adjacent fixed tree: favorites → R2 is 1v4 and 2v3."""
    teams = [_team(seed) for seed in range(1, 9)]
    r1 = locked_bracket_pairings(teams)  # type: ignore[arg-type]
    favorites = [higher for higher, _ in r1]
    r2 = fixed_tree_bracket_pairings(favorites)  # type: ignore[arg-type]
    assert {(a.id, b.id) for a, b in r2} == {(1, 4), (2, 3)}
    finalists = [higher for higher, _ in r2]
    final = fixed_tree_bracket_pairings(finalists)  # type: ignore[arg-type]
    assert [(a.id, b.id) for a, b in final] == [(1, 2)]


def test_double_elim_blueprint_wr1_uses_ncaa_seed_slots() -> None:
    blueprint = build_double_elim_blueprint(8)
    assert (blueprint.slots["W-R1-M1"].source_a.seed, blueprint.slots["W-R1-M1"].source_b.seed) == (1, 8)
    assert (blueprint.slots["W-R1-M2"].source_a.seed, blueprint.slots["W-R1-M2"].source_b.seed) == (4, 5)
    assert (blueprint.slots["W-R1-M3"].source_a.seed, blueprint.slots["W-R1-M3"].source_b.seed) == (2, 7)
    assert (blueprint.slots["W-R1-M4"].source_a.seed, blueprint.slots["W-R1-M4"].source_b.seed) == (3, 6)


def test_classic_se_reseed_false_favorites_avoid_1v2_in_r2() -> None:
    """Acceptance: reseed off + favorites win → seed 1 does not play seed 2 in R2."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        seed_by_team = {teams[index].id: index + 1 for index in range(8)}

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-464 Locked SE Favorites",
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

        slot_meta = (stage.config or {}).get("slot_meta") or {}
        assert {seed_by_team[slot_meta["R1-M1"]["higher_seed_id"]], seed_by_team[slot_meta["R1-M1"]["lower_seed_id"]]} == {
            1,
            8,
        }
        assert {seed_by_team[slot_meta["R1-M2"]["higher_seed_id"]], seed_by_team[slot_meta["R1-M2"]["lower_seed_id"]]} == {
            4,
            5,
        }
        assert {seed_by_team[slot_meta["R1-M3"]["higher_seed_id"]], seed_by_team[slot_meta["R1-M3"]["lower_seed_id"]]} == {
            2,
            7,
        }

        # Favorites win every R1 slot.
        series_wins = {}
        for slot, meta in slot_meta.items():
            if not str(slot).startswith("R1-M"):
                continue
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
        _initialize_bracket_round(db, stage, 2, winners)
        db.commit()
        db.refresh(stage)

        r2_meta = (stage.config or {}).get("slot_meta") or {}
        r2_m1 = {
            seed_by_team[r2_meta["R2-M1"]["higher_seed_id"]],
            seed_by_team[r2_meta["R2-M1"]["lower_seed_id"]],
        }
        r2_m2 = {
            seed_by_team[r2_meta["R2-M2"]["higher_seed_id"]],
            seed_by_team[r2_meta["R2-M2"]["lower_seed_id"]],
        }
        assert r2_m1 == {1, 4}
        assert r2_m2 == {2, 3}
        assert {1, 2} not in (r2_m1, r2_m2)
    finally:
        db.close()


def test_classic_se_reseed_true_still_1vn_among_survivors() -> None:
    """Acceptance: reseed on keeps 1 vs lowest remaining each round."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        seed_by_team = {teams[index].id: index + 1 for index in range(8)}
        team_by_seed = {index + 1: teams[index].id for index in range(8)}

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-464 Reseed On 1vN",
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

        # Survivors 8,5,6,7 — reseed should pair 5v8 and 6v7.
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
        assert {seed_by_team[slot_meta["R2-M1"]["higher_seed_id"]], seed_by_team[slot_meta["R2-M1"]["lower_seed_id"]]} == {
            5,
            8,
        }
        assert {seed_by_team[slot_meta["R2-M2"]["higher_seed_id"]], seed_by_team[slot_meta["R2-M2"]["lower_seed_id"]]} == {
            6,
            7,
        }
    finally:
        db.close()
