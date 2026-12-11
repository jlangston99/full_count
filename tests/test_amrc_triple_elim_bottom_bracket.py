"""FILE GUIDE
Regression tests for triple-elimination L1 → L2 (bottom) bracket routing
(SIM-285), including the American Cup (AMRC) 4-team L2-R1 bye case.

Every L1 match — including the L1 final — must drop into a live L2 slot.
L2 is sized for the real L1-loser count (8-team: 6 teams / 5 matches), with
no phantom L1-R1-M{n} feeders. Distinct from SIM-277 (TE grand finals).
"""

from __future__ import annotations

from sqlalchemy import select

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.seed_data import amrc_spec
from backend.sim.multi_elim_bracket import (
    build_independent_triple_elim_blueprint,
    build_triple_elim_blueprint,
)
from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round


MAX_STEPS = 200


def _assert_l1_drops_into_live_l2(blueprint) -> None:
    """Every L1 match has loser_to into a live L2 slot; no phantom L1 feeders."""
    l1_slots = [slot for slot in blueprint.slots.values() if slot.tree == "L1"]
    assert l1_slots, "expected L1 slots"
    for slot in l1_slots:
        assert slot.loser_to, f"{slot.key} missing loser_to"
        target = blueprint.slots.get(slot.loser_to)
        assert target is not None, f"{slot.key} loser_to={slot.loser_to} missing"
        assert target.tree == "L2", f"{slot.key} drops to {target.tree}, not L2"
        feeders = [
            source.slot
            for source in (target.source_a, target.source_b)
            if source.kind == "loser" and source.slot
        ]
        assert slot.key in feeders, f"{slot.key} not a feeder of {target.key}"

    for slot in blueprint.slots.values():
        if slot.tree != "L2":
            continue
        for source in (slot.source_a, slot.source_b):
            if source.kind in {"winner", "loser"} and source.slot:
                assert source.slot in blueprint.slots, (
                    f"phantom feeder {source.slot} on {slot.key}"
                )


def _create_amrc_bracket(db, *, default_games: int = 1) -> TournamentStage:
    teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(4)).all()
    assert len(teams) == 4
    config = dict(amrc_spec()["stages"][0]["config"])
    config["default_games"] = default_games
    tournament = create_tournament_from_payload(
        db,
        {
            "name": "AMRC Bottom Bracket Regression",
            "type": "league_cup",
            "team_source": "club",
            "season": 2000,
            "phase": "preseason_phase_i",
            "entry_config": {"team_ids": [team.id for team in teams]},
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Championship Bracket",
                    "format": "triple_elim",
                    "config": config,
                    "groups": [],
                }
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
                group_id=None,
                team_id=team.id,
                seed=seed,
                status="active",
            )
        )
    db.commit()
    initialize_stage(db, stage.id)
    db.commit()
    return stage


def _create_te_stage(
    db,
    *,
    team_count: int,
    reseed_each_round: bool,
    name: str,
) -> TournamentStage:
    teams = db.scalars(select(Team).order_by(Team.id).limit(team_count)).all()
    assert len(teams) == team_count
    tournament = create_tournament_from_payload(
        db,
        {
            "name": name,
            "type": "international",
            "team_source": "national",
            "season": 2000,
            "phase": "intl_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "TE Bracket",
                    "format": "triple_elim",
                    "config": {
                        "team_count": team_count,
                        "seeded": True,
                        "default_games": 1,
                        "bracket_seeding": {"reseed_each_round": reseed_each_round},
                    },
                    "groups": [],
                }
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
                group_id=None,
                team_id=team.id,
                seed=seed,
                status="active",
            )
        )
    db.commit()
    initialize_stage(db, stage.id)
    db.commit()
    return stage


