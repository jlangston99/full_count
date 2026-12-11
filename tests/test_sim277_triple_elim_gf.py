"""SIM-277: independent triple-elim grand finals skip unused GF slots and prefix repair."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentGame, TournamentStage
from backend.seed import seed_database
from backend.sim.multi_elim_bracket import (
    _schedule_waves_from_dependencies,
    blueprint_to_config,
    build_independent_triple_elim_blueprint,
    is_grand_final_slot_key,
)
from backend.sim.multi_elim_sim import (
    _champion_team_ids,
    _me_state,
    _save_stage_config,
    _wave_complete,
    ensure_multi_elim_config,
    is_unused_triple_elim_gf_slot,
    repair_triple_elim_finals_if_needed,
    simulate_multi_elim_wave,
)
from backend.sim.tournament_engine import (
    initialize_stage,
    repair_best_of_series_group_advancement,
    simulate_bracket_round,
)


def test_schedule_waves_keeps_prefixed_te_gf_slots() -> None:
    blueprint = build_independent_triple_elim_blueprint(bracket_count=2, teams_per_bracket=4)
    rebuilt = _schedule_waves_from_dependencies(blueprint.slots)
    gf_m1 = next(wave for wave in rebuilt if "B0-GF-M1" in wave)
    assert "B1-GF-M1" in gf_m1
    gf_m4 = next(wave for wave in rebuilt if "B0-GF-M4" in wave)
    assert "B1-GF-M4" in gf_m4
    assert rebuilt.index(gf_m1) < rebuilt.index(gf_m4)
    assert is_grand_final_slot_key("B0-GF-M4")
    assert not is_grand_final_slot_key("B0-W-R2-M1")


def test_unused_b0_gf_m4_does_not_block_wave_complete() -> None:
    blueprint = build_independent_triple_elim_blueprint(bracket_count=2, teams_per_bracket=4)
    config = blueprint_to_config(blueprint)
    config["independent_bracket_count"] = 2
    config["teams_per_bracket"] = 4
    config["me_format"] = "triple_elim"
    config["default_games"] = 1
    state = config["me_state"]
    state["triple_finals_by_prefix"] = {
        "B0-": {"phase": "complete", "next_slot": "B0-GF-M3", "w": 1, "m": 2, "l": 3},
        "B1-": {"phase": "challenger_vs_w", "next_slot": "B1-GF-M4", "w": 5, "m": 6, "l": 7},
    }
    state["slot_winners"] = {
        "B0-GF-M1": 2,
        "B0-GF-M2": 1,
        "B0-GF-M3": 1,
        "B1-GF-M4": 5,
    }
    state["slot_teams"] = {"B1-GF-M4": [5, 7]}
    state["champion_team_ids"] = [1]
    config["series_wins"] = {"B1-GF-M4": {"5": 1, "7": 0}}

    assert is_unused_triple_elim_gf_slot("B0-GF-M4", blueprint, config)
    assert not is_unused_triple_elim_gf_slot("B1-GF-M4", blueprint, config)
    assert not is_unused_triple_elim_gf_slot("B0-GF-M1", blueprint, config)
    wave = next(w for w in blueprint.waves if "B0-GF-M4" in w)
    assert "B1-GF-M4" in wave
    assert _wave_complete(blueprint, config, wave) is True


def _create_independent_te_stage(db, *, bracket_count: int = 2) -> TournamentStage:
    teams_per_bracket = 4
    team_count = bracket_count * teams_per_bracket
    teams = db.scalars(select(Team).order_by(Team.id).limit(team_count)).all()
    assert len(teams) == team_count
    tournament = create_tournament_from_payload(
        db,
        {
            "name": "SIM-277 Independent TE GF",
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
                        "opening_seed_allocation": "contiguous",
                        "seeding": {"initial": "seed", "reseed_each_round": False},
                    },
                    "groups": [],
                    "advancement_rules": [],
                }
            ],
        },
    )
    stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
    assert stage is not None
    for index, team in enumerate(teams, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                team_id=team.id,
                seed=index,
                status="active",
            )
        )
    db.commit()
    initialize_stage(db, stage.id)
    db.commit()
    db.refresh(stage)
    return stage


def _run_until_l2_done(db, stage: TournamentStage) -> None:
    for _ in range(80):
        db.refresh(stage)
        winners = ((stage.config or {}).get("me_state") or {}).get("slot_winners") or {}
        if all(
            f"{prefix}W-R2-M1" in winners
            and f"{prefix}L1-R2-M1" in winners
            and f"{prefix}L2-R2-M1" in winners
            for prefix in ("B0-", "B1-")
        ):
            return
        if stage.status == "complete":
            return
        payload = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        assert not payload.get("stuck"), payload
    raise AssertionError("failed to finish L1/L2 finals")


def test_leftover_empty_b0_gf_m4_does_not_freeze_b1() -> None:
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_independent_te_stage(db)
        _run_until_l2_done(db, stage)
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = _me_state(config)
        w0 = int(state["slot_winners"]["B0-W-R2-M1"])
        m0 = int(state["slot_winners"]["B0-L1-R2-M1"])
        l0 = int(state["slot_winners"]["B0-L2-R2-M1"])
        w1 = int(state["slot_winners"]["B1-W-R2-M1"])
        l1 = int(state["slot_winners"]["B1-L2-R2-M1"])

        waves = config.get("me_waves") or blueprint.waves
        gf4_index = next(i for i, wave in enumerate(waves) if "B0-GF-M4" in wave and "B1-GF-M4" in wave)
        state["current_wave_index"] = gf4_index
        state["champion_team_ids"] = [w0]
        state["champion_team_id"] = None
        state["triple_finals_by_prefix"] = {
            "B0-": {
                "phase": "complete",
                "w": w0,
                "m": m0,
                "l": l0,
                "next_slot": "B0-GF-M3",
                "challenger": m0,
            },
            "B1-": {
                "phase": "challenger_vs_w",
                "w": w1,
                "m": int(state["slot_winners"]["B1-L1-R2-M1"]),
                "l": l1,
                "next_slot": "B1-GF-M4",
                "challenger": l1,
                "advance_wave": False,
            },
        }
        state.setdefault("slot_teams", {})["B0-GF-M1"] = [m0, l0]
        state.setdefault("slot_winners", {})["B0-GF-M1"] = m0
        state["slot_winners"]["B0-GF-M2"] = w0
        state["slot_winners"]["B0-GF-M3"] = w0
        state["slot_teams"].pop("B0-GF-M4", None)
        state["slot_winners"].pop("B0-GF-M4", None)
        state["slot_teams"]["B1-GF-M4"] = [w1, l1]
        state["slot_winners"].pop("B1-GF-M4", None)
        config.setdefault("series_wins", {})["B1-GF-M4"] = {str(w1): 1, str(l1): 0}
        for key in ("B0-GF-M4",):
            config["series_wins"].pop(key, None)
        stage.status = "in_progress"
        flag_modified(stage, "config")
        _save_stage_config(stage, config)
        db.commit()

        for game in db.scalars(
            select(TournamentGame).where(
                TournamentGame.stage_id == stage.id,
                TournamentGame.bracket_slot.in_(["B0-GF-M4", "B1-GF-M4"]),
            )
        ).all():
            db.delete(game)
        db.commit()

        payload = simulate_multi_elim_wave(db, stage, write_logs=False)
        db.commit()
        assert not payload.get("stuck"), payload
        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        assert state.get("slot_winners", {}).get("B1-GF-M4") == w1
        champions = _champion_team_ids(state)
        assert w0 in {int(c) for c in champions}
    finally:
        db.close()


def test_prefix_repair_rewinds_legacy_w_vs_l1_on_b0() -> None:
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_independent_te_stage(db)
        _run_until_l2_done(db, stage)
        db.refresh(stage)

        blueprint = ensure_multi_elim_config(db, stage)
        config = dict(stage.config or {})
        state = _me_state(config)
        w0 = int(state["slot_winners"]["B0-W-R2-M1"])
        m0 = int(state["slot_winners"]["B0-L1-R2-M1"])
        l0 = int(state["slot_winners"]["B0-L2-R2-M1"])
        m1 = int(state["slot_winners"]["B1-L1-R2-M1"])
        l1 = int(state["slot_winners"]["B1-L2-R2-M1"])

        state["slot_teams"]["B0-GF-M1"] = [w0, m0]
        state["slot_winners"]["B0-GF-M1"] = m0
        state["champion_team_ids"] = [m0]
        state["champion_team_id"] = None
        state.setdefault("triple_finals_by_prefix", {}).pop("B0-", None)
        config.setdefault("series_wins", {})["B0-GF-M1"] = {str(m0): 1, str(w0): 0}
        config.setdefault("me_slots", {})["B0-GF-M1"] = {
            "tree": "GF",
            "round": 1,
            "match": 1,
            "wave": 0,
            "source_a": {"kind": "winner", "slot": "B0-W-R2-M1", "seed": None},
            "source_b": {"kind": "winner", "slot": "B0-L1-R2-M1", "seed": None},
            "loser_to": None,
        }
        state["slot_teams"]["B1-GF-M1"] = [m1, l1]
        state.setdefault("triple_finals_by_prefix", {})["B1-"] = {
            "phase": "ml_opener",
            "w": int(state["slot_winners"]["B1-W-R2-M1"]),
            "m": m1,
            "l": l1,
            "next_slot": "B1-GF-M1",
        }
        stage.status = "in_progress"
        flag_modified(stage, "config")
        stage.config = config
        db.commit()

        db.refresh(stage)
        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        assert repair_triple_elim_finals_if_needed(db, stage, blueprint, config)
        db.commit()

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        assert set(state["slot_teams"]["B0-GF-M1"]) == {m0, l0}
        assert "B0-GF-M1" not in (state.get("slot_winners") or {})
        assert (state.get("triple_finals_by_prefix") or {}).get("B0-", {}).get("phase") == "finals"
        assert set(state["slot_teams"]["B1-GF-M1"]) == {m1, l1}
        gf1 = (stage.config or {}).get("me_slots") or {}
        b0_feeders = {
            ((gf1.get("B0-GF-M1") or {}).get("source_a") or {}).get("slot"),
            ((gf1.get("B0-GF-M1") or {}).get("source_b") or {}).get("slot"),
        }
        assert "B0-L1-R2-M1" in b0_feeders
        assert "B0-L2-R2-M1" in b0_feeders
        assert "B0-W-R2-M1" not in b0_feeders
    finally:
        db.close()


def test_legacy_gf_migration_keeps_l2_final_in_waves() -> None:
    """SIM-277 UAT: migrating W-vs-L1 GF must not drop L2-R2 from me_waves.

    Legacy schedules often put L2-R2 in the same wave as GF-M1. Stripping that
    whole wave orphaned L2 finals and froze the sim on empty GF-M1 after
    Winner Finals / Middle Finals.
    """
    from backend.sim.multi_elim_bracket import (
        ParticipantSource,
        _schedule_waves_from_dependencies,
        blueprint_to_config,
        build_triple_elim_blueprint,
    )
    from backend.sim.multi_elim_sim import (
        _legacy_triple_elim_gf_needs_migration,
        _migrate_triple_elim_grand_final_slots,
        repair_triple_elim_waves_if_needed,
    )

    blueprint = build_triple_elim_blueprint(4)
    blueprint.slots["GF-M1"].source_a = ParticipantSource("winner", slot="W-R2-M1")
    blueprint.slots["GF-M1"].source_b = ParticipantSource("winner", slot="L1-R2-M1")
    for key in list(blueprint.slots):
        if key.startswith("GF-M") and key != "GF-M1":
            del blueprint.slots[key]
    blueprint.grand_final_slots = ["GF-M1"]
    blueprint.waves = _schedule_waves_from_dependencies(blueprint.slots)
    assert any("L2-R2-M1" in wave and "GF-M1" in wave for wave in blueprint.waves)

    config = blueprint_to_config(blueprint)
    config["team_count"] = 4
    config["me_format"] = "triple_elim"
    assert _legacy_triple_elim_gf_needs_migration(config, "triple_elim")

    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(4)).all()
        assert len(teams) == 4
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-277 Migration Wave Keep",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "TE",
                        "format": "triple_elim",
                        "config": {
                            "team_count": 4,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {"initial": "seed", "reseed_each_round": False},
                        },
                        "groups": [],
                        "advancement_rules": [],
                    }
                ],
            },
        )
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        for index, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=index,
                    status="active",
                )
            )
        db.commit()
        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)

        _migrate_triple_elim_grand_final_slots(stage, stage.config or {})
        db.commit()
        db.refresh(stage)
        waves = (stage.config or {}).get("me_waves") or []
        waved = {slot for wave in waves for slot in wave}
        assert "L2-R2-M1" in waved
        assert "GF-M1" in waved
        l2_index = next(i for i, wave in enumerate(waves) if "L2-R2-M1" in wave)
        gf_index = next(i for i, wave in enumerate(waves) if "GF-M1" in wave)
        assert l2_index < gf_index

        # Also heal the old buggy splice if a save already lost L2-R2 from waves.
        broken = dict(stage.config or {})
        broken["me_waves"] = [
            wave for wave in waves if not any(slot.startswith("GF-") for slot in wave)
        ] + [["GF-M1"], ["GF-M2"], ["GF-M3"], ["GF-M4"], ["GF-M5"]]
        # Drop L2-R2 from non-GF waves if it somehow remained alone (should not).
        broken["me_waves"] = [
            [slot for slot in wave if slot != "L2-R2-M1"] for wave in broken["me_waves"]
        ]
        broken["me_waves"] = [wave for wave in broken["me_waves"] if wave]
        assert "L2-R2-M1" not in {slot for wave in broken["me_waves"] for slot in wave}
        stage.config = broken
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)
        assert repair_triple_elim_waves_if_needed(stage, stage.config or {})
        db.commit()
        db.refresh(stage)
        assert "L2-R2-M1" in {
            slot for wave in (stage.config or {}).get("me_waves") or [] for slot in wave
        }
    finally:
        db.close()


def test_legacy_w_vs_l1_migration_then_full_sim_reaches_gf() -> None:
    """After Winner Finals, legacy GF migration must still play L2 finals then GF-M1."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(4)).all()
        assert len(teams) == 4
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-277 Legacy GF Migration Sim",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "TE",
                        "format": "triple_elim",
                        "config": {
                            "team_count": 4,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {"initial": "seed", "reseed_each_round": False},
                        },
                        "groups": [],
                        "advancement_rules": [],
                    }
                ],
            },
        )
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        for index, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage.id,
                    team_id=team.id,
                    seed=index,
                    status="active",
                )
            )
        db.commit()
        initialize_stage(db, stage.id)
        db.commit()
        db.refresh(stage)

        from backend.sim.multi_elim_bracket import (
            ParticipantSource,
            _schedule_waves_from_dependencies,
            blueprint_to_config,
            build_triple_elim_blueprint,
        )

        blueprint = build_triple_elim_blueprint(4)
        blueprint.slots["GF-M1"].source_a = ParticipantSource("winner", slot="W-R2-M1")
        blueprint.slots["GF-M1"].source_b = ParticipantSource("winner", slot="L1-R2-M1")
        for key in list(blueprint.slots):
            if key.startswith("GF-M") and key != "GF-M1":
                del blueprint.slots[key]
        blueprint.grand_final_slots = ["GF-M1"]
        blueprint.waves = _schedule_waves_from_dependencies(blueprint.slots)
        fresh = blueprint_to_config(blueprint)
        config = dict(stage.config or {})
        # Keep live seeded state; replace blueprint with legacy GF wiring + buggy splice.
        full = blueprint_to_config(build_triple_elim_blueprint(4))
        config["me_slots"] = dict(full.get("me_slots") or {})
        config["me_slots"]["GF-M1"] = fresh["me_slots"]["GF-M1"]
        config["me_grand_final_slots"] = ["GF-M1"]
        config["me_waves"] = [
            wave
            for wave in (fresh.get("me_waves") or [])
            if not any(slot.startswith("GF-") for slot in wave)
        ]
        # Drop L2-R2 that shared a wave with GF-M1 under legacy scheduling.
        config["me_waves"] = [
            [slot for slot in wave if not slot.startswith("GF-") and slot != "L2-R2-M1"]
            for wave in config["me_waves"]
        ]
        config["me_waves"] = [wave for wave in config["me_waves"] if wave] + [
            ["GF-M1"],
            ["GF-M2"],
            ["GF-M3"],
            ["GF-M4"],
            ["GF-M5"],
        ]
        assert "L2-R2-M1" not in {slot for wave in config["me_waves"] for slot in wave}
        assert "L2-R2-M1" in config["me_slots"]
        stage.config = config
        flag_modified(stage, "config")
        db.commit()

        saw_winner_finals = False
        saw_l2_final = False
        saw_gf = False
        for _ in range(40):
            db.refresh(stage)
            state = _me_state(stage.config or {})
            winners = state.get("slot_winners") or {}
            if "W-R2-M1" in winners:
                saw_winner_finals = True
            if "L2-R2-M1" in winners:
                saw_l2_final = True
            if "GF-M1" in winners or (state.get("slot_teams") or {}).get("GF-M1"):
                saw_gf = True
            if stage.status == "complete":
                break
            payload = simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()
            assert not payload.get("stuck"), payload
        db.refresh(stage)
        assert saw_winner_finals
        assert saw_l2_final
        assert saw_gf
        state = _me_state(stage.config or {})
        assert set(state["slot_teams"]["GF-M1"]) == {
            int(state["slot_winners"]["L1-R2-M1"]),
            int(state["slot_winners"]["L2-R2-M1"]),
        }
        assert stage.status == "complete"
    finally:
        db.close()


