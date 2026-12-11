"""
================================================================================
FILE GUIDE — group_tiebreakers.py
================================================================================

WHAT THIS FILE DOES
-------------------
Ranks teams inside a tournament group stage when some teams finish with the
same number of wins. This is separate from league tiebreakers (tiebreakers.py):
it uses group-play results, tournament tiebreaker games, and runs-per-out stats.

HOW IT WORKS (HIGH LEVEL)
-------------------------
1. Build each team's group record (W-L, runs, outs from box scores).
2. Repeatedly take the team(s) with the most wins; if only one, they are ranked.
3. If several teams tie on wins, run the tiebreaker ladder for that sub-group.
4. Continue until every entry in the group has a final rank.

TIEBREAKER LADDER (TIED ON WINS)
--------------------------------
Default (no stage.config["tiebreakers"] key, or Default preset):
mini_table → h2h → tiebreaker game(s).

Authored: stage.config["tiebreakers"] is an ordered list of criterion ids
(h2h, run_diff, runs_scored, runs_allowed, mini_table, game, runs_per_out,
runs_allowed_per_ip, runs_scored_per_ab, draw; seed aliases to draw).
The resolver walks that list until the band is fully ordered.

GAC-style ladders that are only h2h / mini_table (no stats, no seed, no game):
a 2-0 series wins the tie; a 1-1 leftover plays a winner-take-all game only when
the knot can change who takes a next-stage spot or a berth (same for 3+ mini-table
games). Seed / stats break leftover ties that cannot change advancement.

MAIN ENTRY POINTS
-----------------
- resolve_group_standings — full ranking; may simulate tiebreaker games.
- resolve_group_standings_preview — same order for UI; never simulates games.
- group_standings_snapshot — API rows with standing, W-L, run diff, win pct.

See function docstrings below for implementation detail.
================================================================================
"""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from backend.game_venue import stamp_game_venue
from backend.models import (
    BoxScoreLinePlayer,
    Game,
    QualifierSpot,
    Team,
    TournamentAdvancementRule,
    TournamentEntry,
    TournamentGame,
    TournamentGroup,
    TournamentStage,
)
from backend.sim.engine import simulate_game
from backend.sim.tiebreaker_criteria import (
    DRAW,
    GAME,
    H2H,
    MINI_TABLE,
    PRESET_DEFAULT,
    RUN_DIFF,
    RUNS_ALLOWED,
    RUNS_ALLOWED_PER_IP,
    RUNS_PER_OUT,
    RUNS_SCORED,
    RUNS_SCORED_PER_AB,
    SEED,
    effective_pool_tiebreakers,
)

# Safety cap on mini-table replay loops (same idea as league MAX_TIE_ROUNDS).
MAX_MINI_TABLE_ROUNDS = 12


# =============================================================================
# DATA TYPES
# =============================================================================


@dataclass
class GroupRecord:
    """
    Accumulated stats for one team within a single group stage.

    Built from final group games (excluding tiebreaker games). Outs come from
    pitcher lines in the box score and drive runs-per-out tiebreakers.
    """

    entry: TournamentEntry
    team: Team
    wins: int = 0
    losses: int = 0
    runs_scored: int = 0
    runs_allowed: int = 0
    at_bats: int = 0
    offensive_outs: int = 0
    defensive_outs: int = 0

    @property
    def runs_per_out(self) -> float:
        """Offensive efficiency: runs scored per offensive out (higher is better)."""
        if self.offensive_outs <= 0:
            return 0.0
        return self.runs_scored / self.offensive_outs

    @property
    def runs_allowed_per_def_out(self) -> float:
        """Defensive efficiency: runs allowed per defensive out (lower is better)."""
        if self.defensive_outs <= 0:
            return float("inf")
        return self.runs_allowed / self.defensive_outs

    @property
    def runs_allowed_per_ip(self) -> float:
        """Runs allowed per pitching IP (defensive outs / 3); lower is better."""
        return self.runs_allowed_per_def_out

    @property
    def runs_scored_per_ab(self) -> float:
        """Offensive rate: runs scored per at-bat (higher is better)."""
        if self.at_bats <= 0:
            return 0.0
        return self.runs_scored / self.at_bats


@dataclass
class GroupTiebreakerContext:
    """
    Cached state for resolving ties within one tournament group.

    Attributes:
        stage: The group stage being resolved.
        group_id: Which pool/group within the stage.
        records: team_id → GroupRecord built from group play.
        games_by_pair: unordered pair of team IDs → list of final group games.
        tiebreaker_game_ids: IDs of tiebreaker games created during this resolve
            (used to avoid duplicate work in one pass).
        criteria: Resolved ordered criterion ids (Default when config omits key).
        rank_prizes: 1-based pool rank → prize tokens (advancement / berths).
            None means unknown (unit tests): play games. A computed map, even
            empty, gates games to knots that can change who gets a prize.
    """

    stage: TournamentStage
    group_id: int
    records: dict[int, GroupRecord]
    games_by_pair: dict[frozenset[int], list[Game]] = field(default_factory=dict)
    tiebreaker_game_ids: set[int] = field(default_factory=set)
    criteria: list[str] | None = None  # None only in unit mocks; resolve fills Default.
    rank_prizes: dict[int, frozenset[str]] | None = None


def _stakes_on_the_line(context: GroupTiebreakerContext, rank_lo: int, rank_hi: int) -> bool:
    """True when ordering ranks rank_lo..rank_hi can change a berth or next-stage spot."""
    prizes = context.rank_prizes
    if prizes is None:
        return True
    if rank_lo >= rank_hi:
        return False
    first = prizes.get(rank_lo, frozenset())
    return any(prizes.get(rank, frozenset()) != first for rank in range(rank_lo + 1, rank_hi + 1))