def _create_independent_te_stage(db, *, bracket_count: int = 2) -> TournamentStage:
    teams_per_bracket = 4
    team_count = bracket_count * teams_per_bracket
    teams = db.scalars(select(Team).order_by(Team.id).limit(team_count)).all()
    assert len(teams) == team_count
    tournament = create_tournament_from_payload(
        db,
        {
            "name": "SIM-285 Independent TE L2",
            "type": "international",
            "team_source": "national",
            "season": 2000,
            "phase": "intl_phase_i",
            "stages": [
                {
                    "stage_number": 1,
                    "name": "Mini Brackets",
                    "format": "triple_elim",
                    "config": {
                        "team_count": team_count,
                        "seeded": True,
                        "default_games": 1,
                        "independent_bracket_count": bracket_count,
                        "teams_per_bracket": teams_per_bracket,
                        "bracket_seeding": {"reseed_each_round": False},
                    },
                    "groups": [],
                }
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
                group_id=None,
                team_id=team.id,
                seed=seed,
                status="active",
            )
        )
    db.commit()
    initialize_stage(db, stage.id)
    db.commit()
    return stage


def _simulate_to_complete(db, stage: TournamentStage, *, max_steps: int = MAX_STEPS) -> dict:
    previous = None
    for step in range(max_steps):
        db.refresh(stage)
        if stage.status == "complete":
            break
        payload = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        assert not payload.get("stuck"), f"stuck at step {step}: {payload}"
        state = (stage.config or {}).get("me_state") or {}
        snapshot = (
            int(state.get("current_wave_index", 0)),
            len(state.get("slot_winners") or {}),
            int(payload.get("games") or 0),
        )
        if payload.get("games") == 0 and not payload.get("round_complete"):
            assert snapshot != previous, f"no progress at step {step}: {snapshot}"
        previous = snapshot
    else:
        raise AssertionError(f"stage did not complete within {max_steps} steps")
    db.refresh(stage)
    state = (stage.config or {}).get("me_state") or {}
    assert stage.status == "complete"
    return state


def test_triple_elim_l2_r1_has_no_phantom_feeder() -> None:
    """L2-R1 must not reference a nonexistent L1-R1-M2 feeder slot."""
    blueprint = build_triple_elim_blueprint(4)
    slot = blueprint.slots["L2-R1-M1"]
    assert slot.source_a.kind == "loser"
    assert slot.source_a.slot == "L1-R1-M1"
    assert slot.source_b.kind == "none"
    assert "L1-R1-M2" not in blueprint.slots
    _assert_l1_drops_into_live_l2(blueprint)


def test_triple_elim_8_team_l1_final_drops_into_l2() -> None:
    """8-team: L1 final drops into L2; L2 has 5 live matches for 6 two-loss teams."""
    blueprint = build_triple_elim_blueprint(8)
    _assert_l1_drops_into_live_l2(blueprint)
    l1_slots = [slot for slot in blueprint.slots.values() if slot.tree == "L1"]
    l2_slots = [slot for slot in blueprint.slots.values() if slot.tree == "L2"]
    assert len(l1_slots) == 6
    assert len(l2_slots) == 5
    assert blueprint.slots["L1-R4-M1"].loser_to == "L2-R5-M1"
    assert blueprint.slots["GF-M1"].source_a.slot == "L1-R4-M1"
    assert blueprint.slots["GF-M1"].source_b.slot == "L2-R5-M1"
    # No vacated none/none L2 openers.
    assert not any(
        slot.source_a.kind == "none" and slot.source_b.kind == "none" for slot in l2_slots
    )


def test_triple_elim_16_team_every_l1_match_drops() -> None:
    """16-team: every L1 match including final drops; no phantom L2 feeders."""
    blueprint = build_triple_elim_blueprint(16)
    _assert_l1_drops_into_live_l2(blueprint)
    l1_count = sum(1 for slot in blueprint.slots.values() if slot.tree == "L1")
    l2_count = sum(1 for slot in blueprint.slots.values() if slot.tree == "L2")
    assert l1_count == 14
    assert l2_count == 13
    assert blueprint.slots["L1-R6-M1"].loser_to == "L2-R8-M1"
    assert "L1-R1-M5" not in blueprint.slots
    assert all(
        source.slot in blueprint.slots
        for slot in blueprint.slots.values()
        if slot.tree == "L2"
        for source in (slot.source_a, slot.source_b)
        if source.kind in {"winner", "loser"} and source.slot
    )


def test_amrc_bottom_bracket_forms_and_completes() -> None:
    """Reseeded AMRC triple-elim must create L2 pairings (including R1 bye) and finish."""
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_amrc_bracket(db)
        saw_l2 = False
        previous = None
        for step in range(MAX_STEPS):
            db.refresh(stage)
            if stage.status == "complete":
                break
            payload = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            db.refresh(stage)
            assert not payload.get("stuck"), f"stuck at step {step}: {payload}"
            state = (stage.config or {}).get("me_state") or {}
            if "L2-R1-M1" in (state.get("slot_teams") or {}) or "L2-R1-M1" in (
                state.get("slot_winners") or {}
            ):
                saw_l2 = True
            snapshot = (
                int(state.get("current_wave_index", 0)),
                len(state.get("slot_winners") or {}),
                int(payload.get("games") or 0),
            )
            if payload.get("games") == 0 and not payload.get("round_complete"):
                assert snapshot != previous, f"no progress at step {step}: {snapshot}"
            previous = snapshot
        else:
            raise AssertionError(f"stage did not complete within {MAX_STEPS} steps")

        assert saw_l2, "L2 (bottom) bracket was never created"
        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        assert stage.status == "complete"
        assert state.get("champion_team_id") is not None
        # Plain: L2-R1 is a one-team bye when only one L1-R1 loser exists.
        l2_r1_teams = (state.get("slot_teams") or {}).get("L2-R1-M1")
        assert l2_r1_teams is not None
        assert l2_r1_teams[0] is not None
        assert l2_r1_teams[1] is None
        assert "L2-R1" in (state.get("losers_reseeded_rounds") or [])
        assert "L2-R2" in (state.get("losers_reseeded_rounds") or [])
    finally:
        db.close()


def test_amrc_bulk_sim_from_mid_bracket_creates_bottom_and_finishes() -> None:
    """From the stuck live-save wave (L1 done, L2 empty), bulk sim must create L2 and finish."""
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_amrc_bracket(db)
        # Advance until L1-R2 is decided (the live-save stuck point) or L2 appears.
        for _ in range(10):
            db.refresh(stage)
            state = (stage.config or {}).get("me_state") or {}
            winners = state.get("slot_winners") or {}
            if "L1-R2-M1" in winners:
                break
            if stage.status == "complete":
                break
            simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        assert "L1-R2-M1" in (state.get("slot_winners") or {}), "setup failed to reach L1-R2"

        previous = None
        for step in range(MAX_STEPS):
            db.refresh(stage)
            if stage.status == "complete":
                break
            payload = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            db.refresh(stage)
            assert not payload.get("stuck"), f"stuck at step {step}"
            state = (stage.config or {}).get("me_state") or {}
            snapshot = (
                int(state.get("current_wave_index", 0)),
                len(state.get("slot_winners") or {}),
                int(payload.get("games") or 0),
            )
            if payload.get("games") == 0 and not payload.get("round_complete"):
                assert snapshot != previous, f"no progress at step {step}"
            previous = snapshot
        else:
            raise AssertionError("bulk sim from mid-bracket did not complete")

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        assert "L2-R1-M1" in (state.get("slot_winners") or {})
        assert "L2-R2-M1" in (state.get("slot_winners") or {})
        assert stage.status == "complete"
        assert state.get("champion_team_id") is not None
    finally:
        db.close()


def test_triple_elim_8_team_completes_reseed_on_and_off() -> None:
    """8-team TE reaches a champion with reseed on and off; L1 final loser enters L2."""
    seed_database()
    for reseed in (True, False):
        db = SessionLocal()
        try:
            stage = _create_te_stage(
                db,
                team_count=8,
                reseed_each_round=reseed,
                name=f"SIM-285 8-team reseed={reseed}",
            )
            state = _simulate_to_complete(db, stage)
            winners = state.get("slot_winners") or {}
            assert "L1-R4-M1" in winners
            assert "L2-R5-M1" in winners
            l1_champ = winners["L1-R4-M1"]
            # L1 champ is not among L2 participants (still has only one loss path to GF).
            l2_team_ids = set()
            for key, teams in (state.get("slot_teams") or {}).items():
                if key.startswith("L2-") and teams:
                    for team_id in teams:
                        if team_id is not None:
                            l2_team_ids.add(int(team_id))
            assert l1_champ not in l2_team_ids
            assert state.get("champion_team_id") is not None
            if reseed:
                reseeded = state.get("losers_reseeded_rounds") or []
                assert "L2-R1" in reseeded
                assert "L2-R5" in reseeded
        finally:
            db.close()


def test_triple_elim_16_team_completes_fixed_tree() -> None:
    """16-team TE with reseed off completes; L1-R6 loser is in L2."""
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_te_stage(
            db,
            team_count=16,
            reseed_each_round=False,
            name="SIM-285 16-team fixed",
        )
        state = _simulate_to_complete(db, stage)
        winners = state.get("slot_winners") or {}
        assert "L1-R6-M1" in winners
        assert "L2-R8-M1" in winners
        assert state.get("champion_team_id") is not None
    finally:
        db.close()


def test_independent_te_both_l2_trees_complete() -> None:
    """Independent B0-/B1- TE: both L2 finals complete; GF remains M vs L per prefix."""
    blueprint = build_independent_triple_elim_blueprint(bracket_count=2, teams_per_bracket=4)
    for prefix in ("B0-", "B1-"):
        l1 = [slot for key, slot in blueprint.slots.items() if key.startswith(prefix) and slot.tree == "L1"]
        assert l1
        for slot in l1:
            assert slot.loser_to and slot.loser_to.startswith(prefix)
            assert slot.loser_to in blueprint.slots
        gf = blueprint.slots[f"{prefix}GF-M1"]
        assert gf.source_a.slot == f"{prefix}L1-R2-M1"
        assert gf.source_b.slot == f"{prefix}L2-R2-M1"

    seed_database()
    db = SessionLocal()
    try:
        stage = _create_independent_te_stage(db, bracket_count=2)
        state = _simulate_to_complete(db, stage)
        winners = state.get("slot_winners") or {}
        assert "B0-L2-R2-M1" in winners
        assert "B1-L2-R2-M1" in winners
        champs = state.get("champion_team_ids") or []
        assert len(champs) == 2
        assert all(champ is not None for champ in champs)
    finally:
        db.close()
