"""SIM-408: Super Test Pool Cup (STPC) Group Stage → Final Four advancement."""

from __future__ import annotations

from sqlalchemy import and_, select

from backend.berth_recipes import RECIPE_TOP_N_STAGE
from backend.creation import update_tournament_from_payload
from backend.database import SessionLocal
from backend.models import (
    BerthRecipe,
    Tournament,
    TournamentAdvancementRule,
    TournamentEntry,
    TournamentGame,
    TournamentStage,
    WorldMeta,
)
from backend.seed import seed_database
from backend.sim.calendar import _simulate_stage_round
from backend.sim.tournament_engine import (
    heal_waiting_bracket_stage,
    initialize_stage,
    simulate_bracket_round,
    simulate_pool_stage,
)
from backend.super_test_gac import ABBR_POOL_CUP, apply_super_test_gac_matrix, ensure_super_test_gac_matrix


def _mark_super_test(db) -> None:
    meta = db.get(WorldMeta, 1)
    if meta is None:
        db.add(WorldMeta(id=1, name="Super Test Template", kind="template", source_template="super-test"))
    else:
        meta.name = "Super Test Template"
        meta.source_template = "super-test"
    db.flush()


def _stpc(db) -> Tournament:
    row = db.scalar(select(Tournament).where(Tournament.abbreviation == ABBR_POOL_CUP))
    assert row is not None, "STPC missing after GAC matrix apply"
    return row


def _stages(db, tournament: Tournament) -> tuple[TournamentStage, TournamentStage]:
    stage1 = db.scalar(
        select(TournamentStage).where(
            TournamentStage.tournament_id == tournament.id,
            TournamentStage.stage_number == 1,
        )
    )
    stage2 = db.scalar(
        select(TournamentStage).where(
            TournamentStage.tournament_id == tournament.id,
            TournamentStage.stage_number == 2,
        )
    )
    assert stage1 is not None and stage2 is not None
    return stage1, stage2


def test_stpc_authors_group_stage_top_n_to_final_four() -> None:
    seed_database()
    db = SessionLocal()
    try:
        _mark_super_test(db)
        assert apply_super_test_gac_matrix(db) is True
        db.flush()

        stpc = _stpc(db)
        stage1, stage2 = _stages(db, stpc)
        assert stage1.name == "Group Stage"
        assert stage2.name == "Final Four"

        rules = list(
            db.scalars(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == stage1.id
                )
            ).all()
        )
        assert len(rules) == 1
        assert rules[0].qualifier_type == "top_n"
        assert int(rules[0].spots) == 2
        assert rules[0].to_stage_id == stage2.id

        g03 = db.scalar(
            select(BerthRecipe).where(
                BerthRecipe.source_tournament_id == stpc.id,
                BerthRecipe.kind == RECIPE_TOP_N_STAGE,
            )
        )
        assert g03 is not None
        assert int(g03.source_stage_number or 0) == 2
    finally:
        db.close()


def test_stpc_repair_adds_missing_advancement_without_wiping_berths() -> None:
    seed_database()
    db = SessionLocal()
    try:
        _mark_super_test(db)
        assert apply_super_test_gac_matrix(db) is True
        db.flush()

        stpc = _stpc(db)
        stage1, stage2 = _stages(db, stpc)
        berth_kinds_before = {
            row.kind
            for row in db.scalars(select(BerthRecipe).where(BerthRecipe.source_tournament_id == stpc.id))
        }
        assert RECIPE_TOP_N_STAGE in berth_kinds_before

        for rule in list(
            db.scalars(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == stage1.id
                )
            ).all()
        ):
            db.delete(rule)
        db.flush()
        assert (
            db.scalar(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == stage1.id
                )
            )
            is None
        )

        # Second apply previously early-returned on berth kinds alone — must repair rules.
        assert apply_super_test_gac_matrix(db) is True
        db.flush()

        rules = list(
            db.scalars(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == stage1.id
                )
            ).all()
        )
        assert len(rules) == 1
        assert rules[0].qualifier_type == "top_n"
        assert int(rules[0].spots) == 2
        assert rules[0].to_stage_id == stage2.id

        berth_kinds_after = {
            row.kind
            for row in db.scalars(select(BerthRecipe).where(BerthRecipe.source_tournament_id == stpc.id))
        }
        assert berth_kinds_after == berth_kinds_before

        g03 = db.scalar(
            select(BerthRecipe).where(
                BerthRecipe.source_tournament_id == stpc.id,
                BerthRecipe.kind == RECIPE_TOP_N_STAGE,
            )
        )
        assert g03 is not None
        assert int(g03.source_stage_number or 0) == 2

        assert apply_super_test_gac_matrix(db) is False
    finally:
        db.close()


