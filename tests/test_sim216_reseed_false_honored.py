"""SIM-216: honor seeding.reseed_each_round=False across all bracket formats."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import create_tournament_from_payload
from backend.database import SessionLocal
from backend.models import Team, TournamentEntry, TournamentStage
from backend.postseason_seed import repair_multi_elim_reseed_config
from backend.seed import seed_database
from backend.sim.multi_elim_sim import (
    _maybe_apply_winners_round_reseed,
    ensure_multi_elim_config,
    refresh_reseed_slot_teams,
)
from backend.sim.tournament_engine import (
    _collect_round_winners,
    _initialize_bracket_round,
    initialize_stage,
    simulate_bracket_round,
)


def test_repair_multi_elim_reseed_config_leaves_authored_false() -> None:
    """DE/TE with reseed_each_round False must stay False after startup repair."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-216 Repair Leaves False",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "preserve_entry_seeds",
                                "reseed_each_round": False,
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
        stage.status = "active"
        flag_modified(stage, "config")
        db.commit()

        assert (stage.config or {}).get("seeding", {}).get("reseed_each_round") is False
        repair_multi_elim_reseed_config(db)
        db.commit()
        db.refresh(stage)
        assert (stage.config or {}).get("seeding", {}).get("reseed_each_round") is False
    finally:
        db.close()


def test_repair_fills_missing_reseed_key_as_true_for_plain_brackets() -> None:
    """Legacy omit-key plain DE still gets True from the repair (migration only)."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-216 Missing Key Fill",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "preserve_entry_seeds",
                                "reseed_each_round": False,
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
        config = dict(stage.config or {})
        seeding = dict(config.get("seeding") or {})
        seeding.pop("reseed_each_round", None)
        config["seeding"] = seeding
        stage.config = config
        stage.status = "active"
        flag_modified(stage, "config")
        db.commit()

        repair_multi_elim_reseed_config(db)
        db.commit()
        db.refresh(stage)
        assert (stage.config or {}).get("seeding", {}).get("reseed_each_round") is True
    finally:
        db.close()


def test_reseed_false_keeps_fixed_tree_winners_r2_not_1vn() -> None:
    """With reseed off, WR2 stays in NCAA feeder lanes (not 1vN among survivors).

    SIM-464: W-R1 is 1v8 / 4v5 / 2v7 / 3v6; injected winners 1,5,2,6 → WR2 1v5, 2v6.
    """
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-216 Fixed Tree WR2",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "preserve_entry_seeds",
                                "reseed_each_round": False,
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
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        # Upset lane winners: 1,5,2,6 — fixed tree → 1v5 and 2v6; 1vN → 1v6 and 2v5.
        slot_winners["W-R1-M1"] = teams[0].id  # seed 1
        slot_winners["W-R1-M2"] = teams[4].id  # seed 5
        slot_winners["W-R1-M3"] = teams[1].id  # seed 2
        slot_winners["W-R1-M4"] = teams[5].id  # seed 6
        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)
        config = stage.config or {}

        _maybe_apply_winners_round_reseed(db, stage, blueprint, config)
        refresh_reseed_slot_teams(db, stage, blueprint, config)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state", {})
        assert 2 not in (state.get("winners_reseeded_rounds") or [])
        wr2_m1 = state.get("slot_teams", {}).get("W-R2-M1", [None, None])
        wr2_m2 = state.get("slot_teams", {}).get("W-R2-M2", [None, None])
        assert wr2_m1[0] is not None and wr2_m1[1] is not None
        assert wr2_m2[0] is not None and wr2_m2[1] is not None
        assert {seed_by_team[wr2_m1[0]], seed_by_team[wr2_m1[1]]} == {1, 5}
        assert {seed_by_team[wr2_m2[0]], seed_by_team[wr2_m2[1]]} == {2, 6}
    finally:
        db.close()


def test_refresh_rebuilds_fixed_tree_after_stale_1vn_when_false() -> None:
    """Unplayed 1vN slot_teams are cleared back to fixed-tree lanes when flag is False."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-216 Rebuild Stale 1vN",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "preserve_entry_seeds",
                                "reseed_each_round": False,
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
        seed_by_team: dict[int, int] = {}
        for seed, team in enumerate(teams, start=1):
            seed_by_team[team.id] = seed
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

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})
        slot_winners["W-R1-M1"] = teams[0].id
        slot_winners["W-R1-M2"] = teams[4].id
        slot_winners["W-R1-M3"] = teams[1].id
        slot_winners["W-R1-M4"] = teams[5].id
        # Stale 1vN pairings left by the old repair (1v6 / 2v5).
        slot_teams["W-R2-M1"] = [teams[0].id, teams[5].id]
        slot_teams["W-R2-M2"] = [teams[1].id, teams[4].id]
        state["winners_reseeded_rounds"] = [2]
        stage.config = config
        flag_modified(stage, "config")
        db.commit()
        db.refresh(stage)

        config = stage.config or {}
        refresh_reseed_slot_teams(db, stage, blueprint, config)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state", {})
        assert 2 not in (state.get("winners_reseeded_rounds") or [])
        wr2_m1 = state.get("slot_teams", {}).get("W-R2-M1", [None, None])
        wr2_m2 = state.get("slot_teams", {}).get("W-R2-M2", [None, None])
        assert {seed_by_team[wr2_m1[0]], seed_by_team[wr2_m1[1]]} == {1, 5}
        assert {seed_by_team[wr2_m2[0]], seed_by_team[wr2_m2[1]]} == {2, 6}
    finally:
        db.close()


