"""
FILE GUIDE — finish-band and per-group berths (SIM-306)
=======================================================
What this file does:
    Turns a finished pool table into the teams a finish band, group-winner,
    or rest-of-group berth should take. Conferences use one table (places
    1–4 / 5–8 / 9–12). Multi-group events take rank 1 in each group, or
    everyone else.

Who calls it:
    berth_backfill.finisher_bands_for_spot, when the qualifier type is one
    of those three.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import QualifierSpot, Team, TournamentEntry, TournamentGroup, TournamentStage
from backend.sim.group_tiebreakers import resolve_group_standings_preview

_FINISH_TYPES = frozenset({"finish_band", "group_winners", "group_non_winners"})


def finish_bands_for_spot(db: Session, spot: QualifierSpot) -> list[tuple[int, list[Team], bool]] | None:
    """Ranked bands for a finish-band berth, or None when this spot is another kind."""
    qualifier_type = spot.qualifier_type or ""
    if qualifier_type not in _FINISH_TYPES:
        return None
    orders = _group_orders(db, spot)
    if qualifier_type == "group_winners":
        teams = [group[0] for group in orders if group]
    elif qualifier_type == "group_non_winners":
        teams = [team for group in orders for team in group[1:]]
    else:
        teams = _finish_band_teams(orders, spot)
    bands: list[tuple[int, list[Team], bool]] = []
    for index, team in enumerate(teams, start=1):
        bands.append((index, [team], False))
    return bands


def _finish_band_teams(orders: list[list[Team]], spot: QualifierSpot) -> list[Team]:
    """Places place_from–place_to from the single conference table."""
    place_from = int(spot.place_from or 1)
    place_to = int(spot.place_to or place_from)
    if len(orders) != 1:
        # A multi-group finish band is not a conference table. Callers that
        # want rank 1 in each group use group_winners instead.
        picked: list[Team] = []
        for group in orders:
            picked.extend(group[place_from - 1 : place_to])
        return picked
    table = orders[0]
    return table[place_from - 1 : place_to]


def _group_orders(db: Session, spot: QualifierSpot) -> list[list[Team]]:
    """Each pool group, best finish first. Empty when the source has no stage."""
    if not spot.source_tournament_id:
        return []
    stage_query = select(TournamentStage).where(TournamentStage.tournament_id == spot.source_tournament_id)
    if spot.source_stage_number:
        stage_query = stage_query.where(TournamentStage.stage_number == int(spot.source_stage_number))
    stages = list(db.scalars(stage_query.order_by(TournamentStage.stage_number)).all())
    stage = next((row for row in stages if int(row.stage_number or 0) > 0), None)
    if stage is None:
        return []
    entries = list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    )
    groups = list(
        db.scalars(
            select(TournamentGroup).where(TournamentGroup.stage_id == stage.id).order_by(TournamentGroup.id)
        ).all()
    )
    if not groups:
        return []
    orders: list[list[Team]] = []
    for group in groups:
        ordered_entries = resolve_group_standings_preview(db, stage, entries, group_id=group.id)
        teams: list[Team] = []
        for entry in ordered_entries:
            team = db.get(Team, entry.team_id)
            if team is not None:
                teams.append(team)
        orders.append(teams)
    return orders
