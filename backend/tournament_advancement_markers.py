"""
FILE GUIDE — tournament pool advancement markers
================================================
Advancement markers (z/y/x/v/wc) for tournament pool/group standings.

What this file does:
    Shows which teams are on track to advance from pool play or Swiss groups,
    using the same z/v/wc markers as league standings but within each group.

Who calls it:
    serializers.py when building tournament group standings for the UI.

Key concepts:
    - Pool formats: pool_play, swiss, round_robin use group standings.
    - Preview: uses tiebreaker preview logic, not simulated tiebreaker games.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy.orm import Session

from backend.models import TournamentAdvancementRule, TournamentEntry, TournamentStage
from backend.standings_advancement import MARKER_PRIORITY, _append_marker

_POOL_FORMATS = frozenset({"pool_play", "swiss", "swiss_pool_race", "round_robin"})


def _marker_for_pool_rule(*, qualifier_type: str, pool_rank: int, spots: int) -> str | None:
    if qualifier_type == "top_n":
        if pool_rank == 1:
            return "z"
        if spots > 1 and 2 <= pool_rank <= spots:
            return "v"
        return None
    if qualifier_type == "rank_n":
        rank = max(1, spots)
        if pool_rank == rank:
            return "wc"
        return None
    return None


def _ordered_group_entries_preview(
    db: Session,
    stage: TournamentStage,
    entries: list[TournamentEntry],
    group_id: int,
    ordered_cache: dict[int, list[TournamentEntry]] | None = None,
) -> list[TournamentEntry]:
    """Rank group entries using the same tiebreakers as advancement (read-only).

    Pass ordered_cache to reuse results across calls: ranking a group scans all
    of its games and box scores, which is expensive on large tournaments.
    """
    if ordered_cache is not None and group_id in ordered_cache:
        return ordered_cache[group_id]

    from backend.sim.group_tiebreakers import resolve_group_standings_preview

    ordered = resolve_group_standings_preview(db, stage, entries, group_id=group_id)
    if ordered_cache is not None:
        ordered_cache[group_id] = ordered
    return ordered


def compute_pool_advancement_markers(
    db: Session,
    stage: TournamentStage,
    advancement_rules: list[TournamentAdvancementRule],
    stage_entries: list[TournamentEntry],
    *,
    ordered_cache: dict[int, list[TournamentEntry]] | None = None,
) -> dict[int, list[str]]:
    """Preview pool advancement markers from stage advancement rules."""
    if stage.format not in _POOL_FORMATS or not advancement_rules:
        return {}

    if ordered_cache is None:
        ordered_cache = {}
    markers: dict[int, list[str]] = defaultdict(list)
    group_ids = sorted({entry.group_id for entry in stage_entries if entry.group_id is not None})

    for rule in advancement_rules:
        target_groups = [rule.from_group_id] if rule.from_group_id is not None else group_ids
        for group_id in target_groups:
            if group_id is None:
                continue
            ordered = _ordered_group_entries_preview(db, stage, stage_entries, group_id, ordered_cache)
            if rule.qualifier_type == "top_n":
                for pool_rank, entry in enumerate(ordered[: rule.spots], start=1):
                    marker = _marker_for_pool_rule(
                        qualifier_type="top_n",
                        pool_rank=pool_rank,
                        spots=rule.spots,
                    )
                    _append_marker(markers, entry.team_id, marker)
            elif rule.qualifier_type == "rank_n":
                rank = max(1, rule.spots)
                if len(ordered) >= rank:
                    entry = ordered[rank - 1]
                    marker = _marker_for_pool_rule(
                        qualifier_type="rank_n",
                        pool_rank=rank,
                        spots=rule.spots,
                    )
                    _append_marker(markers, entry.team_id, marker)
            elif rule.qualifier_type == "race_qualified":
                for entry in stage_entries:
                    if entry.group_id == group_id and entry.status == "advanced":
                        _append_marker(markers, entry.team_id, "z")

    return {team_id: marker_list for team_id, marker_list in markers.items() if marker_list}


def compute_pool_standing_map(
    db: Session,
    stage: TournamentStage,
    stage_entries: list[TournamentEntry],
    *,
    ordered_cache: dict[int, list[TournamentEntry]] | None = None,
) -> dict[int, int]:
    """Return team_id -> rank within its group using W-L preview ordering."""
    if stage.format not in _POOL_FORMATS:
        return {}

    standings: dict[int, int] = {}
    group_ids = sorted({entry.group_id for entry in stage_entries if entry.group_id is not None})
    for group_id in group_ids:
        ordered = _ordered_group_entries_preview(db, stage, stage_entries, group_id, ordered_cache)
        for rank, entry in enumerate(ordered, start=1):
            standings[entry.team_id] = rank
    return standings