def test_independent_de_false_keeps_winners_in_bracket_lanes() -> None:
    """WC-like independent DE with reseed off keeps WR1 winners in their mini-bracket."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).order_by(Team.id).limit(8)).all())
        assert len(teams) == 8
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-216 Independent Fixed Tree",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Playoff Brackets",
                        "format": "double_elim",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "grand_final_games": 1,
                            "independent_bracket_count": 2,
                            "teams_per_bracket": 4,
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

        first = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        assert first.get("games", 0) >= 4
        assert not first.get("stuck")

        repair_multi_elim_reseed_config(db)
        db.commit()
        db.refresh(stage)
        assert (stage.config or {}).get("seeding", {}).get("reseed_each_round") is False

        second = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        assert not second.get("stuck"), second
        db.refresh(stage)

        state = (stage.config or {}).get("me_state") or {}
        slot_teams = state.get("slot_teams") or {}
        slot_winners = state.get("slot_winners") or {}
        for prefix in ("B0-", "B1-"):
            wr1_winners = {
                slot_winners[f"{prefix}W-R1-M1"],
                slot_winners[f"{prefix}W-R1-M2"],
            }
            wr2 = slot_teams.get(f"{prefix}W-R2-M1") or []
            assert None not in wr2 and len(wr2) == 2
            assert set(wr2) == wr1_winners
        assert (stage.config or {}).get("seeding", {}).get("reseed_each_round") is False
    finally:
        db.close()


def test_create_preserves_explicit_reseed_false() -> None:
    """Client-sent false must survive create normalization (no flip to True)."""
    seed_database()
    db = SessionLocal()
    try:
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-216 Create Keeps False",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "last_round",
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
        assert (stage.config or {}).get("seeding", {}).get("reseed_each_round") is False
    finally:
        db.close()


def test_reseed_false_wr2_semifinals_stay_in_bracket_halves() -> None:
    """8-team DE with reseed off: WR2 pairs adjacent WR1 lanes, not 1vN cross-half.

    Teams A–H are seeds 1–8. After WR1:
      M1 A vs H → A; M2 D vs E → E; M3 B vs G → G; M4 C vs F → F
    Fixed-tree semifinals (WR2): A vs E (top half), G vs F (bottom half).
    Stale 1vN state would wrongly show A vs G and E vs F.
    """
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        assert len(teams) == 8
        seed_by_team = {teams[index].id: index + 1 for index in range(8)}
        team_by_seed = {index + 1: teams[index].id for index in range(8)}

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-216 ABCD EFGH Halves",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "double_elim",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "seeding": {
                                "initial": "preserve_entry_seeds",
                                "reseed_each_round": False,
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

        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})
        # WR1: A beats H, E beats D, G beats B, F beats C
        slot_winners["W-R1-M1"] = team_by_seed[1]  # A
        slot_winners["W-R1-M2"] = team_by_seed[5]  # E
        slot_winners["W-R1-M3"] = team_by_seed[7]  # G
        slot_winners["W-R1-M4"] = team_by_seed[6]  # F
        # Stale 1vN semifinals left by an old reseed-on repair.
        slot_teams["W-R2-M1"] = [team_by_seed[1], team_by_seed[7]]  # A vs G (wrong)
        slot_teams["W-R2-M2"] = [team_by_seed[5], team_by_seed[6]]  # E vs F (wrong half merge)
        state["winners_reseeded_rounds"] = [2]
        stage.config = config
        flag_modified(stage, "config")
        db.commit()

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        refresh_reseed_slot_teams(db, stage, blueprint, config)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state") or {}
        wr2_m1 = state.get("slot_teams", {}).get("W-R2-M1") or []
        wr2_m2 = state.get("slot_teams", {}).get("W-R2-M2") or []
        assert len(wr2_m1) == 2 and None not in wr2_m1
        assert len(wr2_m2) == 2 and None not in wr2_m2
        # Top half lane (M1+M2 feeders): A vs E
        assert {seed_by_team[wr2_m1[0]], seed_by_team[wr2_m1[1]]} == {1, 5}
        # Bottom half lane (M3+M4 feeders): G vs F
        assert {seed_by_team[wr2_m2[0]], seed_by_team[wr2_m2[1]]} == {6, 7}
        assert 2 not in (state.get("winners_reseeded_rounds") or [])
    finally:
        db.close()


def test_reseed_false_partial_wr1_does_not_cross_half_in_wr2() -> None:
    """With reseed off, unfinished WR1 feeders must not inherit stale cross-half WR2 pairs."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-216 Partial WR1 Fixed Tree",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "double_elim",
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

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})
        # Only top-half WR1 decided: A (1) beats H (8); C vs D still open.
        slot_winners["W-R1-M1"] = teams[0].id
        slot_teams["W-R2-M1"] = [teams[0].id, teams[6].id]  # stale A vs G
        state["winners_reseeded_rounds"] = [2]
        stage.config = config
        flag_modified(stage, "config")
        db.commit()

        refresh_reseed_slot_teams(db, stage, blueprint, config)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state") or {}
        wr2_m1 = state.get("slot_teams", {}).get("W-R2-M1") or []
        assert wr2_m1 == [teams[0].id, None]
        assert 2 not in (state.get("winners_reseeded_rounds") or [])
    finally:
        db.close()