def test_underfilled_stage3_receives_remaining_independent_winners() -> None:
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).order_by(Team.id).limit(16)).all()
        assert len(teams) == 16
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-277 Underfilled Dest",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Opening Pool",
                        "format": "pool_play",
                        "config": {"games_per_pair": 1, "groups": [{"name": "Pool A"}]},
                        "groups": [{"name": "Pool A"}],
                        "advancement_rules": [{"qualifier_type": "top_n", "spots": 16, "to_stage": 2}],
                    },
                    {
                        "stage_number": 2,
                        "name": "Mini Brackets",
                        "format": "single_elim",
                        "config": {
                            "team_count": 16,
                            "seeded": True,
                            "default_games": 1,
                            "independent_bracket_count": 4,
                            "teams_per_bracket": 4,
                            "opening_seed_allocation": "contiguous",
                            "seeding": {"initial": "seed", "reseed_each_round": False},
                        },
                        "groups": [],
                        "advancement_rules": [
                            {"qualifier_type": "winner", "spots": 1, "to_stage": 3},
                        ],
                    },
                    {
                        "stage_number": 3,
                        "name": "WWF Final Bracket",
                        "format": "triple_elim",
                        "config": {"team_count": 4, "seeded": True, "default_games": 1},
                        "groups": [],
                        "advancement_rules": [],
                    },
                ],
            },
        )
        stage2 = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 2,
            )
        )
        stage3 = db.scalar(
            select(TournamentStage).where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number == 3,
            )
        )
        assert stage2 and stage3
        for index, team in enumerate(teams, start=1):
            db.add(
                TournamentEntry(
                    tournament_id=tournament.id,
                    stage_id=stage2.id,
                    team_id=team.id,
                    seed=index,
                    status="active",
                )
            )
        db.commit()
        initialize_stage(db, stage2.id)
        db.commit()

        for _ in range(40):
            db.refresh(stage2)
            if stage2.status == "complete":
                break
            simulate_bracket_round(db, stage2.id, write_logs=False)
            db.commit()
        db.refresh(stage2)
        assert stage2.status == "complete"

        stage3_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage3.id))
        )
        assert len(stage3_entries) == 4
        for entry in stage3_entries[1:]:
            db.delete(entry)
        db.commit()
        remaining = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage3.id))
        )
        assert len(remaining) == 1

        assert repair_best_of_series_group_advancement(db)
        db.commit()
        db.refresh(stage3)
        repaired = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage3.id))
        )
        assert len(repaired) == 4
    finally:
        db.close()
