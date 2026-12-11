"""FILE GUIDE
Regression tests for:
1. WAC-style 12-team single-elim play-in quarterfinals reseeding 1vN (not bye[i]×slot[i]).
2. AMRC triple-elim finals: M vs L first, then rematch / repeated series vs W by loss count.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentStage
from backend.seed import seed_database
from backend.sim.multi_elim_bracket import build_triple_elim_blueprint
from backend.sim.multi_elim_sim import (
    _me_state,
    ensure_multi_elim_config,
    repair_triple_elim_finals_if_needed,
)
from backend.sim.tournament_engine import initialize_stage, simulate_bracket_round


MAX_STEPS = 100


def _seed_entries(db, tournament_id: int, stage_id: int, teams: list[Team]) -> None:
    for seed, team in enumerate(teams, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament_id,
                stage_id=stage_id,
                group_id=None,
                team_id=team.id,
                seed=seed,
                status="active",
            )
        )
    db.commit()


def test_wac_style_play_in_quarterfinals_reseed_1vn() -> None:
    """12 teams / 4 byes / reseed_each_round: R2 must be 1vLowest, not bye[i] vs play-in[i]."""
    seed_database()
    db = SessionLocal()
    try:
        teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(12)).all()
        assert len(teams) == 12
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "WAC QF Reseed Regression",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Championship Bracket",
                        "format": "single_elim",
                        "config": {
                            "team_count": 12,
                            "play_in_byes": 4,
                            "default_games": 1,
                            "seeding": {
                                "initial": "last_round",
                                "reseed_each_round": True,
                                "reseed_metric": "entry_seed",
                            },
                        },
                        "groups": [],
                    }
                ],
            },
        )
        db.commit()
        stage = db.scalar(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id))
        assert stage is not None
        _seed_entries(db, tournament.id, stage.id, teams)

        initialize_stage(db, stage.id)
        db.commit()

        # Play-in (R1) then schedule R2.
        for _ in range(20):
            db.refresh(stage)
            config = stage.config or {}
            if any(slot.startswith("R2-") for slot in (config.get("series_wins") or {})):
                break
            if stage.status == "complete":
                break
            simulate_bracket_round(db, stage.id, write_logs=False)
            db.commit()

        db.refresh(stage)
        config = stage.config or {}
        series_wins = config.get("series_wins") or {}
        slot_meta = config.get("slot_meta") or {}
        r2_slots = sorted(slot for slot in series_wins if slot.startswith("R2-M"))
        assert len(r2_slots) == 4

        seed_by_team = {
            entry.team_id: entry.seed
            for entry in db.scalars(
                select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)
            ).all()
        }
        bye_seeds = {1, 2, 3, 4}
        pairs: list[tuple[int, int]] = []
        for slot in r2_slots:
            meta = slot_meta.get(slot) or {}
            higher = meta.get("higher_seed_id")
            lower = meta.get("lower_seed_id")
            if higher is None or lower is None:
                team_ids = [int(tid) for tid in series_wins[slot]]
                higher, lower = team_ids[0], team_ids[1]
            pairs.append((seed_by_team[higher], seed_by_team[lower]))

        # Fixed bye[i]×play-in[i] would be {(1,5),(2,6),(3,7),(4,8)} when 5-8 all win.
        # True 1vN reseed with survivors 1-8 is {(1,8),(2,7),(3,6),(4,5)}.
        normalized = {tuple(sorted(pair)) for pair in pairs}
        play_in_winners = set()
        for slot, wins in series_wins.items():
            if not slot.startswith("R1-"):
                continue
            winner_id = int(max(wins, key=wins.get))
            play_in_winners.add(seed_by_team[winner_id])
        survivors = sorted(bye_seeds | play_in_winners)
        assert len(survivors) == 8
        expected = {
            tuple(sorted((survivors[i], survivors[-(i + 1)])))
            for i in range(4)
        }
        assert normalized == expected
        # Specifically reject the classic wrong fixed merge when play-in band advances in order.
        if play_in_winners == {5, 6, 7, 8}:
            assert normalized == {(1, 8), (2, 7), (3, 6), (4, 5)}
            assert (1, 5) not in pairs and (5, 1) not in {tuple(p) for p in pairs}
    finally:
        db.close()


def test_triple_elim_blueprint_gf_is_middle_vs_lower() -> None:
    """Triple-elim GF-M1 must be L1 champ vs L2 champ (W waits out the M/L pool)."""
    blueprint = build_triple_elim_blueprint(4)
    gf1 = blueprint.slots["GF-M1"]
    assert gf1.source_a.kind == "winner" and gf1.source_a.slot == "L1-R2-M1"
    assert gf1.source_b.kind == "winner" and gf1.source_b.slot == "L2-R2-M1"
    assert "GF-M2" in blueprint.slots
    assert "GF-M1" in blueprint.grand_final_slots
    assert "GF-M5" in blueprint.grand_final_slots


def _create_amrc_stage(db, *, default_games: int = 1) -> TournamentStage:
    teams = db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(4)).all()
    assert len(teams) == 4
    tournament = create_tournament_from_payload(
        db,
        {
            "name": "AMRC Triple Finals Regression",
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
                    "config": {
                        "team_count": 4,
                        "default_games": default_games,
                        "seeding": {
                            "initial": "random",
                            "shuffle_within_band": False,
                            "reseed_each_round": True,
                            "reseed_metric": "entry_seed",
                        },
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


def _run_until(db, stage: TournamentStage, predicate, *, label: str) -> None:
    previous = None
    for step in range(MAX_STEPS):
        db.refresh(stage)
        if predicate(stage):
            return
        if stage.status == "complete":
            raise AssertionError(f"{label}: completed before condition at step {step}")
        payload = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        db.refresh(stage)
        assert not payload.get("stuck"), f"{label}: stuck at step {step}: {payload}"
        state = (stage.config or {}).get("me_state") or {}
        snapshot = (
            int(state.get("current_wave_index", 0)),
            len(state.get("slot_winners") or {}),
            int(payload.get("games") or 0),
            state.get("triple_finals_phase"),
        )
        if payload.get("games") == 0 and not payload.get("round_complete"):
            assert snapshot != previous, f"{label}: no progress at step {step}: {snapshot}"
        previous = snapshot
    raise AssertionError(f"{label}: condition not met within {MAX_STEPS} steps")


def test_amrc_triple_finals_start_m_vs_l() -> None:
    """Finals opener is the two highest-loss finalists (M vs L), not W vs M."""
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_amrc_stage(db)

        def ready(st: TournamentStage) -> bool:
            state = (st.config or {}).get("me_state") or {}
            return state.get("triple_finals_phase") == "finals" and "GF-M1" in (
                state.get("slot_teams") or {}
            )

        _run_until(db, stage, ready, label="reach M vs L opener")
        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        m_id = state["slot_winners"]["L1-R2-M1"]
        l_id = state["slot_winners"]["L2-R2-M1"]
        w_id = state["slot_winners"]["W-R2-M1"]
        gf_teams = set(state["slot_teams"]["GF-M1"])
        assert gf_teams == {m_id, l_id}
        assert w_id not in gf_teams
        assert state.get("triple_finals_w") == w_id
        losses = (stage.config or {}).get("loss_counts") or {}
        assert int(losses.get(str(w_id), 0)) == 0
        assert int(losses.get(str(m_id), 0)) == 1
        assert int(losses.get(str(l_id), 0)) == 2
        pair_losses = (state.get("gf_pair_losses") or {}).get("GF-M1") or {}
        assert int(pair_losses[str(m_id)]) == 1
        assert int(pair_losses[str(l_id)]) == 2
    finally:
        db.close()


def test_amrc_triple_finals_m_beats_l_then_vs_w_loss_counts() -> None:
    """If M beats L, L is out at 3; then two left (M, W) play until someone reaches 3 losses."""
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_amrc_stage(db)

        _run_until(
            db,
            stage,
            lambda st: ((st.config or {}).get("me_state") or {}).get("triple_finals_phase")
            == "finals",
            label="opener",
        )
        db.refresh(stage)
        state = _me_state(stage.config or {})
        m_id = state["triple_finals_m"]
        l_id = state["triple_finals_l"]
        w_id = state["triple_finals_w"]

        # Force M to win GF-M1 by writing the series result directly, then continue sim.
        config = stage.config or {}
        config.setdefault("series_wins", {})["GF-M1"] = {str(m_id): 1, str(l_id): 0}
        state["slot_teams"]["GF-M1"] = [m_id, l_id]
        flag_modified(stage, "config")
        db.flush()

        from backend.sim.multi_elim_sim import _apply_series_result, _save_stage_config

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = _me_state(config)
        _apply_series_result(
            db,
            stage,
            slot=blueprint.slots["GF-M1"],
            blueprint=blueprint,
            config=config,
            state=state,
        )
        _save_stage_config(stage, config)
        db.commit()

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        losses = (stage.config or {}).get("loss_counts") or {}
        assert int(losses[str(l_id)]) >= 3
        assert state.get("triple_finals_phase") == "finals"
        assert state.get("triple_finals_challenger") == m_id
        next_slot = state.get("triple_finals_next_slot")
        assert next_slot and next_slot.startswith("GF-M")
        assert set(state["slot_teams"][next_slot]) == {m_id, w_id}
        pair_losses = (state.get("gf_pair_losses") or {}).get(next_slot) or {}
        assert int(pair_losses[str(m_id)]) == 1
        assert int(pair_losses[str(w_id)]) == 0

        # M has 1 loss, W has 0 → need two W wins to eliminate M, or two M wins then one more.
        # Force W to win two straight series.
        for _ in range(5):
            db.refresh(stage)
            state = (stage.config or {}).get("me_state") or {}
            if state.get("champion_team_id") == w_id:
                break
            next_slot = state.get("triple_finals_next_slot")
            assert next_slot
            config = stage.config or {}
            config.setdefault("series_wins", {})[next_slot] = {str(w_id): 1, str(m_id): 0}
            state.setdefault("slot_teams", {})[next_slot] = [m_id, w_id]
            blueprint = ensure_multi_elim_config(db, stage)
            config = stage.config or {}
            state = _me_state(config)
            _apply_series_result(
                db,
                stage,
                slot=blueprint.slots[next_slot],
                blueprint=blueprint,
                config=config,
                state=state,
            )
            _save_stage_config(stage, config)
            db.commit()

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        losses = (stage.config or {}).get("loss_counts") or {}
        assert state.get("champion_team_id") == w_id
        assert int(losses[str(m_id)]) >= 3
        assert int(losses.get(str(w_id), 0)) == 0
        assert stage.status == "complete"
    finally:
        db.close()


def test_amrc_triple_finals_l_beats_m_then_loser_faces_w() -> None:
    """SIM-351: L beats M → next is loser M + W (not an M/L rematch); then continue."""
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_amrc_stage(db)
        _run_until(
            db,
            stage,
            lambda st: ((st.config or {}).get("me_state") or {}).get("triple_finals_phase")
            == "finals",
            label="opener",
        )
        from backend.sim.multi_elim_sim import _apply_series_result, _save_stage_config

        db.refresh(stage)
        state = _me_state(stage.config or {})
        m_id = state["triple_finals_m"]
        l_id = state["triple_finals_l"]
        w_id = state["triple_finals_w"]

        # L wins opener → M (loser) faces W (most losses among non-winners excluding loser).
        config = stage.config or {}
        config.setdefault("series_wins", {})["GF-M1"] = {str(l_id): 1, str(m_id): 0}
        state["slot_teams"]["GF-M1"] = [m_id, l_id]
        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = _me_state(config)
        _apply_series_result(
            db, stage, slot=blueprint.slots["GF-M1"], blueprint=blueprint, config=config, state=state
        )
        _save_stage_config(stage, config)
        db.commit()

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        assert state.get("triple_finals_phase") == "finals"
        next_slot = state.get("triple_finals_next_slot")
        assert next_slot
        assert set(state["slot_teams"][next_slot]) == {m_id, w_id}
        assert int((stage.config or {}).get("loss_counts")[str(m_id)]) == 2
        pair_losses = (state.get("gf_pair_losses") or {}).get(next_slot) or {}
        assert int(pair_losses[str(m_id)]) == 2
        assert int(pair_losses[str(w_id)]) == 0

        # W beats M → M out at 3; two left (W, L) play each other.
        config = stage.config or {}
        config.setdefault("series_wins", {})[next_slot] = {str(w_id): 1, str(m_id): 0}
        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = _me_state(config)
        _apply_series_result(
            db, stage, slot=blueprint.slots[next_slot], blueprint=blueprint, config=config, state=state
        )
        _save_stage_config(stage, config)
        db.commit()

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        losses = (stage.config or {}).get("loss_counts") or {}
        assert int(losses[str(m_id)]) >= 3
        assert state.get("triple_finals_phase") == "finals"
        vs_l = state.get("triple_finals_next_slot")
        assert set(state["slot_teams"][vs_l]) == {l_id, w_id}

        # W wins → L hits 3 losses → W champion.
        config = stage.config or {}
        config.setdefault("series_wins", {})[vs_l] = {str(w_id): 1, str(l_id): 0}
        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = _me_state(config)
        _apply_series_result(
            db, stage, slot=blueprint.slots[vs_l], blueprint=blueprint, config=config, state=state
        )
        _save_stage_config(stage, config)
        db.commit()

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        losses = (stage.config or {}).get("loss_counts") or {}
        assert state.get("champion_team_id") == w_id
        assert int(losses[str(l_id)]) >= 3
        assert stage.status == "complete"
    finally:
        db.close()


def test_amrc_triple_finals_full_sim_completes() -> None:
    """Bulk sim of AMRC triple-elim must finish with a champion under the new finals rules."""
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_amrc_stage(db)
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
            snapshot = (
                int(state.get("current_wave_index", 0)),
                len(state.get("slot_winners") or {}),
                state.get("triple_finals_phase"),
                int(payload.get("games") or 0),
            )
            if payload.get("games") == 0 and not payload.get("round_complete"):
                assert snapshot != previous, f"no progress at step {step}"
            previous = snapshot
        else:
            raise AssertionError("did not complete")

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        assert state.get("champion_team_id") is not None
        # L2 champ must have appeared in at least the opener.
        l_id = state["slot_winners"]["L2-R2-M1"]
        m_id = state["slot_winners"]["L1-R2-M1"]
        assert set(state["slot_teams"]["GF-M1"]) == {m_id, l_id}
    finally:
        db.close()


def test_repair_triple_elim_finals_rewinds_legacy_w_vs_m() -> None:
    """Legacy W-vs-L1 grand final (ignoring L2) must rewind to M vs L via repair."""
    seed_database()
    db = SessionLocal()
    try:
        stage = _create_amrc_stage(db)
        _run_until(
            db,
            stage,
            lambda st: "L2-R2-M1" in (((st.config or {}).get("me_state") or {}).get("slot_winners") or {}),
            label="reach L2 final",
        )
        db.refresh(stage)
        config = dict(stage.config or {})
        state = _me_state(config)
        w_id = state["slot_winners"]["W-R2-M1"]
        m_id = state["slot_winners"]["L1-R2-M1"]
        l_id = state["slot_winners"]["L2-R2-M1"]

        # Simulate legacy wrong finals: W vs M only, L never played GF, crown M.
        state["slot_teams"]["GF-M1"] = [w_id, m_id]
        state["slot_winners"]["GF-M1"] = m_id
        state["champion_team_id"] = m_id
        state.pop("triple_finals_phase", None)
        config["series_wins"]["GF-M1"] = {str(m_id): 1, str(w_id): 0}
        # Legacy GF wiring W vs L1.
        config.setdefault("me_slots", {})["GF-M1"] = {
            "tree": "GF",
            "round": 1,
            "match": 1,
            "wave": 0,
            "source_a": {"kind": "winner", "slot": "W-R2-M1", "seed": None},
            "source_b": {"kind": "winner", "slot": "L1-R2-M1", "seed": None},
            "loser_to": None,
        }
        config["me_grand_final_slots"] = ["GF-M1"]
        stage.config = config
        flag_modified(stage, "config")
        stage.status = "complete"
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all():
            if entry.team_id == m_id:
                entry.status = "champion"
            else:
                entry.status = "eliminated"
        db.commit()

        db.refresh(stage)
        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        assert repair_triple_elim_finals_if_needed(db, stage, blueprint, config)
        db.commit()

        db.refresh(stage)
        state = (stage.config or {}).get("me_state") or {}
        assert stage.status == "in_progress"
        assert state.get("champion_team_id") is None
        assert state.get("triple_finals_phase") == "finals"
        assert set(state["slot_teams"]["GF-M1"]) == {m_id, l_id}
        assert "GF-M1" not in (state.get("slot_winners") or {})
    finally:
        db.close()