def test_reseed_false_simulate_wr2_wave_ignores_stale_1vn() -> None:
    """Advancing to the WR2 wave must schedule fixed-tree lanes, not stale 1vN."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        seed_by_team = {teams[index].id: index + 1 for index in range(8)}
        team_by_seed = {index + 1: teams[index].id for index in range(8)}

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-216 Simulate WR2 Lanes",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "double_elim",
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

        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})
        slot_winners["W-R1-M1"] = team_by_seed[1]
        slot_winners["W-R1-M2"] = team_by_seed[5]
        slot_winners["W-R1-M3"] = team_by_seed[7]
        slot_winners["W-R1-M4"] = team_by_seed[6]
        slot_teams["W-R2-M1"] = [team_by_seed[1], team_by_seed[7]]
        slot_teams["W-R2-M2"] = [team_by_seed[5], team_by_seed[6]]
        state["winners_reseeded_rounds"] = [2]
        state["current_wave_index"] = 1
        stage.config = config
        flag_modified(stage, "config")
        db.commit()

        second = simulate_bracket_round(db, stage.id, write_logs=False)
        db.commit()
        assert not second.get("stuck"), second
        db.refresh(stage)

        state = (stage.config or {}).get("me_state") or {}
        wr2_m1 = state.get("slot_teams", {}).get("W-R2-M1") or []
        wr2_m2 = state.get("slot_teams", {}).get("W-R2-M2") or []
        assert {seed_by_team[wr2_m1[0]], seed_by_team[wr2_m1[1]]} == {1, 5}
        assert {seed_by_team[wr2_m2[0]], seed_by_team[wr2_m2[1]]} == {6, 7}
    finally:
        db.close()


def test_reseed_false_classic_single_elim_r2_uses_fixed_tree_lanes() -> None:
    """Classic 8-team SE with reseed off pairs adjacent NCAA R1 winners in R2.

    SIM-464 geometry: R1 is 1v8 / 4v5 / 2v7 / 3v6 (not sequential 1vN slot order).
    """
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        seed_by_team = {teams[index].id: index + 1 for index in range(8)}
        team_by_seed = {index + 1: teams[index].id for index in range(8)}

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-216 Classic SE Fixed Tree",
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

        config = dict(stage.config or {})
        config["series_wins"] = {
            "R1-M1": {str(team_by_seed[1]): 1, str(team_by_seed[8]): 0},
            "R1-M2": {str(team_by_seed[5]): 1, str(team_by_seed[4]): 0},
            "R1-M3": {str(team_by_seed[7]): 1, str(team_by_seed[2]): 0},
            "R1-M4": {str(team_by_seed[6]): 1, str(team_by_seed[3]): 0},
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
        assert {seed_by_team[r2_m1["higher_seed_id"]], seed_by_team[r2_m1["lower_seed_id"]]} == {1, 5}
        assert {seed_by_team[r2_m2["higher_seed_id"]], seed_by_team[r2_m2["lower_seed_id"]]} == {6, 7}
    finally:
        db.close()


def test_reseed_false_triple_elim_wr2_refresh_restores_bracket_halves() -> None:
    """8-team TE with reseed off rebuilds WR2 from feeder lanes, not stale 1vN."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).where(Team.league_id.isnot(None)).limit(8)).all())
        seed_by_team = {teams[index].id: index + 1 for index in range(8)}
        team_by_seed = {index + 1: teams[index].id for index in range(8)}

        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-216 TE Fixed Tree WR2",
                "type": "international",
                "team_source": "club",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Bracket",
                        "format": "triple_elim",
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

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})
        slot_winners["W-R1-M1"] = team_by_seed[1]
        slot_winners["W-R1-M2"] = team_by_seed[5]
        slot_winners["W-R1-M3"] = team_by_seed[7]
        slot_winners["W-R1-M4"] = team_by_seed[6]
        slot_teams["W-R2-M1"] = [team_by_seed[1], team_by_seed[7]]
        slot_teams["W-R2-M2"] = [team_by_seed[5], team_by_seed[6]]
        state["winners_reseeded_rounds"] = [2]
        stage.config = config
        flag_modified(stage, "config")
        db.commit()

        refresh_reseed_slot_teams(db, stage, blueprint, config)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state") or {}
        wr2_m1 = state.get("slot_teams", {}).get("W-R2-M1") or []
        wr2_m2 = state.get("slot_teams", {}).get("W-R2-M2") or []
        assert {seed_by_team[wr2_m1[0]], seed_by_team[wr2_m1[1]]} == {1, 5}
        assert {seed_by_team[wr2_m2[0]], seed_by_team[wr2_m2[1]]} == {6, 7}
        assert 2 not in (state.get("winners_reseeded_rounds") or [])
    finally:
        db.close()