def _load_group_rank_prizes(
    db: Session,
    stage: TournamentStage,
    group_id: int,
    group_size: int,
) -> dict[int, frozenset[str]]:
    """Map each 1-based pool place to the advancement / berth tokens it earns."""
    prizes: dict[int, set[str]] = defaultdict(set)
    rules = list(
        db.scalars(
            select(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id == stage.id)
        ).all()
    )
    for rule in rules:
        if rule.from_group_id is not None and rule.from_group_id != group_id:
            continue
        token = f"advance:{rule.qualifier_type}:{rule.to_stage_id}:{rule.to_group_id or ''}"
        if rule.qualifier_type == "top_n":
            for rank in range(1, max(1, int(rule.spots or 1)) + 1):
                if rank <= group_size:
                    prizes[rank].add(token)
        elif rule.qualifier_type == "rank_n":
            rank = max(1, int(rule.spots or 1))
            if rank <= group_size:
                prizes[rank].add(token)

    tournament_id = getattr(stage, "tournament_id", None)
    stage_number = int(getattr(stage, "stage_number", 0) or 0)
    max_stage = None
    if tournament_id is not None:
        max_stage = db.scalar(
            select(func.max(TournamentStage.stage_number)).where(
                TournamentStage.tournament_id == tournament_id
            )
        )
    is_last = stage_number == int(max_stage or 0)
    if not rules and is_last and group_size >= 1:
        prizes[1].add("stage_champion")

    if tournament_id is not None:
        spots = list(
            db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == tournament_id)).all()
        )
        group_count = db.scalar(
            select(func.count()).select_from(TournamentGroup).where(TournamentGroup.stage_id == stage.id)
        )
        single_group = int(group_count or 0) <= 1
        for spot in spots:
            source_stage = getattr(spot, "source_stage_number", None)
            if source_stage is not None and int(source_stage) != stage_number:
                continue
            if source_stage is None and not is_last:
                continue
            qualifier_type = spot.qualifier_type or ""
            token = f"berth:{spot.id}:{qualifier_type}"
            if qualifier_type == "group_winners":
                prizes[1].add(token)
            elif qualifier_type == "group_non_winners":
                for rank in range(2, group_size + 1):
                    prizes[rank].add(token)
            elif qualifier_type == "finish_band":
                place_from = int(spot.place_from or 1)
                place_to = int(spot.place_to or place_from)
                for rank in range(place_from, place_to + 1):
                    if 1 <= rank <= group_size:
                        prizes[rank].add(token)
            elif qualifier_type in {"tournament_winner", "tournament_top_n"} and (
                source_stage is not None or single_group
            ):
                prizes[1].add(token)
            elif qualifier_type == "tournament_runner_up" and (source_stage is not None or single_group):
                if group_size >= 2:
                    prizes[2].add(token)

    return {rank: frozenset(prizes.get(rank, set())) for rank in range(1, group_size + 1)}


# =============================================================================
# PUBLIC API
# =============================================================================


def resolve_group_standings(
    db: Session,
    stage: TournamentStage,
    entries: list[TournamentEntry],
    *,
    group_id: int,
    rng: random.Random | None = None,
    allow_simulation: bool = True,
) -> list[TournamentEntry]:
    """
    Return group entries in final rank order (best first).

    May simulate tiebreaker games when allow_simulation is True. Uses a
    deterministic default RNG from tournament_id and group_id when rng is omitted.

    Args:
        entries: All entries for the stage (filtered to group_id internally).
        allow_simulation: When False, unresolved ties use runs-per-out only.

    Returns:
        Ordered list of TournamentEntry for this group only.
    """
    rng = rng or random.Random(stage.tournament_id * 1000 + group_id)
    group_entries = [entry for entry in entries if entry.group_id == group_id]
    if not group_entries:
        return []

    has_regulation = _has_regulation_group_games(db, stage.id, group_id)
    records = _build_group_records(
        db, stage, group_entries, include_tiebreakers=not has_regulation
    )
    # Plain: never invent a round-robin of TB games just because the pool
    # has not been scheduled yet — that ate GAC group W-L and round 2.
    if allow_simulation and not has_regulation:
        allow_simulation = False
    games_by_pair = _pair_games(db, stage.id, group_id)
    context = GroupTiebreakerContext(
        stage=stage,
        group_id=group_id,
        records=records,
        games_by_pair=games_by_pair,
        criteria=effective_pool_tiebreakers(stage.config if isinstance(stage.config, dict) else None),
        rank_prizes=_load_group_rank_prizes(db, stage, group_id, len(group_entries)),
    )

    remaining = group_entries[:]
    ranked: list[TournamentEntry] = []
    while remaining:
        max_wins = max(context.records[entry.team_id].wins for entry in remaining)
        tied = [entry for entry in remaining if context.records[entry.team_id].wins == max_wins]
        if len(tied) == 1:
            ranked.append(tied[0])
            remaining.remove(tied[0])
            continue

        before_count = len(remaining)
        resolved = _resolve_tied_group(
            db,
            context,
            tied,
            rng=rng,
            allow_simulation=allow_simulation,
            rank_start=len(ranked) + 1,
        )
        for entry in resolved:
            ranked.append(entry)
            remaining.remove(entry)
        # Plain: if tie resolution made no progress, shuffle and append rest to avoid infinite loop.
        if len(remaining) >= before_count:
            rng.shuffle(remaining)
            ranked.extend(remaining)
            break

    return ranked


def resolve_group_standings_preview(
    db: Session,
    stage: TournamentStage,
    entries: list[TournamentEntry],
    *,
    group_id: int,
) -> list[TournamentEntry]:
    """
    Read-only group ordering for API previews; never simulates tiebreaker games.

    Same ranking rules as resolve_group_standings, but allow_simulation=False
    so ties fall through to runs-per-out and random shuffle only.
    """
    return resolve_group_standings(
        db,
        stage,
        entries,
        group_id=group_id,
        allow_simulation=False,
    )