def test_stpc_group_stage_complete_fills_final_four_bracket() -> None:
    seed_database()
    db = SessionLocal()
    try:
        _mark_super_test(db)
        apply_super_test_gac_matrix(db)
        db.flush()

        stpc = _stpc(db)
        stage1, stage2 = _stages(db, stpc)
        stpc.status = "in_progress"
        db.flush()

        initialize_stage(db, stage1.id)
        db.flush()
        # 8 clubs / 2 groups / 1 game per pair → a handful of pool rounds.
        for _ in range(24):
            result = simulate_pool_stage(db, stage1.id, write_logs=False)
            db.flush()
            if stage1.status == "complete" or result.get("status") == "complete":
                break
        db.refresh(stage1)
        assert stage1.status == "complete", "Group Stage should complete under sim"

        final_four_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)).all()
        )
        assert len(final_four_entries) == 4

        initialize_stage(db, stage2.id)
        db.flush()
        bracket_games = list(
            db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage2.id)).all()
        )
        assert len(bracket_games) >= 1
        assert stage2.format == "single_elim"

        g03 = db.scalar(
            select(BerthRecipe).where(
                BerthRecipe.source_tournament_id == stpc.id,
                BerthRecipe.kind == RECIPE_TOP_N_STAGE,
            )
        )
        assert g03 is not None
        assert int(g03.source_stage_number or 0) == 2
    finally:
        db.close()


def test_stpc_repair_re_advances_when_group_stage_already_complete() -> None:
    """Existing Super Test saves: Group Stage done, Final Four empty → repair fills it."""
    seed_database()
    db = SessionLocal()
    try:
        _mark_super_test(db)
        apply_super_test_gac_matrix(db)
        db.flush()

        stpc = _stpc(db)
        stage1, stage2 = _stages(db, stpc)
        stpc.status = "in_progress"
        db.flush()

        initialize_stage(db, stage1.id)
        db.flush()
        for _ in range(24):
            simulate_pool_stage(db, stage1.id, write_logs=False)
            db.flush()
            db.refresh(stage1)
            if stage1.status == "complete":
                break
        assert stage1.status == "complete"

        # Strip advancement outcome as if rules had never existed.
        for entry in list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)).all()
        ):
            db.delete(entry)
        for rule in list(
            db.scalars(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == stage1.id
                )
            ).all()
        ):
            db.delete(rule)
        for entry in list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage1.id)).all()
        ):
            if entry.status == "advanced":
                entry.status = "active"
        db.flush()
        assert (
            db.scalar(select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)) is None
        )

        assert apply_super_test_gac_matrix(db) is True
        db.flush()

        final_four_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)).all()
        )
        assert len(final_four_entries) == 4
    finally:
        db.close()


def test_stpc_empty_final_four_does_not_ghost_complete() -> None:
    """Calendar must wait for entries instead of marking empty Final Four complete."""
    seed_database()
    db = SessionLocal()
    try:
        _mark_super_test(db)
        apply_super_test_gac_matrix(db)
        db.flush()

        stpc = _stpc(db)
        stage1, stage2 = _stages(db, stpc)
        for rule in list(
            db.scalars(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == stage1.id
                )
            ).all()
        ):
            db.delete(rule)
        db.flush()

        stpc.status = "in_progress"
        initialize_stage(db, stage1.id)
        db.flush()
        for _ in range(24):
            simulate_pool_stage(db, stage1.id, write_logs=False)
            db.flush()
            db.refresh(stage1)
            if stage1.status == "complete":
                break
        assert stage1.status == "complete"
        assert (
            db.scalar(select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)) is None
        )

        payload = simulate_bracket_round(db, stage2.id, write_logs=False)
        db.flush()
        db.refresh(stage2)
        db.refresh(stpc)
        assert payload.get("waiting_for_entries") is True
        assert stage2.status != "complete"
        assert stpc.status != "complete"
    finally:
        db.close()