def test_reseed_false_independent_se_mini_brackets_stay_in_lanes() -> None:
    """Independent 4-team SE pots keep WR2 within each mini-bracket when reseed off."""
    seed_database()
    db = SessionLocal()
    try:
        teams = list(db.scalars(select(Team).order_by(Team.id).limit(8)).all())
        seed_by_team = {team.id: index + 1 for index, team in enumerate(teams)}
        tournament = create_tournament_from_payload(
            db,
            {
                "name": "SIM-216 Independent SE Fixed Tree",
                "type": "international",
                "team_source": "national",
                "season": 2000,
                "phase": "intl_phase_i",
                "stages": [
                    {
                        "stage_number": 1,
                        "name": "Mini Brackets",
                        "format": "single_elim",
                        "config": {
                            "team_count": 8,
                            "seeded": True,
                            "default_games": 1,
                            "independent_bracket_count": 2,
                            "teams_per_bracket": 4,
                            "seeding": {"initial": "seed", "reseed_each_round": False},
                        },
                        "groups": [],
                    },
                ],
            },
        )
        db.commit()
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

        blueprint = ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        state = config.setdefault("me_state", {})
        slot_winners = state.setdefault("slot_winners", {})
        slot_teams = state.setdefault("slot_teams", {})
        for prefix, wr1_seeds in (("B0-", (1, 4, 2, 3)), ("B1-", (5, 8, 6, 7))):
            slot_winners[f"{prefix}W-R1-M1"] = teams[wr1_seeds[0] - 1].id
            slot_winners[f"{prefix}W-R1-M2"] = teams[wr1_seeds[1] - 1].id
            # Stale cross-lane 1vN within the mini-bracket.
            slot_teams[f"{prefix}W-R2-M1"] = [
                teams[wr1_seeds[0] - 1].id,
                teams[wr1_seeds[2] - 1].id,
            ]
            state["winners_reseeded_rounds"] = [2]
        stage.config = config
        flag_modified(stage, "config")
        db.commit()

        refresh_reseed_slot_teams(db, stage, blueprint, config)
        db.commit()
        db.refresh(stage)

        state = (stage.config or {}).get("me_state") or {}
        for prefix, expected_seeds in (("B0-", {1, 4}), ("B1-", {5, 8})):
            wr2 = state.get("slot_teams", {}).get(f"{prefix}W-R2-M1") or []
            assert len(wr2) == 2 and None not in wr2
            assert {seed_by_team[wr2[0]], seed_by_team[wr2[1]]} == expected_seeds
        assert 2 not in (state.get("winners_reseeded_rounds") or [])
    finally:
        db.close()