def group_standings_snapshot(
    db: Session,
    stage: TournamentStage,
    stage_entries: list[TournamentEntry],
    *,
    group_id: int,
    ordered: list[TournamentEntry] | None = None,
) -> list[dict]:
    """
    Return one standings row per team with tiebreaker-aware rank and record stats.

    Uses preview ordering (no sim games) but includes raw W-L and run differential
    from group play records.

    Args:
        ordered: Optional precomputed preview ordering for this group, so
            callers that already ranked the group don't pay for it twice.

    Returns:
        List of dicts with keys: standing, entry_id, team_id, seed, status,
        wins, losses, run_diff, win_pct.
    """
    group_entries = [entry for entry in stage_entries if entry.group_id == group_id]
    if not group_entries:
        return []

    has_regulation = _has_regulation_group_games(db, stage.id, group_id)
    records = _build_group_records(
        db, stage, group_entries, include_tiebreakers=not has_regulation, load_outs=False
    )
    if ordered is None:
        ordered = resolve_group_standings_preview(db, stage, stage_entries, group_id=group_id)
    rows: list[dict] = []
    for standing, entry in enumerate(ordered, start=1):
        record = records[entry.team_id]
        games_played = record.wins + record.losses
        rows.append(
            {
                "standing": standing,
                "entry_id": entry.id,
                "team_id": entry.team_id,
                "seed": entry.seed,
                "status": entry.status,
                "wins": record.wins,
                "losses": record.losses,
                "run_diff": record.runs_scored - record.runs_allowed,
                "win_pct": record.wins / games_played if games_played else 0.0,
            }
        )
    return rows


# =============================================================================
# RECORD BUILDING
# =============================================================================


def _build_group_records(
    db: Session,
    stage: TournamentStage,
    entries: list[TournamentEntry],
    *,
    include_tiebreakers: bool = False,
    load_outs: bool = True,
) -> dict[int, GroupRecord]:
    """
    Scan all final group games and fill GroupRecord stats per team.

    Ranking skips tiebreaker games. Display snapshots pass include_tiebreakers
    so a group that only played TB games still shows W-L.
    Outs are attributed cross-wise: home offensive outs += away defensive outs.
    At-bats come from batting box-score lines for runs_scored_per_ab.
    """
    team_ids = {entry.team_id for entry in entries}
    records: dict[int, GroupRecord] = {}
    teams_by_id = {
        team.id: team
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all()
    }
    for entry in entries:
        team = teams_by_id.get(entry.team_id)
        if team is None:
            continue
        records[entry.team_id] = GroupRecord(entry=entry, team=team)

    eligible_games = _final_group_games(
        db, stage.id, entries[0].group_id, include_tiebreakers=include_tiebreakers
    )
    eligible_games = [
        game
        for game in eligible_games
        if game.home_team_id in team_ids and game.away_team_id in team_ids
    ]
    game_ids = [game.id for game in eligible_games]
    outs_by_game = _defensive_outs_by_game(db, game_ids) if load_outs else {}
    ab_by_game = _at_bats_by_game(db, game_ids) if load_outs else {}

    for game in eligible_games:
        home = records[game.home_team_id]
        away = records[game.away_team_id]
        home.runs_scored += game.home_score
        away.runs_scored += game.away_score
        home.runs_allowed += game.away_score
        away.runs_allowed += game.home_score

        if game.home_score > game.away_score:
            home.wins += 1
            away.losses += 1
        else:
            away.wins += 1
            home.losses += 1

        game_outs = outs_by_game.get(game.id, {})
        home_def = game_outs.get(game.home_team_id, 0)
        away_def = game_outs.get(game.away_team_id, 0)
        # Plain: your offensive outs = outs recorded against you while you bat.
        home.offensive_outs += away_def
        home.defensive_outs += home_def
        away.offensive_outs += away_def
        away.defensive_outs += away_def

        game_abs = ab_by_game.get(game.id, {})
        home.at_bats += game_abs.get(game.home_team_id, 0)
        away.at_bats += game_abs.get(game.away_team_id, 0)

    return records


# SQLite binds a parameter per IN value; keep batches under the default max (~999).
_SQLITE_IN_CHUNK = 500


def _group_team_ids(db: Session, stage_id: int, group_id: int | None) -> set[int]:
    """Team ids assigned to a pool group (empty when group_id is None)."""
    if group_id is None:
        return set()
    return set(
        db.scalars(
            select(TournamentEntry.team_id).where(
                and_(
                    TournamentEntry.stage_id == stage_id,
                    TournamentEntry.group_id == group_id,
                    TournamentEntry.team_id.is_not(None),
                )
            )
        ).all()
    )


def _group_game_owner_filter(stage_id: int, group_id: int | None, team_ids: set[int]):
    """Match games tagged to the group, or orphan bracket rows both teams belong to."""
    owned = TournamentGame.group_id == group_id
    if not team_ids:
        return and_(TournamentGame.stage_id == stage_id, owned)
    orphan = and_(
        TournamentGame.group_id.is_(None),
        Game.home_team_id.in_(team_ids),
        Game.away_team_id.in_(team_ids),
    )
    return and_(TournamentGame.stage_id == stage_id, or_(owned, orphan))


def _has_regulation_group_games(db: Session, stage_id: int, group_id: int | None) -> bool:
    """True when this pool already has a scheduled or final regulation tournament game."""
    team_ids = _group_team_ids(db, stage_id, group_id)
    row = db.scalar(
        select(Game.id)
        .join(TournamentGame, TournamentGame.game_id == Game.id)
        .where(
            and_(
                _group_game_owner_filter(stage_id, group_id, team_ids),
                Game.game_type == "tournament",
            )
        )
        .limit(1)
    )
    return row is not None


