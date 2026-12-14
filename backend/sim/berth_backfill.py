"""
FILE GUIDE — chronological berth backfill (SIM-51)
==================================================
What this file does:
    Awards inbound QualifierSpot berths in source-event time order, skipping
    teams that already hold a berth to the same target edition. Later bids
    cascade to the next finisher. Tied leftover clubs are ranked with a mini
    table from existing games; a true leftover tie becomes Stage 0
    "{ABBR} Qualifying Tiebreaker" on the destination when that event starts.

Who calls it:
    tournament_engine.assemble_tournament_from_qualifiers / resolve_qualifier_spots
    at destination start; display preview for berth UI.

Out of scope:
    SIM-48 this/next edition authoring; SIM-49 keep-groups rerandomize.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from backend.enums import season_phase_sort_index
from backend.models import (
    Game,
    League,
    QualifierSpot,
    Team,
    Tournament,
    TournamentAdvancementRule,
    TournamentEntry,
    TournamentGroup,
    TournamentStage,
)

QUALIFYING_TIEBREAKER_STAGE_NUMBER = 0
QUALIFYING_TIEBREAKER_SUFFIX = "Qualifying Tiebreaker"

_RUNNER_UP_TYPES = frozenset({"tournament_runner_up", "league_runner_up"})
_LEAGUE_SKIP_CHAMPION_TYPES = frozenset({"league_at_large", "league_runner_up"})
_TYPE_ORDER = {
    "defending_champion": 0,
    "tournament_winner": 1,
    "league_champion": 1,
    "tournament_runner_up": 2,
    "league_runner_up": 2,
    "league_at_large": 2,
    "tournament_top_n": 3,
    "finish_band": 3,
    "group_winners": 3,
    "group_non_winners": 3,
    "league_top_n": 3,
    "league_table": 3,
    "league_playoff": 3,
    "user_assigned": 4,
}


@dataclass
class DeferredTie:
    """Tied leftover teams that may need a Stage 0 game if still required."""

    spot: QualifierSpot
    source_name: str
    teams: list[Team]
    spots_needed: int
    backfilled: bool = False


@dataclass
class BerthResolution:
    """Result of walking inbound berths in chronological order."""

    teams: list[Team]
    deferred: list[DeferredTie]
    assignments: dict[int, list[Team]] = field(default_factory=dict)
    backfilled: dict[int, bool] = field(default_factory=dict)


def is_qualifying_tiebreaker_stage(stage: TournamentStage | None) -> bool:
    """True for runtime Stage 0 qualifying tiebreakers (not authored stages)."""
    if stage is None:
        return False
    if stage.stage_number == QUALIFYING_TIEBREAKER_STAGE_NUMBER:
        return True
    name = stage.name or ""
    return name.endswith(QUALIFYING_TIEBREAKER_SUFFIX)


def qualifying_tiebreaker_stage_name(tournament: Tournament) -> str:
    """Destination Stage 0 title: '{ABBR} Qualifying Tiebreaker'."""
    abbr = (tournament.abbreviation or tournament.name or "Tournament").strip()
    return f"{abbr} {QUALIFYING_TIEBREAKER_SUFFIX}"


def source_event_name(db: Session, spot: QualifierSpot) -> str:
    """Group label: source tournament or league the berth came from."""
    if spot.source_tournament_id:
        source = db.get(Tournament, spot.source_tournament_id)
        if source is not None:
            return (source.name or source.abbreviation or "Tournament").strip()
    if spot.source_league_id:
        league = db.get(League, spot.source_league_id)
        if league is not None:
            return (league.name or league.abbreviation or "League").strip()
    return "Qualifier"


def order_spots_chronologically(db: Session, spots: list[QualifierSpot]) -> list[QualifierSpot]:
    """Earlier source events first; within an event, winner before runner-up/top-N."""
    return sorted(spots, key=lambda spot: _spot_chrono_key(db, spot))


def resolve_berths_chronologically(
    db: Session,
    spots: list[QualifierSpot],
    *,
    max_teams: int | None = None,
    persist: bool = False,
) -> BerthResolution:
    """Walk spots in time order; skip already-berthed teams; defer true ties."""
    ordered = order_spots_chronologically(db, spots)
    seen: set[int] = set()
    qualified: list[Team] = []
    deferred: list[DeferredTie] = []
    assignments: dict[int, list[Team]] = {spot.id: [] for spot in ordered if spot.id is not None}
    backfilled_map: dict[int, bool] = {spot.id: False for spot in ordered if spot.id is not None}

    def field_full() -> bool:
        return max_teams is not None and len(qualified) >= max_teams

    for spot in ordered:
        if field_full():
            break
        needed = max(1, int(spot.spots or 1))
        if max_teams is not None:
            needed = min(needed, max_teams - len(qualified))
        awarded, backfilled = _award_spot(
            db,
            spot,
            needed=needed,
            seen=seen,
            qualified=qualified,
            deferred=deferred,
        )
        if spot.id is not None:
            assignments[spot.id] = awarded
            backfilled_map[spot.id] = backfilled
        if persist:
            _persist_spot(spot, awarded, needed, backfilled=backfilled)

    still_deferred: list[DeferredTie] = []
    for item in deferred:
        leftover = [team for team in item.teams if team.id not in seen]
        needed = item.spots_needed
        if max_teams is not None:
            needed = min(needed, max(0, max_teams - len(qualified)))
        if needed <= 0 or not leftover:
            continue
        if len(leftover) <= needed:
            extra = leftover[:needed]
            qualified.extend(extra)
            seen.update(team.id for team in extra)
            if item.spot.id is not None:
                assignments.setdefault(item.spot.id, []).extend(extra)
            if persist:
                _persist_spot(
                    item.spot,
                    assignments.get(item.spot.id, extra),
                    max(1, int(item.spot.spots or 1)),
                    backfilled=item.backfilled,
                )
        else:
            still_deferred.append(
                DeferredTie(item.spot, item.source_name, leftover, needed, backfilled=item.backfilled)
            )

    return BerthResolution(
        teams=qualified,
        deferred=still_deferred,
        assignments=assignments,
        backfilled=backfilled_map,
    )


def chronological_berth_display(
    db: Session, spots: list[QualifierSpot]
) -> tuple[dict[int, list[Team]], dict[int, str]]:
    """Teams and fill_state each berth should show after skip/cascade, without writing.

    Finish-band and group-winner rows can award several clubs for one QualifierSpot
    (``spots`` > 1). Callers must show the full list, not only the first team.
    """
    from backend.berth_recipes import FILL_BACKFILLED, FILL_IN

    teams_by_spot: dict[int, list[Team]] = {}
    fill_by_spot: dict[int, str] = {}
    seen_keys: set[frozenset[int]] = set()
    for spot in spots:
        siblings = sibling_spots_for(db, spot)
        key = frozenset(row.id for row in siblings if row.id is not None)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        resolution = resolve_berths_chronologically(db, siblings, persist=False)
        for spot_id, awarded in resolution.assignments.items():
            if not awarded:
                continue
            teams_by_spot[spot_id] = list(awarded)
            fill_by_spot[spot_id] = FILL_BACKFILLED if resolution.backfilled.get(spot_id) else FILL_IN
    return teams_by_spot, fill_by_spot


def preview_team_for_spot(db: Session, spot: QualifierSpot) -> Team | None:
    """First team this spot would award under chronological skip (no DB writes)."""
    siblings = _sibling_spots(db, spot)
    resolution = resolve_berths_chronologically(db, siblings, persist=False)
    awarded = resolution.assignments.get(spot.id) or []
    return awarded[0] if awarded else None


def assemble_qualifying_field(
    db: Session,
    tournament: Tournament,
    spots: list[QualifierSpot],
    main_stage: TournamentStage,
) -> Tournament:
    """Fill destination entries; create Stage 0 only for leftover ties still required."""
    max_teams = int((main_stage.config or {}).get("team_count") or 0) or None
    resolution = resolve_berths_chronologically(
        db, spots, max_teams=max_teams, persist=True
    )
    if resolution.deferred:
        _ensure_qualifying_tiebreaker_stage(db, tournament, main_stage, resolution.deferred)
    _place_resolved_teams_on_main_stage(db, tournament, main_stage, resolution.teams)
    if resolution.teams or resolution.deferred:
        tournament.status = "in_progress"
    db.flush()
    return tournament


def sibling_spots_for(db: Session, spot: QualifierSpot) -> list[QualifierSpot]:
    """All inbound berths for the same destination edition as ``spot``."""
    from backend.qualifier_targets import spots_targeting_tournament

    if spot.target_tournament_id is not None:
        target = db.get(Tournament, spot.target_tournament_id)
        if target is not None:
            matched = spots_targeting_tournament(db, target)
            if matched:
                return matched
        return list(
            db.scalars(
                select(QualifierSpot).where(QualifierSpot.target_tournament_id == spot.target_tournament_id)
            ).all()
        )
    return list(
        db.scalars(
            select(QualifierSpot).where(
                QualifierSpot.target_season == spot.target_season,
                QualifierSpot.target_tournament_id.is_(None),
            )
        ).all()
    ) or [spot]


def _sibling_spots(db: Session, spot: QualifierSpot) -> list[QualifierSpot]:
    return sibling_spots_for(db, spot)


def _spot_chrono_key(db: Session, spot: QualifierSpot) -> tuple:
    type_order = _TYPE_ORDER.get(spot.qualifier_type or "", 9)
    if spot.source_tournament_id:
        source = db.get(Tournament, spot.source_tournament_id)
        if source is not None:
            return (
                int(source.season),
                season_phase_sort_index(source.phase),
                int(source.id),
                type_order,
                int(spot.id or 0),
            )
    season = int(spot.target_season or 0)
    return (
        season,
        season_phase_sort_index("league"),
        10**9,
        type_order,
        int(spot.id or 0),
    )


def _start_place(qualifier_type: str | None) -> int:
    if qualifier_type in _RUNNER_UP_TYPES:
        return 2
    return 1


def _award_spot(
    db: Session,
    spot: QualifierSpot,
    *,
    needed: int,
    seen: set[int],
    qualified: list[Team],
    deferred: list[DeferredTie],
) -> tuple[list[Team], bool]:
    """Award ``needed`` teams from this spot, skipping clubs already in the field."""
    from backend.berth_recipes import FILL_BACKFILLED, FILL_IN

    awarded: list[Team] = []
    backfilled = False
    if needed <= 0:
        return awarded, backfilled

    if (spot.qualifier_type or "") == "user_assigned" and spot.assigned_team_id:
        team = db.get(Team, spot.assigned_team_id)
        if team is not None and team.id not in seen:
            awarded.append(team)
            seen.add(team.id)
            qualified.append(team)
        return awarded, backfilled

    remaining = needed
    assigned_id = spot.assigned_team_id
    already_filled = (spot.fill_state or "") in {FILL_IN, FILL_BACKFILLED} or (spot.status or "") == "confirmed"
    if assigned_id and already_filled:
        team = db.get(Team, assigned_id)
        if team is not None and team.id not in seen:
            awarded.append(team)
            seen.add(team.id)
            qualified.append(team)
            remaining -= 1
            if remaining <= 0:
                return awarded, (spot.fill_state or "") == FILL_BACKFILLED
        elif team is not None:
            backfilled = True

    for place, band, tied in finisher_bands_for_spot(db, spot):
        if remaining <= 0:
            break
        if place < _start_place(spot.qualifier_type):
            continue
        available = [team for team in band if team.id not in seen]
        blocked = [team for team in band if team.id in seen]
        if blocked and not awarded:
            backfilled = True
        if not available:
            continue
        if len(available) <= remaining:
            for team in available:
                awarded.append(team)
                seen.add(team.id)
                qualified.append(team)
                remaining -= 1
                if remaining <= 0:
                    break
            continue
        split = _split_by_mini_table(db, spot, available, remaining)
        if split is not None:
            winners, leftover = split
            if winners:
                backfilled = backfilled or bool(blocked) or bool(awarded)
            for team in winners:
                awarded.append(team)
                seen.add(team.id)
                qualified.append(team)
                remaining -= 1
            if leftover and remaining > 0:
                deferred.append(
                    DeferredTie(
                        spot=spot,
                        source_name=source_event_name(db, spot),
                        teams=list(leftover),
                        spots_needed=remaining,
                        backfilled=backfilled or bool(blocked),
                    )
                )
                remaining = 0
            continue
        deferred.append(
            DeferredTie(
                spot=spot,
                source_name=source_event_name(db, spot),
                teams=list(available),
                spots_needed=remaining,
                backfilled=backfilled or bool(blocked),
            )
        )
        remaining = 0
        break
    return awarded, backfilled


def _split_by_mini_table(
    db: Session,
    spot: QualifierSpot,
    teams: list[Team],
    needed: int,
) -> tuple[list[Team], list[Team]] | None:
    """Rank leftover clubs with a mini table. None means the cutoff is still tied."""
    if needed <= 0 or len(teams) <= needed:
        return list(teams[:needed]), []
    bands = _mini_table_bands(db, spot, teams)
    if not bands:
        return None
    if len(bands) == 1 and (bands[0][2] or len(bands[0][1]) > needed):
        return None
    winners: list[Team] = []
    leftover: list[Team] = []
    remaining = needed
    for _place, group, _tied in bands:
        if remaining <= 0:
            break
        if len(group) <= remaining:
            winners.extend(group)
            remaining -= len(group)
            continue
        leftover = list(group)
        break
    if leftover and not winners:
        return None
    return winners, leftover


def _mini_table_bands(
    db: Session,
    spot: QualifierSpot,
    teams: list[Team],
) -> list[tuple[int, list[Team], bool]]:
    """Rank tied leftover teams by games among themselves (W-L only)."""
    if len(teams) <= 1:
        return [(1, list(teams), False)]
    ids = {team.id for team in teams}
    wins: Counter[int] = Counter()
    losses: Counter[int] = Counter()
    for game in _mini_table_games(db, spot):
        if game.status != "final":
            continue
        home_id = game.home_team_id
        away_id = game.away_team_id
        if home_id not in ids or away_id not in ids:
            continue
        if game.home_score > game.away_score:
            wins[home_id] += 1
            losses[away_id] += 1
        elif game.away_score > game.home_score:
            wins[away_id] += 1
            losses[home_id] += 1

    def record_key(team: Team) -> tuple:
        return (-wins[team.id], losses[team.id])

    ordered = sorted(teams, key=lambda team: (*record_key(team), team.id))
    bands: list[tuple[int, list[Team], bool]] = []
    place = 1
    index = 0
    while index < len(ordered):
        key = record_key(ordered[index])
        group = [team for team in ordered[index:] if record_key(team) == key]
        bands.append((place, group, len(group) > 1))
        place += len(group)
        index += len(group)
    return bands


def _mini_table_games(db: Session, spot: QualifierSpot) -> list[Game]:
    """Games that feed a leftover mini table for this berth source."""
    from backend.qualifier_targets import inferred_source_league_id

    if spot.source_tournament_id:
        return list(
            db.scalars(
                select(Game).where(
                    and_(
                        Game.tournament_id == spot.source_tournament_id,
                        Game.status == "final",
                    )
                )
            ).all()
        )
    league_id = inferred_source_league_id(db, spot)
    if not league_id:
        return []
    season = int(spot.target_season or 0)
    return list(
        db.scalars(
            select(Game).where(
                and_(
                    Game.league_id == league_id,
                    Game.season == season,
                    Game.status == "final",
                    Game.game_type == "regular",
                )
            )
        ).all()
    )


def repair_chronological_berth_assignments(db: Session) -> bool:
    """Re-apply skip/cascade when the same club is stored on two berths to one edition."""
    assigned_spots = list(
        db.scalars(select(QualifierSpot).where(QualifierSpot.assigned_team_id.is_not(None))).all()
    )
    if not assigned_spots:
        return False
    changed = False
    seen_keys: set[frozenset[int]] = set()
    for spot in assigned_spots:
        siblings = sibling_spots_for(db, spot)
        key = frozenset(row.id for row in siblings if row.id is not None)
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        assigned = [row.assigned_team_id for row in siblings if row.assigned_team_id]
        if len(assigned) == len(set(assigned)):
            continue
        before = [(row.id, row.assigned_team_id, row.fill_state, row.status) for row in siblings]
        resolve_berths_chronologically(db, siblings, persist=True)
        after = [(row.id, row.assigned_team_id, row.fill_state, row.status) for row in siblings]
        if before != after:
            changed = True
    if changed:
        db.flush()
    return changed


def _persist_spot(
    spot: QualifierSpot,
    awarded: list[Team],
    needed: int,
    *,
    backfilled: bool = False,
) -> None:
    from backend.berth_recipes import FILL_BACKFILLED, FILL_IN, FILL_PENDING

    if awarded and len(awarded) >= needed:
        spot.status = "confirmed"
        spot.assigned_team_id = awarded[0].id
        spot.fill_state = FILL_BACKFILLED if backfilled else FILL_IN
    elif awarded:
        spot.status = "pending"
        spot.assigned_team_id = awarded[0].id
        spot.fill_state = FILL_BACKFILLED if backfilled else FILL_IN
    else:
        spot.status = "pending"
        spot.assigned_team_id = None
        spot.fill_state = FILL_PENDING


def finisher_bands_for_spot(db: Session, spot: QualifierSpot) -> list[tuple[int, list[Team], bool]]:
    """Ranked bands (place, teams, tied) for one berth source."""
    from backend.qualifier_targets import inferred_source_league_id

    qualifier_type = spot.qualifier_type or ""
    from backend.finish_bands import finish_bands_for_spot

    finish = finish_bands_for_spot(db, spot)
    if finish is not None:
        return finish
    if qualifier_type == "defending_champion":
        from backend.sim.tournament_engine import _resolve_defending_champion_spot

        team = _resolve_defending_champion_spot(db, spot)
        return [(1, [team], False)] if team is not None else []
    if qualifier_type == "league_playoff":
        return _league_playoff_finisher_bands(db, spot)
    league_id = inferred_source_league_id(db, spot)
    stage_number = getattr(spot, "source_stage_number", None)
    if spot.source_tournament_id and stage_number and not qualifier_type.startswith("league_"):
        return tournament_finisher_bands(
            db, spot.source_tournament_id, stage_number=int(stage_number)
        )
    if league_id and qualifier_type.startswith("league_"):
        return _league_finisher_bands(db, spot)
    if spot.source_tournament_id:
        return tournament_finisher_bands(db, spot.source_tournament_id)
    if league_id:
        return _league_finisher_bands(db, spot)
    return []


def tournament_finisher_bands(
    db: Session,
    tournament_id: int,
    *,
    stage_number: int | None = None,
) -> list[tuple[int, list[Team], bool]]:
    """Champion, runner-up, then olympic elim bands, then leftover seeds."""
    from backend.sim.tournament_engine import _tournament_champion_team, _tournament_runner_up_team
    from backend.tournament_champions import stage_champion_team
    from backend.tournament_history import _places_from_elim_losses

    if stage_number is not None:
        champion = stage_champion_team(db, tournament_id, stage_number)
    else:
        champion = _tournament_champion_team(db, tournament_id)
    if champion is None:
        return []

    bands: list[tuple[int, list[Team], bool]] = [(1, [champion], False)]
    taken = {champion.id}
    if stage_number is not None:
        from backend.tournament_champions import stage_runner_up_team

        runner_up = stage_runner_up_team(db, tournament_id, stage_number)
    else:
        runner_up = _tournament_runner_up_team(db, tournament_id)
    if runner_up is not None and runner_up.id not in taken:
        bands.append((2, [runner_up], False))
        taken.add(runner_up.id)

    stages = list(
        db.scalars(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament_id)
            .order_by(TournamentStage.stage_number.asc())
        ).all()
    )
    if stage_number is not None:
        stages = [stage for stage in stages if int(stage.stage_number) == int(stage_number)]
    competitive = [stage for stage in stages if not is_qualifying_tiebreaker_stage(stage)] or stages
    if competitive:
        extras = _places_from_elim_losses(
            db, competitive[-1], excluded=taken, start_place=3, max_place=None
        )
        by_place: dict[int, list[Team]] = defaultdict(list)
        tied_at: dict[int, bool] = {}
        for place, team, tied in extras:
            if team.id in taken:
                continue
            by_place[place].append(team)
            tied_at[place] = tied
            taken.add(team.id)
        for place in sorted(by_place):
            bands.append((place, by_place[place], tied_at[place]))

    entry_query = select(TournamentEntry).where(TournamentEntry.tournament_id == tournament_id)
    if stage_number is not None and competitive:
        entry_query = entry_query.where(TournamentEntry.stage_id == competitive[-1].id)
    leftover_entries = [
        entry
        for entry in db.scalars(entry_query).all()
        if entry.team_id not in taken
    ]
    leftover_entries.sort(key=lambda entry: (entry.seed is None, entry.seed or 10_000, entry.team_id))
    next_place = bands[-1][0] + len(bands[-1][1])
    seed_groups: dict[int, list[Team]] = defaultdict(list)
    for entry in leftover_entries:
        team = db.get(Team, entry.team_id)
        if team is None:
            continue
        seed_groups[entry.seed if entry.seed is not None else 10_000].append(team)
        taken.add(team.id)
    for seed in sorted(seed_groups):
        group = seed_groups[seed]
        bands.append((next_place, group, len(group) > 1))
        next_place += len(group)
    return bands


def _league_finisher_bands(db: Session, spot: QualifierSpot) -> list[tuple[int, list[Team], bool]]:
    from backend.qualifier_targets import inferred_source_league_id
    from backend.sim.tiebreakers import sort_teams_by_record
    from backend.sim.tournament_engine import _league_table_teams_for_season, _tournament_champion_team

    league_id = inferred_source_league_id(db, spot)
    if not league_id:
        return []
    season = int(spot.target_season)
    if spot.source_tournament_id:
        source = db.get(Tournament, spot.source_tournament_id)
        if source is not None:
            season = int(source.season)
    teams = _league_table_teams_for_season(db, league_id=league_id, season=season)
    if not teams or not any(team.wins or team.losses for team in teams):
        return []
    exclude: set[int] = set()
    if (spot.qualifier_type or "") in _LEAGUE_SKIP_CHAMPION_TYPES and spot.source_tournament_id:
        champion = _tournament_champion_team(db, spot.source_tournament_id)
        if champion is not None:
            exclude.add(champion.id)
    ordered = sort_teams_by_record([team for team in teams if team.id not in exclude])
    bands: list[tuple[int, list[Team], bool]] = []
    place = 1
    index = 0
    while index < len(ordered):
        record = (ordered[index].wins, ordered[index].losses)
        group = [team for team in ordered[index:] if (team.wins, team.losses) == record]
        bands.append((place, group, len(group) > 1))
        place += len(group)
        index += len(group)
    return bands


def _record_bands(ordered: list[Team], *, start_place: int, limit: int | None = None) -> list[tuple[int, list[Team], bool]]:
    """One place-band per tied record, optionally stopping after ``limit`` slots."""
    bands: list[tuple[int, list[Team], bool]] = []
    place = start_place
    index = 0
    taken_slots = 0
    while index < len(ordered):
        if limit is not None and taken_slots >= limit:
            break
        record = (ordered[index].wins, ordered[index].losses)
        group = [team for team in ordered[index:] if (team.wins, team.losses) == record]
        bands.append((place, group, len(group) > 1))
        place += len(group)
        index += len(group)
        taken_slots += 1
    return bands


def _league_playoff_finisher_bands(db: Session, spot: QualifierSpot) -> list[tuple[int, list[Team], bool]]:
    """Division winners, then wild cards — or top N — from the league table."""
    from backend.berth_recipes import PLAYOFF_DIVISION_WILDCARDS, PLAYOFF_TOP_N
    from backend.models import BerthRecipe, LeagueDivision
    from backend.qualifier_targets import inferred_source_league_id
    from backend.sim.tiebreakers import sort_teams_by_record
    from backend.sim.tournament_engine import _league_table_teams_for_season

    league_id = inferred_source_league_id(db, spot)
    if not league_id:
        return []
    recipe = db.get(BerthRecipe, spot.recipe_id) if getattr(spot, "recipe_id", None) else None
    mode = (recipe.playoff_mode if recipe is not None else None) or PLAYOFF_TOP_N
    wildcard_spots = int(recipe.wildcard_spots or 0) if recipe is not None else 0
    top_n = int(recipe.top_n or recipe.spots or spot.spots or 1) if recipe is not None else int(spot.spots or 1)
    season = int(spot.target_season)
    if spot.source_tournament_id:
        source = db.get(Tournament, spot.source_tournament_id)
        if source is not None:
            season = int(source.season)
    teams = _league_table_teams_for_season(db, league_id=league_id, season=season)
    if not teams or not any(team.wins or team.losses for team in teams):
        return []
    if mode != PLAYOFF_DIVISION_WILDCARDS:
        return _record_bands(sort_teams_by_record(teams), start_place=1, limit=max(1, top_n))

    divisions = list(
        db.scalars(
            select(LeagueDivision)
            .where(LeagueDivision.league_id == league_id)
            .order_by(LeagueDivision.id.asc())
        ).all()
    )
    by_division: dict[int, list[Team]] = defaultdict(list)
    for team in teams:
        if team.division_id is not None:
            by_division[int(team.division_id)].append(team)
    bands: list[tuple[int, list[Team], bool]] = []
    winner_ids: set[int] = set()
    tied_title_ids: set[int] = set()
    place = 1
    for division in divisions:
        pool = by_division.get(division.id) or []
        if not pool:
            continue
        ordered = sort_teams_by_record(pool)
        record = (ordered[0].wins, ordered[0].losses)
        tied = [team for team in ordered if (team.wins, team.losses) == record]
        bands.append((place, tied, len(tied) > 1))
        place += 1
        if len(tied) == 1:
            winner_ids.add(tied[0].id)
        else:
            tied_title_ids.update(team.id for team in tied)
    if wildcard_spots <= 0:
        return bands
    rest = sort_teams_by_record(
        [team for team in teams if team.id not in winner_ids and team.id not in tied_title_ids]
    )
    bands.extend(_record_bands(rest, start_place=place, limit=wildcard_spots))
    return bands


def plan_tiebreaker_waves(deferred: list[DeferredTie]) -> list[int]:
    """Wave index per deferred tie (SIM-568).

    Ties arrive in calendar order. A tie that shares a club with an earlier tie
    waits until that tie is decided, so it lands one wave later. Ties with no
    shared club stay in wave 0 and play at the same time, as before. A chain
    (A shares with B, B shares with C) plays strictly in calendar order.
    """
    waves: list[int] = []
    team_sets = [{team.id for team in item.teams} for item in deferred]
    for index, ids in enumerate(team_sets):
        wave = 0
        for earlier in range(index):
            if ids & team_sets[earlier]:
                wave = max(wave, waves[earlier] + 1)
        waves.append(wave)
    return waves


def _tiebreaker_stage_config(wave: int, wave_count: int) -> dict:
    config: dict = {
        "groups": [],
        "games_per_pair": 1,
        "keep_groups": True,
        "qualifying_tiebreaker": True,
    }
    if wave_count > 1:
        config["tiebreaker_wave"] = wave + 1
        config["tiebreaker_wave_count"] = wave_count
    return config


def _add_tiebreaker_group(
    db: Session,
    tournament: Tournament,
    stage: TournamentStage,
    main_stage: TournamentStage,
    *,
    name: str,
    teams: list[Team],
    spots: int,
) -> TournamentGroup:
    """One tie = one pool group, one entry per club, top-N advance to the main stage."""
    group = TournamentGroup(stage_id=stage.id, name=name)
    db.add(group)
    db.flush()
    for seed, team in enumerate(teams, start=1):
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=stage.id,
                group_id=group.id,
                team_id=team.id,
                seed=seed,
                status="active",
            )
        )
    db.add(
        TournamentAdvancementRule(
            from_stage_id=stage.id,
            to_stage_id=main_stage.id,
            from_group_id=group.id,
            to_group_id=None,
            qualifier_type="top_n",
            spots=spots,
        )
    )
    return group


def _ensure_qualifying_tiebreaker_stage(
    db: Session,
    tournament: Tournament,
    main_stage: TournamentStage,
    deferred: list[DeferredTie],
) -> TournamentStage:
    """Create the qualifying tiebreaker stage(s) for leftover ties.

    SIM-568: a club can sit in two deferred ties (e.g. Majuro in both the Asian
    Club Cup and WorldWide Fight ties of the 2005 GAC). One stage can hold only
    one entry per club, so overlapping ties play one after another: wave 1 is
    created now with real groups; each later wave is a pending stage whose ties
    are listed under config.waiting_groups and only become groups once the
    earlier wave finishes (see activate_waiting_tiebreakers). With no overlap
    there is exactly one wave: the same single Stage 0 as before.
    """
    existing = [
        stage
        for stage in db.scalars(
            select(TournamentStage)
            .where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number <= QUALIFYING_TIEBREAKER_STAGE_NUMBER,
            )
            .order_by(TournamentStage.stage_number.asc())
        ).all()
        if is_qualifying_tiebreaker_stage(stage)
    ]
    if existing:
        return existing[0]

    used_names: set[str] = set()
    names: list[str] = []
    for item in deferred:
        name = _unique_group_name(item.source_name, used_names)
        used_names.add(name)
        names.append(name)

    waves = plan_tiebreaker_waves(deferred)
    wave_count = (max(waves) + 1) if waves else 1
    stages: list[TournamentStage] = []
    for wave in range(wave_count):
        # Plain: the last wave is Stage 0; earlier waves count down (-1, -2, ...)
        # so the calendar (lowest unfinished stage first) plays them in order.
        stage = TournamentStage(
            tournament_id=tournament.id,
            stage_number=QUALIFYING_TIEBREAKER_STAGE_NUMBER - (wave_count - 1 - wave),
            name=qualifying_tiebreaker_stage_name(tournament),
            format="pool_play",
            config=_tiebreaker_stage_config(wave, wave_count),
            status="pending",
        )
        db.add(stage)
        stages.append(stage)
    db.flush()

    groups_by_wave: dict[int, list[dict]] = defaultdict(list)
    waiting_by_wave: dict[int, list[dict]] = defaultdict(list)
    team_sets = [{team.id for team in item.teams} for item in deferred]
    for index, (item, name, wave) in enumerate(zip(deferred, names, waves)):
        if wave == 0:
            groups_by_wave[wave].append({"name": name, "team_ids": [team.id for team in item.teams]})
            _add_tiebreaker_group(
                db,
                tournament,
                stages[wave],
                main_stage,
                name=name,
                teams=list(item.teams),
                spots=item.spots_needed,
            )
            continue
        waiting_on = [
            names[earlier]
            for earlier in range(index)
            if team_sets[index] & team_sets[earlier]
        ]
        waiting_by_wave[wave].append(
            {
                "name": name,
                "spots": int(item.spots_needed),
                "source_spot_id": item.spot.id,
                "candidate_team_ids": [team.id for team in item.teams],
                "candidate_team_names": [team.name for team in item.teams],
                "waiting_on": waiting_on,
            }
        )

    for wave, stage in enumerate(stages):
        config = dict(stage.config or {})
        config["groups"] = groups_by_wave.get(wave, [])
        if waiting_by_wave.get(wave):
            config["waiting_groups"] = waiting_by_wave[wave]
        stage.config = config

    tournament.stage_count = (tournament.stage_count or 0) + wave_count
    db.flush()
    return stages[0]


def _main_stage_for(db: Session, tournament_id: int) -> TournamentStage | None:
    stages = db.scalars(
        select(TournamentStage)
        .where(TournamentStage.tournament_id == tournament_id)
        .order_by(TournamentStage.stage_number.asc())
    ).all()
    return next((stage for stage in stages if not is_qualifying_tiebreaker_stage(stage)), None)


def _next_finishers_for_spot(
    db: Session,
    spot: QualifierSpot,
    needed: int,
    excluded: set[int],
) -> tuple[list[Team], list[Team], int]:
    """Next clubs in line for spot after the excluded clubs.

    Returns (direct qualifiers, still-tied clubs, spots those tied clubs play for).
    """
    qualified: list[Team] = []
    taken = set(excluded)
    for place, band, _tied in finisher_bands_for_spot(db, spot):
        if needed <= 0:
            break
        if place < _start_place(spot.qualifier_type):
            continue
        available = [team for team in band if team.id not in taken]
        if not available:
            continue
        if len(available) <= needed:
            qualified.extend(available)
            taken.update(team.id for team in available)
            needed -= len(available)
            continue
        split = _split_by_mini_table(db, spot, available, needed)
        if split is not None:
            winners, leftover = split
            qualified.extend(winners)
            taken.update(team.id for team in winners)
            needed -= len(winners)
            if leftover and needed > 0:
                return qualified, list(leftover), needed
            continue
        return qualified, available, needed
    return qualified, [], 0


def activate_waiting_tiebreakers(db: Session, finished_stage: TournamentStage) -> TournamentStage | None:
    """Turn the next wave's waiting ties into real groups once a wave finishes (SIM-568).

    Rules (Jack, SIM-568):
    * A club that won an earlier tie is already in the main field, so it is
      dropped from the later tie; a club that lost stays in and still plays.
    * If dropping clubs leaves a tie with no more clubs than spots, the tie is
      skipped and those clubs qualify directly. Spots still open are backfilled
      with the next finishers from that berth's source event.
    * Waves play strictly in calendar order; a wave left with nothing to play
      is removed and the next wave is checked.
    """
    if finished_stage.status != "complete" or not is_qualifying_tiebreaker_stage(finished_stage):
        return None
    if int(finished_stage.stage_number) >= QUALIFYING_TIEBREAKER_STAGE_NUMBER:
        return None
    tournament = db.get(Tournament, finished_stage.tournament_id)
    if tournament is None:
        return None
    db.flush()
    while True:
        next_stage = db.scalar(
            select(TournamentStage)
            .where(
                TournamentStage.tournament_id == tournament.id,
                TournamentStage.stage_number > finished_stage.stage_number,
                TournamentStage.stage_number <= QUALIFYING_TIEBREAKER_STAGE_NUMBER,
            )
            .order_by(TournamentStage.stage_number.asc())
        )
        if next_stage is None or not is_qualifying_tiebreaker_stage(next_stage):
            return None
        config = dict(next_stage.config or {})
        waiting = list(config.get("waiting_groups") or [])
        if not waiting:
            return None
        main_stage = _main_stage_for(db, tournament.id)
        if main_stage is None:
            return None

        main_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == main_stage.id)).all()
        )
        field_ids = {entry.team_id for entry in main_entries}
        next_seed = max((entry.seed or 0 for entry in main_entries), default=0) + 1
        in_stage_ids = {
            entry.team_id
            for entry in db.scalars(
                select(TournamentEntry).where(TournamentEntry.stage_id == next_stage.id)
            ).all()
        }
        groups_config = list(config.get("groups") or [])
        skipped: list[dict] = list(config.get("skipped_groups") or [])

        for spec in waiting:
            spots = max(1, int(spec.get("spots") or 1))
            candidate_ids = [int(team_id) for team_id in spec.get("candidate_team_ids") or []]
            candidates = [
                team
                for team in (db.get(Team, team_id) for team_id in candidate_ids)
                if team is not None and team.id not in field_ids and team.id not in in_stage_ids
            ]
            if len(candidates) > spots:
                groups_config.append({"name": spec["name"], "team_ids": [team.id for team in candidates]})
                _add_tiebreaker_group(
                    db, tournament, next_stage, main_stage, name=spec["name"], teams=candidates, spots=spots
                )
                in_stage_ids.update(team.id for team in candidates)
                continue

            # Plain: no more clubs than spots — skip the tie, clubs go straight in,
            # and any open spot goes to the next finishers from that source event.
            direct = list(candidates)
            backfilled: list[Team] = []
            still_tied: list[Team] = []
            tied_spots = 0
            open_spots = spots - len(direct)
            source_spot_id = spec.get("source_spot_id")
            spot = db.get(QualifierSpot, source_spot_id) if source_spot_id else None
            if open_spots > 0 and spot is not None:
                excluded = field_ids | in_stage_ids | set(candidate_ids)
                backfilled, still_tied, tied_spots = _next_finishers_for_spot(db, spot, open_spots, excluded)
            for team in direct + backfilled:
                db.add(
                    TournamentEntry(
                        tournament_id=tournament.id,
                        stage_id=main_stage.id,
                        group_id=None,
                        team_id=team.id,
                        seed=next_seed,
                        status="active",
                    )
                )
                next_seed += 1
                field_ids.add(team.id)
            if still_tied and tied_spots > 0:
                groups_config.append({"name": spec["name"], "team_ids": [team.id for team in still_tied]})
                _add_tiebreaker_group(
                    db, tournament, next_stage, main_stage, name=spec["name"], teams=still_tied, spots=tied_spots
                )
                in_stage_ids.update(team.id for team in still_tied)
            skipped.append(
                {
                    "name": spec["name"],
                    "qualified_team_ids": [team.id for team in direct],
                    "qualified_team_names": [team.name for team in direct],
                    "backfilled_team_ids": [team.id for team in backfilled],
                    "backfilled_team_names": [team.name for team in backfilled],
                    "replayed_team_ids": [team.id for team in still_tied],
                }
            )

        config.pop("waiting_groups", None)
        config["groups"] = groups_config
        if skipped:
            config["skipped_groups"] = skipped
        next_stage.config = config
        db.flush()
        if groups_config:
            return next_stage
        # Plain: nothing left to play in this wave — drop it and check the next one.
        db.delete(next_stage)
        tournament.stage_count = max(0, (tournament.stage_count or 0) - 1)
        db.flush()


def _unique_group_name(base: str, used: set[str]) -> str:
    name = (base or "Qualifier")[:120]
    if name not in used:
        return name
    suffix = 2
    while True:
        candidate = f"{base[:110]} ({suffix})"[:120]
        if candidate not in used:
            return candidate
        suffix += 1


def _place_resolved_teams_on_main_stage(
    db: Session,
    tournament: Tournament,
    main_stage: TournamentStage,
    teams: list[Team],
) -> None:
    from backend.sim.tiebreakers import sort_teams_by_record

    if not teams:
        return
    ordered = sort_teams_by_record(teams)
    existing = {
        entry.team_id
        for entry in db.scalars(
            select(TournamentEntry).where(
                TournamentEntry.tournament_id == tournament.id,
                TournamentEntry.stage_id == main_stage.id,
            )
        ).all()
    }
    for seed, team in enumerate(ordered, start=1):
        if team.id in existing:
            continue
        db.add(
            TournamentEntry(
                tournament_id=tournament.id,
                stage_id=main_stage.id,
                group_id=None,
                team_id=team.id,
                seed=seed,
                status="active",
            )
        )
    db.flush()
