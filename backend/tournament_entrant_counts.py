from __future__ import annotations

"""
FILE GUIDE — tournament entrant counts
======================================
What this file does:
    Estimates how many teams enter each stage of a tournament — from actual
    database entries, configured rules, or advancement rule math.

Who calls it:
    serializers.py when showing tournament overview cards and bracket sizes.

Key concepts:
    - source tag: "actual", "configured", or "estimated" tells the UI how reliable the count is.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models import Tournament, TournamentAdvancementRule, TournamentEntry, TournamentGroup, TournamentStage


def count_stage_entries(db: Session, stage_id: int) -> int:
    """Count tournament entry rows for one stage."""
    return db.scalar(
        select(func.count()).select_from(TournamentEntry).where(TournamentEntry.stage_id == stage_id)
    ) or 0


def group_count_for_stage(db: Session, stage: TournamentStage) -> int:
    """How many groups exist in a stage (from DB or stage config)."""
    db_count = db.scalar(
        select(func.count()).select_from(TournamentGroup).where(TournamentGroup.stage_id == stage.id)
    ) or 0
    if db_count:
        return db_count
    config_groups = (stage.config or {}).get("groups") or []
    if config_groups:
        return len(config_groups)
    return 1


def configured_initial_entrant_count(
    tournament: Tournament,
    db: Session,
    first_stage: TournamentStage | None = None,
) -> int | None:
    """Read entrant count from tournament entry_config when no entries exist yet."""
    config = tournament.entry_config or {}

    if tournament.team_source == "national":
        groups = config.get("groups") or []
        if groups:
            return sum(len(group.get("nation_ids") or []) for group in groups)
        nation_ids = config.get("nation_ids") or []
        if nation_ids:
            return len(nation_ids)

    team_ids = config.get("team_ids") or []
    if team_ids:
        return len(team_ids)

    rules = config.get("rules") or []
    if rules:
        return sum(max(0, int(rule.get("spots") or 0)) for rule in rules)

    if first_stage is not None:
        team_count = (first_stage.config or {}).get("team_count")
        if team_count is not None:
            return int(team_count)

    return None


def _advancement_rule_entrant_count(
    db: Session,
    rule: TournamentAdvancementRule,
    stage_counts: dict[int, tuple[int, str]],
) -> int:
    from_stage = db.get(TournamentStage, rule.from_stage_id)
    if from_stage is None:
        return 0

    spots = max(1, int(rule.spots or 1))
    qualifier_type = rule.qualifier_type or "top_n"
    applies_to_all_groups = rule.from_group_id is None

    if qualifier_type == "top_n":
        if applies_to_all_groups:
            return spots * group_count_for_stage(db, from_stage)
        return spots

    if qualifier_type == "rank_n":
        if applies_to_all_groups:
            return group_count_for_stage(db, from_stage)
        return 1

    if qualifier_type in {"winner", "series_winner"}:
        return spots

    if qualifier_type == "round_winners":
        from_count = stage_counts.get(from_stage.id, (0, "unknown"))[0]
        if from_count:
            return max(1, from_count // 2)
        team_count = int((from_stage.config or {}).get("team_count") or 0)
        return max(1, team_count // 2) if team_count else spots

    if qualifier_type == "race_qualified":
        from_count = stage_counts.get(from_stage.id, (0, "unknown"))[0]
        if from_count:
            wins = int((from_stage.config or {}).get("wins_to_advance") or 4)
            losses = int((from_stage.config or {}).get("losses_to_eliminate") or 4)
            if wins == losses and from_count > 0 and (from_count & (from_count - 1)) == 0:
                return from_count // 2
        return from_count // 2 if from_count else spots

    from_count = stage_counts.get(from_stage.id, (0, "unknown"))[0]
    return min(spots, from_count) if from_count else spots


def stage_entrant_count(
    db: Session,
    tournament: Tournament,
    stage: TournamentStage,
    stages: list[TournamentStage],
    stage_counts: dict[int, tuple[int, str]],
) -> tuple[int, str]:
    if stage.id in stage_counts:
        return stage_counts[stage.id]

    actual = count_stage_entries(db, stage.id)
    if actual > 0:
        stage_counts[stage.id] = (actual, "actual")
        return stage_counts[stage.id]

    competitive_numbers = [s.stage_number for s in stages if s.stage_number != 0]
    first_stage_number = min(competitive_numbers) if competitive_numbers else min(s.stage_number for s in stages)
    if stage.stage_number == first_stage_number:
        configured = configured_initial_entrant_count(tournament, db, stage)
        if configured is not None:
            stage_counts[stage.id] = (configured, "configured")
            return stage_counts[stage.id]
        stage_counts[stage.id] = (0, "unknown")
        return stage_counts[stage.id]

    rules = db.scalars(
        select(TournamentAdvancementRule).where(TournamentAdvancementRule.to_stage_id == stage.id)
    ).all()
    if not rules:
        team_count = (stage.config or {}).get("team_count")
        if team_count is not None:
            stage_counts[stage.id] = (int(team_count), "configured")
            return stage_counts[stage.id]
        stage_counts[stage.id] = (0, "unknown")
        return stage_counts[stage.id]

    for rule in rules:
        from_stage = db.get(TournamentStage, rule.from_stage_id)
        if from_stage is not None and from_stage.id not in stage_counts:
            stage_entrant_count(db, tournament, from_stage, stages, stage_counts)

    estimated = sum(_advancement_rule_entrant_count(db, rule, stage_counts) for rule in rules)
    stage_counts[stage.id] = (estimated, "estimated")
    return stage_counts[stage.id]


def tournament_entrant_counts(
    db: Session,
    tournament: Tournament,
    stages: list[TournamentStage] | None = None,
) -> dict[int, tuple[int, str]]:
    """Return entrant count and source tag for every stage in a tournament."""
    if stages is None:
        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number)
            ).all()
        )
    stage_counts: dict[int, tuple[int, str]] = {}
    for stage in stages:
        stage_entrant_count(db, tournament, stage, stages, stage_counts)
    return stage_counts


def tournament_total_entrants(
    db: Session,
    tournament: Tournament,
    stages: list[TournamentStage] | None = None,
) -> tuple[int | None, str]:
    """Return total entrants for the first stage (and how that number was derived)."""
    if stages is None:
        stages = list(
            db.scalars(
                select(TournamentStage)
                .where(TournamentStage.tournament_id == tournament.id)
                .order_by(TournamentStage.stage_number)
            ).all()
        )
    if not stages:
        configured = configured_initial_entrant_count(tournament, db)
        if configured is not None:
            return configured, "configured"
        return None, "unknown"

    counts = tournament_entrant_counts(db, tournament, stages)
    first_stage = next((row for row in stages if row.stage_number != 0), stages[0])
    count, source = counts.get(first_stage.id, (0, "unknown"))
    if count > 0 or source != "unknown":
        return count, source

    configured = configured_initial_entrant_count(tournament, db, first_stage)
    if configured is not None:
        return configured, "configured"
    return None, "unknown"