def _final_group_games(
    db: Session,
    stage_id: int,
    group_id: int | None,
    *,
    include_tiebreakers: bool = False,
) -> list[Game]:
    """Load final group games via join (no huge IN lists). Ranking skips tiebreakers.

    Also includes orphan pool games (group_id null) where both clubs sit in this
    group — SIM-349 reclaim path when GAC calendar scheduled pools as brackets.
    """
    team_ids = _group_team_ids(db, stage_id, group_id)
    filters = [
        _group_game_owner_filter(stage_id, group_id, team_ids),
        Game.status == "final",
    ]
    if not include_tiebreakers:
        filters.append(Game.game_type != "tiebreaker")
    return list(
        db.scalars(
            select(Game)
            .join(TournamentGame, TournamentGame.game_id == Game.id)
            .where(and_(*filters))
        ).all()
    )


def _defensive_outs_by_game(db: Session, game_ids: list[int]) -> dict[int, dict[int, int]]:
    """
    Sum defensive outs per (game, team) from pitcher IP lines in one query.

    Returns game_id -> {team_id: defensive outs}. A team's offensive outs are
    the outs recorded by the opposing defense in the same game.
    """
    outs: dict[int, dict[int, int]] = defaultdict(dict)
    if not game_ids:
        return outs
    for start in range(0, len(game_ids), _SQLITE_IN_CHUNK):
        chunk = game_ids[start : start + _SQLITE_IN_CHUNK]
        lines = db.execute(
            select(BoxScoreLinePlayer.game_id, BoxScoreLinePlayer.team_id, BoxScoreLinePlayer.ip).where(
                and_(BoxScoreLinePlayer.game_id.in_(chunk), BoxScoreLinePlayer.is_pitcher.is_(True))
            )
        ).all()
        for game_id, team_id, ip in lines:
            game_outs = outs[game_id]
            game_outs[team_id] = game_outs.get(team_id, 0) + int(round(ip * 3))
    return outs


def _at_bats_by_game(db: Session, game_ids: list[int]) -> dict[int, dict[int, int]]:
    """
    Sum at-bats per (game, team) from batting box-score lines.

    Returns game_id -> {team_id: at_bats}. Used by runs_scored_per_ab.
    """
    abs_by_game: dict[int, dict[int, int]] = defaultdict(dict)
    if not game_ids:
        return abs_by_game
    for start in range(0, len(game_ids), _SQLITE_IN_CHUNK):
        chunk = game_ids[start : start + _SQLITE_IN_CHUNK]
        lines = db.execute(
            select(BoxScoreLinePlayer.game_id, BoxScoreLinePlayer.team_id, BoxScoreLinePlayer.ab).where(
                and_(
                    BoxScoreLinePlayer.game_id.in_(chunk),
                    BoxScoreLinePlayer.is_pitcher.is_(False),
                )
            )
        ).all()
        for game_id, team_id, ab in lines:
            game_abs = abs_by_game[game_id]
            game_abs[team_id] = game_abs.get(team_id, 0) + int(ab or 0)
    return abs_by_game


def _pair_games(db: Session, stage_id: int, group_id: int) -> dict[frozenset[int], list[Game]]:
    """
    Index final non-tiebreaker group games by unordered team pair.

    Used for head-to-head and mini-table tiebreakers.
    """
    games_by_pair: dict[frozenset[int], list[Game]] = defaultdict(list)
    for game in _final_group_games(db, stage_id, group_id):
        key = frozenset({game.home_team_id, game.away_team_id})
        games_by_pair[key].append(game)
    return games_by_pair


# =============================================================================
# TIE RESOLUTION
# =============================================================================


def _resolve_tied_group(
    db: Session,
    context: GroupTiebreakerContext,
    tied_entries: list[TournamentEntry],
    *,
    rng: random.Random,
    allow_simulation: bool = True,
    rank_start: int = 1,
) -> list[TournamentEntry]:
    """
    Order a set of entries that are tied on group wins.

    Walks the resolved criteria ladder (Default when the stage omits
    ``tiebreakers``): mini_table → h2h → game unless authored otherwise.
    """
    if len(tied_entries) == 1:
        return tied_entries

    criteria = context.criteria if context.criteria is not None else list(PRESET_DEFAULT)
    return _order_by_criteria(
        db,
        context,
        tied_entries,
        criteria,
        rng=rng,
        allow_simulation=allow_simulation,
        rank_start=rank_start,
    )


# =============================================================================
# AUTHORED CRITERIA LADDER
# =============================================================================


def _order_by_criteria(
    db: Session,
    context: GroupTiebreakerContext,
    entries: list[TournamentEntry],
    criteria: list[str],
    *,
    rng: random.Random,
    allow_simulation: bool,
    start_index: int = 0,
    rank_start: int = 1,
) -> list[TournamentEntry]:
    """
    Walk authored criteria from start_index until the tied band is fully ordered.

    Each criterion either splits the band into ranked sub-bands (recurse on each)
    or is skipped when it cannot decide. After the list is exhausted, GAC-style
    ladders (only h2h / mini_table) play deciding games when a berth or next-stage
    spot depends on this knot; otherwise seed/shuffle.
    """
    if len(entries) <= 1:
        return entries

    for index in range(start_index, len(criteria)):
        bands = _split_by_criterion(
            db,
            context,
            entries,
            criteria[index],
            rng=rng,
            allow_simulation=allow_simulation,
            rank_start=rank_start,
        )
        if bands is None or (len(bands) == 1 and len(bands[0]) == len(entries)):
            continue

        return _order_split_bands(
            db,
            context,
            bands,
            criteria,
            rng=rng,
            allow_simulation=allow_simulation,
            next_index=index + 1,
            rank_start=rank_start,
        )

    # GAC-style: h2h / mini-table only. A 2-0 series already split above; a 1-1
    # (or a circular 3+ mini-table) plays deciding games instead of ranking by seed
    # when this leftover band can still change who advances or gets a berth.
    if GAME not in criteria and _on_field_series_ladder(criteria):
        bands = _bands_by_tiebreaker_games(
            db,
            context,
            entries,
            rng=rng,
            allow_simulation=allow_simulation,
            rank_start=rank_start,
        )
        if bands is not None and not (len(bands) == 1 and len(bands[0]) == len(entries)):
            return _order_split_bands(
                db,
                context,
                bands,
                criteria,
                rng=rng,
                allow_simulation=allow_simulation,
                next_index=len(criteria),
                rank_start=rank_start,
            )

    return _order_by_seed(context, entries, rng=rng)