def test_stpc_repair_reopens_ghost_complete_final_four_for_play() -> None:
    """UAT: after empty Final Four was wrongly completed, repair must restore playability."""
    seed_database()
    db = SessionLocal()
    try:
        _mark_super_test(db)
        apply_super_test_gac_matrix(db)
        db.flush()

        stpc = _stpc(db)
        stage1, stage2 = _stages(db, stpc)
        for rule in list(
            db.scalars(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == stage1.id
                )
            ).all()
        ):
            db.delete(rule)
        db.flush()

        stpc.status = "in_progress"
        initialize_stage(db, stage1.id)
        db.flush()
        for _ in range(24):
            simulate_pool_stage(db, stage1.id, write_logs=False)
            db.flush()
            db.refresh(stage1)
            if stage1.status == "complete":
                break
        assert stage1.status == "complete"

        # Legacy failure mode (pre-guard): empty SE stage marked complete, cup finished.
        stage2.status = "complete"
        stpc.status = "complete"
        db.flush()

        assert apply_super_test_gac_matrix(db) is True
        db.flush()
        db.refresh(stage2)
        db.refresh(stpc)

        final_four_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)).all()
        )
        bracket_games = list(
            db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage2.id)).all()
        )
        assert len(final_four_entries) == 4
        assert len(bracket_games) >= 1
        assert stage2.status == "in_progress"
        assert stpc.status == "in_progress"

        # Calendar can pick Final Four and play a round.
        live = db.scalar(
            select(TournamentStage)
            .where(
                and_(
                    TournamentStage.tournament_id == stpc.id,
                    TournamentStage.status != "complete",
                )
            )
            .order_by(TournamentStage.stage_number)
        )
        assert live is not None
        assert live.id == stage2.id
        payload = _simulate_stage_round(db, live, write_logs=False)
        db.flush()
        assert int(payload.get("games") or 0) >= 1
    finally:
        db.close()


def _complete_group_stage(db, stage1: TournamentStage) -> None:
    initialize_stage(db, stage1.id)
    db.flush()
    for _ in range(24):
        simulate_pool_stage(db, stage1.id, write_logs=False)
        db.flush()
        db.refresh(stage1)
        if stage1.status == "complete":
            break
    assert stage1.status == "complete"


def test_stpc_calendar_heals_empty_final_four_without_matrix_repair() -> None:
    """UAT soft-lock: empty FF returns waiting_for_entries until heal fills + schedules it."""
    seed_database()
    db = SessionLocal()
    try:
        _mark_super_test(db)
        apply_super_test_gac_matrix(db)
        db.flush()

        stpc = _stpc(db)
        stage1, stage2 = _stages(db, stpc)
        stpc.status = "in_progress"
        _complete_group_stage(db, stage1)

        # Strip Final Four as if mid-session never ran matrix repair after GS.
        for entry in list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)).all()
        ):
            db.delete(entry)
        for game in list(
            db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage2.id)).all()
        ):
            db.delete(game)
        stage2.status = "pending"
        stage2.current_bracket_round = None
        db.flush()

        assert (
            db.scalar(select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)) is None
        )

        # heal path used by simulate_bracket_round — no ensure_super_test_gac_matrix.
        assert heal_waiting_bracket_stage(db, stage2) is True
        db.flush()
        db.refresh(stage2)

        final_four_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)).all()
        )
        bracket_games = list(
            db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage2.id)).all()
        )
        assert len(final_four_entries) == 4
        assert len(bracket_games) >= 1

        payload = simulate_bracket_round(db, stage2.id, write_logs=False)
        db.flush()
        assert payload.get("waiting_for_entries") is not True
        assert int(payload.get("games") or 0) >= 1
    finally:
        db.close()


def test_stpc_simulate_heals_waiting_for_entries_inline() -> None:
    """Calendar sim must not soft-lock on empty FF when Group Stage already advanced rules exist."""
    seed_database()
    db = SessionLocal()
    try:
        _mark_super_test(db)
        apply_super_test_gac_matrix(db)
        db.flush()

        stpc = _stpc(db)
        stage1, stage2 = _stages(db, stpc)
        stpc.status = "in_progress"
        _complete_group_stage(db, stage1)

        for entry in list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)).all()
        ):
            db.delete(entry)
        for game in list(
            db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage2.id)).all()
        ):
            db.delete(game)
        stage2.status = "in_progress"
        stage2.current_bracket_round = 1
        db.flush()

        payload = simulate_bracket_round(db, stage2.id, write_logs=False)
        db.flush()
        db.refresh(stage2)
        assert payload.get("waiting_for_entries") is not True
        assert int(payload.get("games") or 0) >= 1
        assert (
            db.scalar(
                select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)
            )
            is not None
        )
    finally:
        db.close()