def _on_field_series_ladder(criteria: list[str] | None) -> bool:
    """True when authored criteria are only head-to-head / mini-table (GAC pool)."""
    if not criteria:
        return False
    return all(item in {H2H, MINI_TABLE} for item in criteria)


def _order_split_bands(
    db: Session,
    context: GroupTiebreakerContext,
    bands: list[list[TournamentEntry]],
    criteria: list[str],
    *,
    rng: random.Random,
    allow_simulation: bool,
    next_index: int,
    rank_start: int,
) -> list[TournamentEntry]:
    """Flatten ranked sub-bands, walking remaining criteria on leftover ties."""
    ordered: list[TournamentEntry] = []
    offset = rank_start
    for band in bands:
        if len(band) <= 1:
            ordered.extend(band)
        else:
            ordered.extend(
                _order_by_criteria(
                    db,
                    context,
                    band,
                    criteria,
                    rng=rng,
                    allow_simulation=allow_simulation,
                    start_index=next_index,
                    rank_start=offset,
                )
            )
        offset += len(band)
    return ordered


def _split_by_criterion(
    db: Session,
    context: GroupTiebreakerContext,
    entries: list[TournamentEntry],
    criterion: str,
    *,
    rng: random.Random,
    allow_simulation: bool,
    rank_start: int = 1,
) -> list[list[TournamentEntry]] | None:
    """
    Split a tied band by one criterion into ordered sub-bands (best first).

    Returns None when the criterion should be skipped (e.g. game without sim and
    no existing TB results). Returns a single band when values are all equal.
    """
    if criterion in {H2H, MINI_TABLE}:
        return _bands_by_mini_wins(context, entries)

    if criterion == RUN_DIFF:
        return _bands_by_metric(
            entries,
            key=lambda entry: context.records[entry.team_id].runs_scored
            - context.records[entry.team_id].runs_allowed,
            reverse=True,
        )

    if criterion == RUNS_SCORED:
        return _bands_by_metric(
            entries,
            key=lambda entry: context.records[entry.team_id].runs_scored,
            reverse=True,
        )

    if criterion == RUNS_ALLOWED:
        return _bands_by_metric(
            entries,
            key=lambda entry: context.records[entry.team_id].runs_allowed,
            reverse=False,
        )

    if criterion == RUNS_PER_OUT:
        return _bands_by_metric(
            entries,
            key=lambda entry: round(context.records[entry.team_id].runs_per_out, 6),
            reverse=True,
        )

    if criterion == RUNS_ALLOWED_PER_IP:
        return _bands_by_metric(
            entries,
            key=lambda entry: round(context.records[entry.team_id].runs_allowed_per_ip, 6),
            reverse=False,
        )

    if criterion == RUNS_SCORED_PER_AB:
        return _bands_by_metric(
            entries,
            key=lambda entry: round(context.records[entry.team_id].runs_scored_per_ab, 6),
            reverse=True,
        )

    if criterion == GAME:
        return _bands_by_tiebreaker_games(
            db,
            context,
            entries,
            rng=rng,
            allow_simulation=allow_simulation,
            rank_start=rank_start,
        )

    if criterion in {DRAW, SEED}:
        return _bands_by_metric(
            entries,
            key=lambda entry: entry.seed if entry.seed is not None else 999,
            reverse=False,
        )

    return None


def _bands_by_metric(
    entries: list[TournamentEntry],
    *,
    key,
    reverse: bool,
) -> list[list[TournamentEntry]]:
    """Group entries that share the same metric value; order groups best-first."""
    grouped: dict[object, list[TournamentEntry]] = defaultdict(list)
    for entry in entries:
        grouped[key(entry)].append(entry)
    return [grouped[value] for value in sorted(grouped, reverse=reverse)]


def _bands_by_mini_wins(
    context: GroupTiebreakerContext,
    entries: list[TournamentEntry],
) -> list[list[TournamentEntry]]:
    """Split by wins in games among the tied set only (H2H / mini-table)."""
    team_ids = {entry.team_id for entry in entries}
    mini_wins = Counter()
    for pair_key, games in context.games_by_pair.items():
        if not pair_key.issubset(team_ids):
            continue
        for game in games:
            winner = game.home_team_id if game.home_score > game.away_score else game.away_team_id
            mini_wins[winner] += 1
    return _bands_by_metric(entries, key=lambda entry: mini_wins[entry.team_id], reverse=True)


def _bands_by_tiebreaker_games(
    db: Session,
    context: GroupTiebreakerContext,
    entries: list[TournamentEntry],
    *,
    rng: random.Random,
    allow_simulation: bool,
    rank_start: int = 1,
) -> list[list[TournamentEntry]] | None:
    """
    Split by existing TB-game wins; when simulation is allowed and still tied,
    play a single game (2 teams) or mini-table round-robins (3+) until ranked —
    only if this leftover band can change a berth or next-stage spot.
    """
    team_ids = {entry.team_id for entry in entries}
    tb_wins = _tiebreaker_win_counts(db, context, team_ids)
    band_counts = {tb_wins[entry.team_id] for entry in entries}
    if len(band_counts) > 1:
        return _bands_by_metric(entries, key=lambda entry: tb_wins[entry.team_id], reverse=True)

    if not allow_simulation:
        return None
    if not _stakes_on_the_line(context, rank_start, rank_start + len(entries) - 1):
        return None

    if len(entries) == 2:
        # Still tied on TB wins (0-0 or a split). Play a new game, don't reuse
        # the first of a 1-1 pair.
        _simulate_group_tiebreaker_game(db, context, entries[0], entries[1], rng=rng)
        tb_wins = _tiebreaker_win_counts(db, context, team_ids)
        return _bands_by_metric(entries, key=lambda entry: tb_wins[entry.team_id], reverse=True)

    ordered = _round_robin_tiebreaker_games(
        db, context, entries, rng=rng, rank_start=rank_start
    )
    # Round-robin already fully ordered; express as singleton bands.
    return [[entry] for entry in ordered]


def _order_by_seed(
    context: GroupTiebreakerContext,
    entries: list[TournamentEntry],
    *,
    rng: random.Random,
) -> list[TournamentEntry]:
    """Final fallback: lower seed number first; shuffle equal seeds."""
    bands = _bands_by_metric(
        entries,
        key=lambda entry: entry.seed if entry.seed is not None else 999,
        reverse=False,
    )
    ordered: list[TournamentEntry] = []
    for band in bands:
        if len(band) > 1:
            shuffled = band[:]
            rng.shuffle(shuffled)
            ordered.extend(shuffled)
        else:
            ordered.extend(band)
    return ordered


def _resolve_two_team_tie(
    db: Session,
    context: GroupTiebreakerContext,
    entry_a: TournamentEntry,
    entry_b: TournamentEntry,
    *,
    rng: random.Random,
    allow_simulation: bool = True,
    rank_start: int = 1,
) -> list[TournamentEntry]:
    """
    Two-club mini table: group H2H, then play games until one side leads.

    Extra games run only when the leftover 1-1 can change a berth or next-stage
    spot. Returns [winner_entry, loser_entry].
    """
    pair_key = frozenset({entry_a.team_id, entry_b.team_id})
    h2h_games = context.games_by_pair.get(pair_key, [])
    wins = Counter()
    for game in h2h_games:
        winner = game.home_team_id if game.home_score > game.away_score else game.away_team_id
        wins[winner] += 1

    if wins[entry_a.team_id] > wins[entry_b.team_id]:
        return [entry_a, entry_b]
    if wins[entry_b.team_id] > wins[entry_a.team_id]:
        return [entry_b, entry_a]

    team_ids = {entry_a.team_id, entry_b.team_id}
    play_games = allow_simulation and _stakes_on_the_line(context, rank_start, rank_start + 1)
    for _ in range(MAX_MINI_TABLE_ROUNDS):
        tb_wins = _tiebreaker_win_counts(db, context, team_ids)
        if tb_wins[entry_a.team_id] > tb_wins[entry_b.team_id]:
            return [entry_a, entry_b]
        if tb_wins[entry_b.team_id] > tb_wins[entry_a.team_id]:
            return [entry_b, entry_a]
        if not play_games:
            return _break_band_by_runs_outs(context, [entry_a, entry_b], rng=rng)
        _simulate_group_tiebreaker_game(db, context, entry_a, entry_b, rng=rng)

    return _break_band_by_runs_outs(context, [entry_a, entry_b], rng=rng)


def _resolve_multi_team_tie(
    db: Session,
    context: GroupTiebreakerContext,
    tied_entries: list[TournamentEntry],
    *,
    rng: random.Random,
    allow_simulation: bool = True,
    rank_start: int = 1,
) -> list[TournamentEntry]:
    """
    Break a 3+ way tie using a mini-table among tied teams only.

    Counts wins only in games where both teams are in the tied set; groups
    entries by mini-win total (high to low) and resolves each band recursively.
    """
    team_ids = {entry.team_id for entry in tied_entries}
    mini_wins = Counter()
    for pair_key, games in context.games_by_pair.items():
        if not pair_key.issubset(team_ids):
            continue
        for game in games:
            winner = game.home_team_id if game.home_score > game.away_score else game.away_team_id
            mini_wins[winner] += 1

    grouped: dict[int, list[TournamentEntry]] = defaultdict(list)
    for entry in tied_entries:
        grouped[mini_wins[entry.team_id]].append(entry)

    ordered: list[TournamentEntry] = []
    offset = rank_start
    for mini_win_total in sorted(grouped, reverse=True):
        band = grouped[mini_win_total]
        if len(band) == 1:
            ordered.extend(band)
        else:
            ordered.extend(
                _resolve_tied_band(
                    db,
                    context,
                    band,
                    rng=rng,
                    allow_simulation=allow_simulation,
                    rank_start=offset,
                )
            )
        offset += len(band)
    return ordered


def _tiebreaker_win_counts(
    db: Session,
    context: GroupTiebreakerContext,
    team_ids: set[int],
) -> Counter:
    """
    Count wins in already-played tiebreaker games within this group.

    Only final games with game_type=="tiebreaker" involving teams in team_ids.
    """
    wins: Counter = Counter()
    tournament_games = db.scalars(
        select(TournamentGame).where(
            and_(TournamentGame.stage_id == context.stage.id, TournamentGame.group_id == context.group_id)
        )
    ).all()
    for tournament_game in tournament_games:
        game = db.get(Game, tournament_game.game_id)
        if game is None or game.status != "final" or game.game_type != "tiebreaker":
            continue
        if game.home_team_id not in team_ids or game.away_team_id not in team_ids:
            continue
        winner_id = game.home_team_id if game.home_score > game.away_score else game.away_team_id
        wins[winner_id] += 1
    return wins