def test_stpc_mid_tournament_team_edit_applies_with_warning_path() -> None:
    """SIM-408: editing stage/group teams mid-tournament is allowed and rewrites live entries."""
    seed_database()
    db = SessionLocal()
    try:
        _mark_super_test(db)
        apply_super_test_gac_matrix(db)
        db.flush()

        stpc = _stpc(db)
        stage1, stage2 = _stages(db, stpc)
        stpc.status = "in_progress"
        _complete_group_stage(db, stage1)
        assert len(
            list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage2.id)).all())
        ) == 4

        config = dict(stage1.config or {})
        groups = list(config.get("groups") or [])
        assert len(groups) >= 2
        group_a = dict(groups[0])
        group_b = dict(groups[1])
        a_ids = [int(x) for x in (group_a.get("team_ids") or [])]
        b_ids = [int(x) for x in (group_b.get("team_ids") or [])]
        assert len(a_ids) >= 2 and len(b_ids) >= 1
        # Drop one Group A club so the live field actually changes.
        removed = a_ids.pop()
        group_a["team_ids"] = a_ids
        config["groups"] = [group_a, group_b]
        assert removed not in a_ids

        before_count = len(
            list(
                db.scalars(
                    select(TournamentEntry).where(TournamentEntry.stage_id == stage1.id)
                ).all()
            )
        )
        assert before_count >= 8

        updated = update_tournament_from_payload(
            db,
            stpc.id,
            {
                "name": stpc.name,
                "type": stpc.type,
                "team_source": stpc.team_source,
                "season": stpc.season,
                "phase": stpc.phase,
                "status": "in_progress",
                "entry_config": stpc.entry_config,
                "apply_live_team_edits": True,
                "stages": [
                    {
                        "id": stage1.id,
                        "stage_number": 1,
                        "name": stage1.name,
                        "format": stage1.format,
                        "status": "pending",
                        "config": config,
                        "groups": [{"name": g["name"]} for g in config["groups"]],
                        "advancement_rules": [
                            {
                                "from_group": None,
                                "qualifier_type": "top_n",
                                "spots": 2,
                                "to_stage": 2,
                            }
                        ],
                    },
                    {
                        "id": stage2.id,
                        "stage_number": 2,
                        "name": stage2.name,
                        "format": stage2.format,
                        "status": stage2.status,
                        "config": stage2.config or {},
                        "groups": [],
                        "advancement_rules": [],
                    },
                ],
            },
        )
        db.flush()
        assert updated.id == stpc.id

        after_ids = {
            int(entry.team_id)
            for entry in db.scalars(
                select(TournamentEntry).where(TournamentEntry.stage_id == stage1.id)
            ).all()
        }
        assert removed not in after_ids
        assert len(after_ids) == before_count - 1
        db.refresh(stage1)
        assert stage1.status == "pending"
        # Stage 1 schedule cleared so the new field can re-init.
        assert (
            db.scalar(select(TournamentGame).where(TournamentGame.stage_id == stage1.id)) is None
        )
    finally:
        db.close()


def test_ensure_super_test_gac_matrix_reopens_complete_cup_for_calendar() -> None:
    """Ghost-complete STPC must leave complete so Next Event can pick Final Four again."""
    seed_database()
    db = SessionLocal()
    try:
        _mark_super_test(db)
        apply_super_test_gac_matrix(db)
        db.flush()

        stpc = _stpc(db)
        stage1, stage2 = _stages(db, stpc)
        stpc.status = "in_progress"
        _complete_group_stage(db, stage1)

        # Ghost-complete Final Four after entries were filled (prior UAT failure mode).
        for game in list(
            db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage2.id)).all()
        ):
            db.delete(game)
        stage2.status = "complete"
        stpc.status = "complete"
        db.flush()

        assert ensure_super_test_gac_matrix(db) is True
        db.flush()
        db.refresh(stage2)
        db.refresh(stpc)
        assert stpc.status == "in_progress"
        assert stage2.status != "complete"
        assert (
            db.scalar(select(TournamentGame).where(TournamentGame.stage_id == stage2.id)) is not None
        )
    finally:
        db.close()