def _existing_tiebreaker_game(
    db: Session,
    context: GroupTiebreakerContext,
    team_a_id: int,
    team_b_id: int,
) -> Game | None:
    """
    Find an already-final tiebreaker game between two teams in this group, if any.

    Prevents simulating the same pairing twice in one resolution pass.
    """
    pair_key = frozenset({team_a_id, team_b_id})
    tournament_games = db.scalars(
        select(TournamentGame).where(
            and_(TournamentGame.stage_id == context.stage.id, TournamentGame.group_id == context.group_id)
        )
    ).all()
    for tournament_game in tournament_games:
        game = db.get(Game, tournament_game.game_id)
        if game is None or game.status != "final" or game.game_type != "tiebreaker":
            continue
        if frozenset({game.home_team_id, game.away_team_id}) != pair_key:
            continue
        return game
    return None


def _resolve_tied_band(
    db: Session,
    context: GroupTiebreakerContext,
    entries: list[TournamentEntry],
    *,
    rng: random.Random,
    allow_simulation: bool,
    rank_start: int = 1,
) -> list[TournamentEntry]:
    """
    Resolve a sub-group that still shares the same mini-table or TB-win band.

    Two teams → two-team tie. Otherwise use existing TB wins, then mini-table
    games until the band splits (runs-per-out only after the round cap).
    """
    if len(entries) <= 1:
        return entries
    if len(entries) == 2:
        return _resolve_two_team_tie(
            db,
            context,
            entries[0],
            entries[1],
            rng=rng,
            allow_simulation=allow_simulation,
            rank_start=rank_start,
        )

    team_ids = {entry.team_id for entry in entries}
    tb_wins = _tiebreaker_win_counts(db, context, team_ids)
    # Plain: only split by TB wins when this band has differing counts; otherwise
    # _order_entries_by_tiebreaker_wins would recurse forever on an all-tied band.
    band_tb_win_counts = {tb_wins[entry.team_id] for entry in entries}
    if len(band_tb_win_counts) > 1:
        return _order_entries_by_tiebreaker_wins(
            db,
            context,
            entries,
            tb_wins,
            rng=rng,
            allow_simulation=allow_simulation,
            rank_start=rank_start,
        )

    if not allow_simulation:
        return _break_band_by_runs_outs(context, entries, rng=rng)
    if not _stakes_on_the_line(context, rank_start, rank_start + len(entries) - 1):
        return _break_band_by_runs_outs(context, entries, rng=rng)

    return _round_robin_tiebreaker_games(
        db, context, entries, rng=rng, rank_start=rank_start
    )


def _order_entries_by_tiebreaker_wins(
    db: Session,
    context: GroupTiebreakerContext,
    entries: list[TournamentEntry],
    tb_wins: Counter,
    *,
    rng: random.Random,
    allow_simulation: bool,
    rank_start: int = 1,
) -> list[TournamentEntry]:
    """
    Sort entries by tiebreaker-game win count; recurse into tied bands.
    """
    grouped: dict[int, list[TournamentEntry]] = defaultdict(list)
    for entry in entries:
        grouped[tb_wins[entry.team_id]].append(entry)

    ordered: list[TournamentEntry] = []
    offset = rank_start
    for win_total in sorted(grouped, reverse=True):
        band = grouped[win_total]
        if len(band) == 1:
            ordered.extend(band)
        else:
            ordered.extend(
                _resolve_tied_band(
                    db,
                    context,
                    band,
                    rng=rng,
                    allow_simulation=allow_simulation,
                    rank_start=offset,
                )
            )
        offset += len(band)
    return ordered


def _round_robin_tiebreaker_games(
    db: Session,
    context: GroupTiebreakerContext,
    entries: list[TournamentEntry],
    *,
    rng: random.Random,
    reuse_existing: bool = True,
    rounds_left: int | None = None,
    rank_start: int = 1,
) -> list[TournamentEntry]:
    """
    Play a mini-table among tied teams until the ranking splits.

    One round is a game for every pair. A leftover 3+ band (1-1-1 cycle) plays
    another round of *new* games. Two-team leftover bands play a deciding game.
    Runs/out only after MAX_MINI_TABLE_ROUNDS.
    """
    if rounds_left is None:
        rounds_left = MAX_MINI_TABLE_ROUNDS
    if len(entries) <= 1:
        return list(entries)
    if len(entries) == 2:
        return _resolve_two_team_tie(
            db,
            context,
            entries[0],
            entries[1],
            rng=rng,
            allow_simulation=True,
            rank_start=rank_start,
        )
    if rounds_left <= 0:
        return _break_band_by_runs_outs(context, entries, rng=rng)

    wins: Counter = Counter({entry.team_id: 0 for entry in entries})
    for index, entry_a in enumerate(entries):
        for entry_b in entries[index + 1 :]:
            if reuse_existing:
                winner = _simulate_group_tiebreaker_if_needed(db, context, entry_a, entry_b, rng=rng)
            else:
                winner = _simulate_group_tiebreaker_game(db, context, entry_a, entry_b, rng=rng)
            wins[winner.team_id] += 1

    grouped: dict[int, list[TournamentEntry]] = defaultdict(list)
    for entry in entries:
        grouped[wins[entry.team_id]].append(entry)

    ordered: list[TournamentEntry] = []
    offset = rank_start
    for win_total in sorted(grouped, reverse=True):
        band = grouped[win_total]
        if len(band) == 1:
            ordered.extend(band)
        elif len(band) == 2:
            ordered.extend(
                _resolve_two_team_tie(
                    db,
                    context,
                    band[0],
                    band[1],
                    rng=rng,
                    allow_simulation=True,
                    rank_start=offset,
                )
            )
        else:
            ordered.extend(
                _round_robin_tiebreaker_games(
                    db,
                    context,
                    band,
                    rng=rng,
                    reuse_existing=False,
                    rounds_left=rounds_left - 1,
                    rank_start=offset,
                )
            )
        offset += len(band)
    return ordered


def _simulate_group_tiebreaker_if_needed(
    db: Session,
    context: GroupTiebreakerContext,
    entry_a: TournamentEntry,
    entry_b: TournamentEntry,
    *,
    rng: random.Random,
) -> TournamentEntry:
    """
    Return the winner of a pair tiebreaker, reusing an existing game if present.
    """
    existing = _existing_tiebreaker_game(db, context, entry_a.team_id, entry_b.team_id)
    if existing is not None:
        winner_id = existing.home_team_id if existing.home_score > existing.away_score else existing.away_team_id
        return entry_a if winner_id == entry_a.team_id else entry_b
    return _simulate_group_tiebreaker_game(db, context, entry_a, entry_b, rng=rng)


# =============================================================================
# RUNS-PER-OUT FALLBACK
# =============================================================================


def _break_band_by_runs_outs(
    context: GroupTiebreakerContext,
    entries: list[TournamentEntry],
    *,
    rng: random.Random,
) -> list[TournamentEntry]:
    """
    Order entries by runs per offensive out (descending); recurse within bands.
    """
    runs_outs_groups: dict[float, list[TournamentEntry]] = defaultdict(list)
    for entry in entries:
        record = context.records[entry.team_id]
        runs_outs_groups[round(record.runs_per_out, 6)].append(entry)

    ordered: list[TournamentEntry] = []
    for runs_outs in sorted(runs_outs_groups, reverse=True):
        band = runs_outs_groups[runs_outs]
        if len(band) == 1:
            ordered.extend(band)
            continue
        ordered.extend(_break_band_by_ra_per_out(context, band, rng=rng))
    return ordered


def _break_band_by_ra_per_out(
    context: GroupTiebreakerContext,
    entries: list[TournamentEntry],
    *,
    rng: random.Random,
) -> list[TournamentEntry]:
    """
    Order entries by runs allowed per defensive out (ascending); shuffle remaining ties.
    """
    ra_groups: dict[float, list[TournamentEntry]] = defaultdict(list)
    for entry in entries:
        record = context.records[entry.team_id]
        ra_groups[round(record.runs_allowed_per_def_out, 6)].append(entry)

    ordered: list[TournamentEntry] = []
    for ra_per_out in sorted(ra_groups):
        band = ra_groups[ra_per_out][:]
        if len(band) == 1:
            ordered.extend(band)
            continue
        rng.shuffle(band)
        ordered.extend(band)
    return ordered


# =============================================================================
# SIMULATED GROUP TIEBREAKER GAMES
# =============================================================================


def _simulate_group_tiebreaker_game(
    db: Session,
    context: GroupTiebreakerContext,
    entry_a: TournamentEntry,
    entry_b: TournamentEntry,
    *,
    rng: random.Random,
) -> TournamentEntry:
    """
    Create and simulate one tournament tiebreaker game; return the winning entry.

    Higher seed (lower seed number) is home. Links Game + TournamentGame rows
    and records the game id in context.tiebreaker_game_ids.
    """
    tournament = context.stage.tournament
    season = tournament.season if tournament is not None else 2000
    # Plain: lower seed number = better seed = home team in the tiebreaker.
    higher_seed, lower_seed = (entry_a, entry_b) if (entry_a.seed or 999) <= (entry_b.seed or 999) else (entry_b, entry_a)
    home_team = db.get(Team, higher_seed.team_id)
    pair_slot = f"TB-{higher_seed.team_id}-{lower_seed.team_id}"
    prior_pair_games = db.scalar(
        select(func.count(TournamentGame.id)).where(
            TournamentGame.stage_id == context.stage.id,
            TournamentGame.group_id == context.group_id,
            or_(
                TournamentGame.bracket_slot == pair_slot,
                TournamentGame.bracket_slot.like(f"{pair_slot}-%"),
            ),
        )
    ) or 0
    bracket_slot = pair_slot if prior_pair_games == 0 else f"{pair_slot}-{prior_pair_games + 1}"

    game = Game(
        league_id=home_team.league_id if home_team is not None else None,
        tournament_id=context.stage.tournament_id,
        home_team_id=higher_seed.team_id,
        away_team_id=lower_seed.team_id,
        date=date(season, 10, 31),
        season=season,
        home_score=0,
        away_score=0,
        status="scheduled",
        inning_scores=None,
        game_type="tiebreaker",
    )
    stamp_game_venue(db, game, home_team=home_team, stage=context.stage)
    db.add(game)
    db.flush()

    existing_games = db.scalar(
        select(func.max(TournamentGame.round_number))
        .join(Game, Game.id == TournamentGame.game_id)
        .where(
            TournamentGame.stage_id == context.stage.id,
            TournamentGame.group_id == context.group_id,
            Game.game_type == "tournament",
        )
    )
    # Keep TB games off pool round numbers so they cannot block circle-method rounds.
    round_number = max((existing_games or 0) + 1, 100)
    db.add(
        TournamentGame(
            stage_id=context.stage.id,
            group_id=context.group_id,
            bracket_slot=bracket_slot,
            game_id=game.id,
            series_game_number=None,
            round_number=round_number,
            home_team_id=higher_seed.team_id,
            away_team_id=lower_seed.team_id,
        )
    )
    db.flush()
    simulate_game(db, game.id, rng=rng, write_logs=False, flush=True)
    db.refresh(game)
    context.tiebreaker_game_ids.add(game.id)

    winner_id = game.home_team_id if game.home_score > game.away_score else game.away_team_id
    return entry_a if winner_id == entry_a.team_id else entry_b
