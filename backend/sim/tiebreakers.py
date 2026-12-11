"""
================================================================================
FILE GUIDE — tiebreakers.py
================================================================================

WHAT THIS FILE DOES
-------------------
When two or more teams finish with the same win-loss record and there are not
enough playoff spots (or table-champion slots) for all of them, this module
decides who gets in and who stays out.

It is used for regular-season league standings: division winners, wild cards,
and similar "pick N teams from a tied group" problems.

HOW IT WORKS (HIGH LEVEL)
-------------------------
1. Sort teams by record (most wins, fewest losses).
2. Walk record groups from best to worst until all spots are filled.
3. If a record group has more teams than open spots, break the tie using:
   - Optional preference for teams that already earned a spot elsewhere
   - Head-to-head record, then run differential and related stats
   - Simulated tiebreaker games (when enabled), with formats that depend on
     how many teams are tied and how many spots remain

Authored ladders: pass ``tiebreakers`` (ordered criterion ids) on
``select_teams_with_tiebreakers`` or store them on tournament entry_config.
Omit → today's MLB-style hardcoded chain. ``game`` in the list enables
simulated games; absence forces stats/seed only.

KEY CONCEPTS
------------
- mode: "playoff_entry" vs "table_champion" affects default tiebreaker-game use.
- prefer_team_ids: teams already selected (e.g. division winners) get priority
  when breaking ties among remaining wild-card candidates.
- use_tiebreaker_games: when False, ties are broken by stats only (no sim games).
- criteria: optional authored ordered list (see tiebreaker_criteria.py).

MAIN ENTRY POINTS
-----------------
- select_teams_with_tiebreakers — pick `spots` teams from a list.
- resolve_combined_division_wildcard_spots — division + wildcard in one pass
  when every tied team shares the same division.

See individual function docstrings below for format details (2-team, 3-team
round robin, 4-team brackets, power-of-two elimination, etc.).
================================================================================
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from backend.game_venue import stamp_game_venue
from backend.models import Game, Team
from backend.sim.engine import simulate_game
from backend.sim.tiebreaker_criteria import (
    DRAW,
    GAME,
    H2H,
    MINI_TABLE,
    RUN_DIFF,
    RUNS_ALLOWED,
    RUNS_ALLOWED_PER_IP,
    RUNS_PER_OUT,
    RUNS_SCORED,
    RUNS_SCORED_PER_AB,
    SEED,
    parse_tiebreakers,
)
from backend.team_records import build_team_run_lookup

# =============================================================================
# CONSTANTS
# =============================================================================

# Placeholder date for tiebreaker games (not tied to the real calendar).
EPOCH_DATE = date(2000, 1, 1)

# Safety cap on round-robin / iterative tiebreaker loops.
MAX_TIE_ROUNDS = 12


# =============================================================================
# RECORD SORTING HELPERS
# =============================================================================


def team_record_key(
    team: Team,
    record_lookup: dict[int, tuple[int, int]] | None = None,
) -> tuple[int, int, str, str]:
    """
    Build a sort key for one team: best record first, then alphabetical tiebreak.

  Returns a tuple where negative wins sorts higher (more wins = better),
  losses sort ascending (fewer losses = better), then name/nickname for stability.
    """
    wins, losses = (record_lookup or {}).get(team.id, (team.wins, team.losses))
    return (-wins, losses, team.name, team.nick_name or "")


def sort_teams_by_record(
    teams: list[Team],
    record_lookup: dict[int, tuple[int, int]] | None = None,
) -> list[Team]:
    """Return a new list of teams sorted from best record to worst."""
    return sorted(teams, key=lambda team: team_record_key(team, record_lookup))


# =============================================================================
# CONFIGURATION
# =============================================================================


@dataclass
class TiebreakerContext:
    """
    Shared settings passed through the tiebreaker resolution pipeline.

    Attributes:
        season: Season year used when querying head-to-head games and run totals.
        prefer_team_ids: Team IDs that already hold a spot and should win
            tiebreaks against non-preferred teams when possible.
        rng: Random source for coin flips, bracket shuffles, and sim variance.
        mode: Context label ("playoff_entry", "table_champion", etc.) that
            influences default tiebreaker-game behavior.
        league_id: League scope for run lookups; inferred from teams if omitted.
        use_tiebreaker_games: When True, unresolved ties may be settled by
            simulated games; when False, only the standings chain is used.
        criteria: Authored ordered criterion ids, or None for the legacy chain.
        record_lookup: Optional alternate records used to rank candidate pools.
    """

    season: int
    prefer_team_ids: set[int] = field(default_factory=set)
    rng: random.Random = field(default_factory=random.Random)
    mode: str = "playoff_entry"
    league_id: int | None = None
    use_tiebreaker_games: bool = True
    criteria: list[str] | None = None
    record_lookup: dict[int, tuple[int, int]] | None = None


# =============================================================================
# PUBLIC API
# =============================================================================


def select_teams_with_tiebreakers(
    db: Session,
    teams: list[Team],
    spots: int,
    *,
    season: int,
    prefer_team_ids: set[int] | None = None,
    rng: random.Random | None = None,
    mode: str = "playoff_entry",
    league_id: int | None = None,
    use_tiebreaker_games: bool | None = None,
    tiebreakers: list[str] | None = None,
    entry_config: dict[str, Any] | None = None,
    record_lookup: dict[int, tuple[int, int]] | None = None,
) -> list[Team]:
    """
    Pick up to `spots` teams from `teams`, breaking record ties as needed.

    Teams with better win-loss records are always chosen before worse ones.
    Only teams tied on identical (wins, losses) enter the tiebreaker logic.

    Args:
        db: Database session for queries and simulated games.
        teams: Candidate teams (typically already filtered to one pool).
        spots: How many teams to select.
        season: Season for stats and game lookups.
        prefer_team_ids: IDs that should win intra-tie priority when applicable.
        rng: Optional deterministic random source.
        mode: "table_champion" / "playoff_entry" etc.; affects game defaults.
        league_id: Override league for run metrics.
        use_tiebreaker_games: Force games on/off; None = mode-based default.
        tiebreakers: Optional authored criteria list (overrides entry_config).
        entry_config: Optional tournament entry_config; reads ``tiebreakers`` key.

    Returns:
        Up to `spots` teams in selection order (best record groups first).
    """
    if spots <= 0 or not teams:
        return []

    criteria = tiebreakers if tiebreakers is not None else parse_tiebreakers(entry_config)

    # Plain: authored ``game`` controls sim games when a ladder is present;
    # otherwise table champions and playoff berths normally play TB games.
    if use_tiebreaker_games is None:
        if criteria is not None:
            use_tiebreaker_games = GAME in criteria
        else:
            use_tiebreaker_games = mode in {"table_champion", "playoff_entry"}

    context = TiebreakerContext(
        season=season,
        prefer_team_ids=prefer_team_ids or set(),
        rng=rng or random.Random(),
        mode=mode,
        league_id=league_id or (teams[0].league_id if teams else None),
        use_tiebreaker_games=use_tiebreaker_games,
        criteria=criteria,
        record_lookup=record_lookup,
    )
    return _select_from_record_groups(db, teams, spots, context)


def resolve_combined_division_wildcard_spots(
    db: Session,
    teams: list[Team],
    *,
    division_spots: int,
    wildcard_spots: int,
    season: int,
    prefer_team_ids: set[int] | None = None,
    rng: random.Random | None = None,
    division_count: int = 2,
    league_id: int | None = None,
    entry_config: dict | None = None,
    division_record_lookup: dict[int, tuple[int, int]] | None = None,
) -> tuple[list[Team], list[Team]]:
    """
    Allocate division-winner and wildcard spots when all tied teams share one division.

    First fills division spots (mode "table_champion", games always on).
    Then fills wildcards from the remainder, preferring teams that already won
    a division spot when breaking further ties.

    Args:
        division_count: Number of divisions in the league; used to decide whether
            wildcard tiebreakers use simulated games (<=2 divisions → games on).
        entry_config: Optional tournament entry_config with authored tiebreakers.

    Returns:
        (division_winners, wildcards) — two lists, possibly empty.
    """
    from backend.sim.tiebreaker_criteria import parse_tiebreakers

    resolved_league_id = league_id or (teams[0].league_id if teams else None)
    authored = parse_tiebreakers(entry_config)
    division_games = None if authored is not None else True
    wildcard_games = None if authored is not None else (division_count <= 2)
    division_winners = select_teams_with_tiebreakers(
        db,
        teams,
        division_spots,
        season=season,
        prefer_team_ids=prefer_team_ids,
        rng=rng,
        mode="table_champion",
        league_id=resolved_league_id,
        use_tiebreaker_games=division_games,
        entry_config=entry_config,
        record_lookup=division_record_lookup,
    )
    winner_ids = {team.id for team in division_winners}
    remaining = [team for team in teams if team.id not in winner_ids]
    if wildcard_spots <= 0 or not remaining:
        return division_winners, []

    # Plain: division winners are added to prefer_team_ids so they keep priority
    # if wildcard tiebreakers still involve overlapping candidates.
    wildcards = select_teams_with_tiebreakers(
        db,
        remaining,
        wildcard_spots,
        season=season,
        prefer_team_ids=(prefer_team_ids or set()) | winner_ids,
        rng=rng,
        mode="playoff_entry",
        league_id=resolved_league_id,
        use_tiebreaker_games=wildcard_games,
        entry_config=entry_config,
    )
    return division_winners, wildcards


# =============================================================================
# RECORD GROUP SELECTION
# =============================================================================


def _select_from_record_groups(
    db: Session,
    teams: list[Team],
    spots: int,
    context: TiebreakerContext,
) -> list[Team]:
    """
    Walk win-loss buckets from best to worst until `spots` teams are chosen.

    Teams with identical (wins, losses) are processed as one group. If the
    whole group fits in remaining slots, all are taken (sorted by name). If not,
    _break_tie_group runs the full tiebreaker pipeline for that group.
    """
    grouped: dict[tuple[int, int], list[Team]] = defaultdict(list)
    for team in teams:
        grouped[(context.record_lookup or {}).get(team.id, (team.wins, team.losses))].append(team)

    selected: list[Team] = []
    # Plain: sort groups by (-wins, +losses) so best records are consumed first.
    for wins, losses in sorted(grouped.keys(), key=lambda item: (-item[0], item[1])):
        if len(selected) >= spots:
            break
        group = grouped[(wins, losses)]
        slots_left = spots - len(selected)
        if len(group) <= slots_left:
            selected.extend(sort_teams_by_record(group, context.record_lookup))
            continue
        selected.extend(_break_tie_group(db, group, slots_left, context))
    return selected[:spots]


def _break_tie_group(
    db: Session,
    teams: list[Team],
    spots: int,
    context: TiebreakerContext,
) -> list[Team]:
    """
    Break a tie among teams that already share the same win-loss record.

    Splits the group into "preferred" (already holding another spot) vs "others".
    Preferred teams fill slots first; any leftover slots go to the rest via
    _resolve_spots (stats and/or games).
    """
    if len(teams) <= spots:
        return sort_teams_by_record(teams, context.record_lookup)

    preferred = sort_teams_by_record(
        [team for team in teams if team.id in context.prefer_team_ids],
        context.record_lookup,
    )
    others = sort_teams_by_record(
        [team for team in teams if team.id not in context.prefer_team_ids],
        context.record_lookup,
    )

    if len(preferred) >= spots:
        if len(preferred) == spots:
            return preferred
        # Plain: even among preferred teams, we may still need to cut the list.
        return _resolve_spots(db, preferred, spots, context)

    selected = preferred[:]
    slots_left = spots - len(selected)
    if others:
        selected.extend(_resolve_spots(db, others, slots_left, context))
    elif len(selected) > spots:
        selected = _resolve_spots(db, selected, spots, context)
    return selected[:spots]


def _resolve_spots(
    db: Session,
    teams: list[Team],
    spots: int,
    context: TiebreakerContext,
) -> list[Team]:
    """
    Choose `spots` winners from a pool that still needs breaking.

    If the pool is small enough, return all. Otherwise either use the standings
    chain (no games) or game-based formats via _resolve_with_games.
    """
    pool = sort_teams_by_record(teams, context.record_lookup)
    if len(pool) <= spots:
        return pool[:spots]
    if context.criteria is not None:
        return _resolve_by_authored_criteria(db, pool, spots, context)
    if not context.use_tiebreaker_games:
        return _resolve_by_standings_chain(db, pool, spots, context)
    return _resolve_with_games(db, pool, spots, context)


def _resolve_by_authored_criteria(
    db: Session,
    teams: list[Team],
    spots: int,
    context: TiebreakerContext,
) -> list[Team]:
    """
    Rank a tied pool with the authored criteria list, then take the top `spots`.

    Stats criteria run first via the standings-chain picker. When ``game`` is
    in the list and games are enabled, remaining oversize pools dispatch to
    the existing game formats.
    """
    criteria = context.criteria or []
    wants_games = context.use_tiebreaker_games and GAME in criteria
    stats_only = [c for c in criteria if c != GAME]

    if wants_games:
        # Plain: try stats first; if the pool is still larger than spots after
        # a stats-only pass would need further cuts, fall through to games.
        # For multi-spot selection with games, reuse _resolve_with_games which
        # already handles formats — but compare via authored stats inside
        # two-team paths when criteria is set.
        return _resolve_with_games(db, teams, spots, context)

    # Stats / seed only: walk standings chain using authored compare order.
    saved = context.criteria
    context.criteria = stats_only if stats_only else [SEED]
    try:
        return _resolve_by_standings_chain(db, teams, spots, context)
    finally:
        context.criteria = saved


# =============================================================================
# STANDINGS CHAIN (NO SIMULATED GAMES)
# =============================================================================


def _resolve_by_standings_chain(
    db: Session,
    teams: list[Team],
    spots: int,
    context: TiebreakerContext,
) -> list[Team]:
    """
    Repeatedly pick the best team by the standings chain until `spots` remain.

    Each iteration removes one team from the pool (the current "winner" of the
    chain comparison) until the pool size equals `spots` or only one team left.
    """
    remaining = teams[:]
    selected: list[Team] = []
    while remaining and len(selected) < spots:
        if len(remaining) == 1:
            selected.append(remaining[0])
            break
        ranked = _rank_by_standings_chain(db, remaining, context)
        selected.append(ranked[0])
        remaining = [team for team in remaining if team.id != ranked[0].id]
    return selected[:spots]


def _rank_by_standings_chain(db: Session, teams: list[Team], context: TiebreakerContext) -> list[Team]:
    """
    Order teams using standings criteria without playing games.

    Legacy comparison order (pairwise): head-to-head W-L, season run differential,
    runs scored, runs allowed (lower better), head-to-head run stats, then
    random coin flip. When ``context.criteria`` is set, walk that list instead
    (mini_table maps to h2h; runs_per_out maps to run_diff; game is skipped).
    Returns a full ordering with the best team first.
    """
    if len(teams) <= 1:
        return teams

    metrics = _team_metrics(db, teams, context)

    def compare(a: Team, b: Team) -> int:
        """Return -1 if a is better than b, +1 if worse, for standings chain."""
        if context.criteria is not None:
            return _compare_by_authored_criteria(db, a, b, metrics, context)

        h2h = _head_to_head_record(db, a.id, b.id, context)
        if h2h[0] != h2h[1]:
            return -1 if h2h[0] > h2h[1] else 1

        ma, mb = metrics[a.id], metrics[b.id]
        if ma["run_diff"] != mb["run_diff"]:
            return -1 if ma["run_diff"] > mb["run_diff"] else 1
        if ma["runs_scored"] != mb["runs_scored"]:
            return -1 if ma["runs_scored"] > mb["runs_scored"] else 1
        if ma["runs_allowed"] != mb["runs_allowed"]:
            return -1 if ma["runs_allowed"] < mb["runs_allowed"] else 1

        h2h_runs = _head_to_head_runs(db, a.id, b.id, context)
        if h2h_runs["run_diff"] != 0:
            return -1 if h2h_runs["run_diff"] > 0 else 1
        if h2h_runs["runs_scored"] != 0:
            return -1 if h2h_runs["runs_scored"] > 0 else 1
        if h2h_runs["runs_allowed"] != 0:
            return -1 if h2h_runs["runs_allowed"] < 0 else 1

        if context.rng.random() < 0.5:
            return -1
        return 1

    ordered = teams[:]
    ordered.sort(key=lambda team: team.name)
    # Plain: find any team that beats every other team in pairwise compare;
    # if none is dominant, fall back to record sort (should be identical records).
    for index, candidate in enumerate(list(ordered)):
        better = True
        for other in ordered:
            if other.id == candidate.id:
                continue
            if compare(candidate, other) > 0:
                better = False
                break
        if better:
            return [candidate] + [team for team in ordered if team.id != candidate.id]
    return sort_teams_by_record(ordered, context.record_lookup)


def _compare_by_authored_criteria(
    db: Session,
    a: Team,
    b: Team,
    metrics: dict[int, dict[str, int]],
    context: TiebreakerContext,
) -> int:
    """Pairwise compare using authored criteria; -1 if a better, +1 if b better."""
    decisive = _decisive_authored_compare(db, a, b, metrics, context)
    if decisive is not None:
        return decisive
    if context.rng.random() < 0.5:
        return -1
    return 1


def _decisive_authored_compare(
    db: Session,
    a: Team,
    b: Team,
    metrics: dict[int, dict[str, int]],
    context: TiebreakerContext,
) -> int | None:
    """
    Return -1/1 when authored stats criteria decide; None if still tied.

    Skips ``game`` and ``seed`` (those are handled by callers).
    """
    ma, mb = metrics[a.id], metrics[b.id]
    for criterion in context.criteria or []:
        if criterion in {GAME, SEED, DRAW}:
            continue
        if criterion in {H2H, MINI_TABLE}:
            h2h = _head_to_head_record(db, a.id, b.id, context)
            if h2h[0] != h2h[1]:
                return -1 if h2h[0] > h2h[1] else 1
            continue
        # League tables lack outs/AB rate columns; map rate criteria to run stats.
        if criterion in {RUN_DIFF, RUNS_PER_OUT, RUNS_SCORED_PER_AB}:
            if ma["run_diff"] != mb["run_diff"]:
                return -1 if ma["run_diff"] > mb["run_diff"] else 1
            continue
        if criterion == RUNS_SCORED:
            if ma["runs_scored"] != mb["runs_scored"]:
                return -1 if ma["runs_scored"] > mb["runs_scored"] else 1
            continue
        if criterion in {RUNS_ALLOWED, RUNS_ALLOWED_PER_IP}:
            if ma["runs_allowed"] != mb["runs_allowed"]:
                return -1 if ma["runs_allowed"] < mb["runs_allowed"] else 1
            continue
    return None


def _criteria_before_game(criteria: list[str] | None) -> list[str]:
    """Return authored criteria that appear before the first ``game`` entry."""
    before: list[str] = []
    for criterion in criteria or []:
        if criterion == GAME:
            break
        before.append(criterion)
    return before


# =============================================================================
# GAME-BASED TIE RESOLUTION
# =============================================================================


def _resolve_with_games(
    db: Session,
    teams: list[Team],
    spots: int,
    context: TiebreakerContext,
) -> list[Team]:
    """
    Pick a tiebreaker format based on team count and how many spots remain.

    Dispatches to two-team mini table, 3-team round robin, 4-team brackets,
    power-of-two elimination, large-group round robin, split groups, or a
    generic knockout chain when no specialized format applies.
    """
    count = len(teams)
    if count == 2 and spots == 1:
        winner = _two_team_mini_table(db, teams[0], teams[1], context)
        return [winner]
    if count == 3:
        return _three_team_round_robin(db, teams, spots=spots, context=context)
    if count == 4 and spots == 1:
        return [_four_team_single_elim(db, teams, context)]
    if count == 4 and spots == 2:
        return _four_team_double_elim(db, teams, context)
    if count == 4 and spots == 3:
        return _four_team_three_spots(db, teams, context)
    if count >= 5 and _is_power_of_two(count) and spots == 1:
        return [_power_of_two_single_elim(db, teams, context)]
    if count >= 5 and _is_power_of_two(count) and spots == 2:
        return _power_of_two_double_elim(db, teams, context)
    if count >= 5 and spots == 1:
        return _large_group_round_robin(db, teams, spots=1, context=context)
    if count >= 5 and spots > 1:
        return _split_group_spot_resolution(db, teams, spots, context)
    return _play_knockout_chain(db, teams, spots, context)


def _two_team_tiebreaker_game(db: Session, team_a: Team, team_b: Team, context: TiebreakerContext) -> Team:
    """
    Decide a two-team tie: standings criteria first, then one sim game.

    Uses authored criteria when set; otherwise legacy H2H → run stats → game.
    Home team for the sim is chosen at random.
    """
    metrics = _team_metrics(db, [team_a, team_b], context)
    if context.criteria is not None:
        saved = context.criteria
        context.criteria = _criteria_before_game(context.criteria)
        try:
            decisive = _decisive_authored_compare(db, team_a, team_b, metrics, context)
        finally:
            context.criteria = saved
        if decisive is not None:
            return team_a if decisive < 0 else team_b
        if GAME not in saved and not context.use_tiebreaker_games:
            return team_a if context.rng.random() < 0.5 else team_b
    else:
        h2h = _head_to_head_record(db, team_a.id, team_b.id, context)
        if h2h[0] != h2h[1]:
            return team_a if h2h[0] > h2h[1] else team_b

        ma, mb = metrics[team_a.id], metrics[team_b.id]
        if ma["run_diff"] != mb["run_diff"]:
            return team_a if ma["run_diff"] > mb["run_diff"] else team_b
        if ma["runs_scored"] != mb["runs_scored"]:
            return team_a if ma["runs_scored"] > mb["runs_scored"] else team_b
        if ma["runs_allowed"] != mb["runs_allowed"]:
            return team_a if ma["runs_allowed"] < mb["runs_allowed"] else team_b

    home_team, away_team = team_a, team_b
    if context.rng.random() < 0.5:
        home_team, away_team = away_team, home_team
    return _simulate_tiebreaker_game(db, home_team, away_team, context)


def _play_mini_table_game(db: Session, team_a: Team, team_b: Team, context: TiebreakerContext) -> Team:
    """Simulate one mini-table game; home/away is a coin flip."""
    home_team, away_team = team_a, team_b
    if context.rng.random() < 0.5:
        home_team, away_team = away_team, home_team
    return _simulate_tiebreaker_game(db, home_team, away_team, context)


def _two_team_mini_table(db: Session, team_a: Team, team_b: Team, context: TiebreakerContext) -> Team:
    """
    Two-club mini table: season H2H first, then games until one side leads.

    A split series is not broken by run differential. Play games until one
    club has more mini-table wins (one extra game is enough unless a game ties).
    """
    h2h = _head_to_head_record(db, team_a.id, team_b.id, context)
    if h2h[0] != h2h[1]:
        return team_a if h2h[0] > h2h[1] else team_b

    played = {team_a.id: 0, team_b.id: 0}
    winner = team_a
    for _ in range(MAX_TIE_ROUNDS):
        winner = _play_mini_table_game(db, team_a, team_b, context)
        played[winner.id] += 1
        if played[team_a.id] != played[team_b.id]:
            return winner
    return winner


def _three_team_round_robin(
    db: Session,
    teams: list[Team],
    *,
    spots: int,
    context: TiebreakerContext,
) -> list[Team]:
    """
    Three-team mini table: score existing H2H first, then play games until broken.

    A 2-0 (or 0-2) mini-table decides the cutoff. A 1-1-1 cycle — from season
    head-to-head or from a played round — starts another round of games. Stats
    are only a last-resort cap after MAX_TIE_ROUNDS.
    """
    pool = teams[:3]
    for round_index in range(MAX_TIE_ROUNDS):
        wins: dict[int, int] = {team.id: 0 for team in pool}
        for index, team_a in enumerate(pool):
            for team_b in pool[index + 1 :]:
                if round_index == 0:
                    h2h = _head_to_head_record(db, team_a.id, team_b.id, context)
                    if h2h[0] != h2h[1]:
                        winner = team_a if h2h[0] > h2h[1] else team_b
                    else:
                        winner = _play_mini_table_game(db, team_a, team_b, context)
                else:
                    winner = _play_mini_table_game(db, team_a, team_b, context)
                wins[winner.id] += 1
        if spots == 1:
            leaders = [team for team in pool if wins[team.id] == 2]
            if len(leaders) == 1:
                return leaders
            # 1-1-1: play the mini table again.
            continue
        eliminated = [team for team in pool if wins[team.id] == 0]
        if len(eliminated) == 1:
            survivors = [team for team in pool if team.id != eliminated[0].id]
            if len(survivors) == spots:
                return survivors
        if eliminated:
            pool = [team for team in pool if team.id not in {item.id for item in eliminated}]
            if len(pool) == spots:
                return pool
            if len(pool) == 2 and spots == 1:
                return [_play_mini_table_game(db, pool[0], pool[1], context)]
    return _rank_by_standings_chain(db, teams[:3], context)[:spots]


def _four_team_single_elim(db: Session, teams: list[Team], context: TiebreakerContext) -> Team:
    """
    One spot among four: shuffled sequential bracket (W semis → W final).

    Not a true fixed bracket tree; winners advance in shuffle order through
    three head-to-head tiebreaker games.
    """
    shuffled = teams[:]
    context.rng.shuffle(shuffled)
    winner = _two_team_tiebreaker_game(db, shuffled[0], shuffled[1], context)
    winner = _two_team_tiebreaker_game(db, winner, shuffled[2], context)
    return _two_team_tiebreaker_game(db, winner, shuffled[3], context)


def _four_team_double_elim(db: Session, teams: list[Team], context: TiebreakerContext) -> list[Team]:
    """
    Two spots among four: winners-bracket champ plus losers-bracket champ.

    First round produces two winners and two losers; losers play for the
    second qualifying spot.
    """
    shuffled = teams[:]
    context.rng.shuffle(shuffled)
    w1 = _two_team_tiebreaker_game(db, shuffled[0], shuffled[1], context)
    l1 = shuffled[1] if w1.id == shuffled[0].id else shuffled[0]
    w2 = _two_team_tiebreaker_game(db, shuffled[2], shuffled[3], context)
    l2 = shuffled[3] if w2.id == shuffled[2].id else shuffled[2]
    losers_winner = _two_team_tiebreaker_game(db, l1, l2, context)
    return [w1, losers_winner]


def _four_team_three_spots(db: Session, teams: list[Team], context: TiebreakerContext) -> list[Team]:
    """
    Three spots among four: two semifinal winners plus a third-place game.

    The two semifinal losers play for the last spot; all three winners advance.
    """
    shuffled = teams[:]
    context.rng.shuffle(shuffled)
    game_a = _two_team_tiebreaker_game(db, shuffled[0], shuffled[1], context)
    loser_a = shuffled[1] if game_a.id == shuffled[0].id else shuffled[0]
    game_b = _two_team_tiebreaker_game(db, shuffled[2], shuffled[3], context)
    loser_b = shuffled[3] if game_b.id == shuffled[2].id else shuffled[2]
    third = _two_team_tiebreaker_game(db, loser_a, loser_b, context)
    return [game_a, game_b, third]


def _power_of_two_single_elim(db: Session, teams: list[Team], context: TiebreakerContext) -> Team:
    """
    Single-elimination bracket for 8, 16, etc. teams (power of two).

    Pairwise winners advance until one champion remains.
    """
    shuffled = teams[:]
    context.rng.shuffle(shuffled)
    winners = shuffled[:]
    while len(winners) > 1:
        next_round: list[Team] = []
        for index in range(0, len(winners), 2):
            next_round.append(_two_team_tiebreaker_game(db, winners[index], winners[index + 1], context))
        winners = next_round
    return winners[0]


def _power_of_two_double_elim(db: Session, teams: list[Team], context: TiebreakerContext) -> list[Team]:
    """
    Double-elimination for power-of-two sized fields needing two qualifiers.

    Runs a winners bracket to a champ, feeds losers into a losers bracket,
    and returns [winners_champ, losers_champ].
    """
    shuffled = teams[:]
    context.rng.shuffle(shuffled)
    winners_bracket = shuffled[:]
    losers_bracket: list[Team] = []
    while len(winners_bracket) > 1:
        next_winners: list[Team] = []
        for index in range(0, len(winners_bracket), 2):
            winner = _two_team_tiebreaker_game(db, winners_bracket[index], winners_bracket[index + 1], context)
            loser = winners_bracket[index + 1] if winner.id == winners_bracket[index].id else winners_bracket[index]
            next_winners.append(winner)
            losers_bracket.append(loser)
        winners_bracket = next_winners
    winners_champ = winners_bracket[0]
    while len(losers_bracket) > 1:
        next_losers: list[Team] = []
        carry: Team | None = None
        for index in range(0, len(losers_bracket), 2):
            if index + 1 >= len(losers_bracket):
                # Plain: odd count in losers bracket — bye carries forward.
                carry = losers_bracket[index]
                break
            next_losers.append(
                _two_team_tiebreaker_game(db, losers_bracket[index], losers_bracket[index + 1], context)
            )
        if carry is not None:
            next_losers.append(carry)
        losers_bracket = next_losers
    losers_champ = losers_bracket[0]
    return [winners_champ, losers_champ]


def _large_group_round_robin(db: Session, teams: list[Team], *, spots: int, context: TiebreakerContext) -> list[Team]:
    """
    Round-robin among 5+ teams when only one (or few) spots are needed.

    Each round: full pairwise play, keep win leaders; if one leader, they
    take a spot and recurse for remaining spots; tied leaders play knockout
  for one survivor plus carry the rest.
    """
    pool = teams[:]
    for _ in range(MAX_TIE_ROUNDS):
        if len(pool) <= spots:
            return pool[:spots]
        wins: dict[int, int] = {team.id: 0 for team in pool}
        for index, team_a in enumerate(pool):
            for team_b in pool[index + 1 :]:
                winner = _two_team_tiebreaker_game(db, team_a, team_b, context)
                wins[winner.id] += 1
        max_wins = max(wins.values())
        leaders = [team for team in pool if wins[team.id] == max_wins]
        if len(leaders) == 1:
            if spots == 1:
                return [leaders[0]]
            secured = [leaders[0]]
            remainder = [team for team in pool if team.id != leaders[0].id]
            secured.extend(_large_group_round_robin(db, remainder, spots=spots - 1, context=context))
            return secured[:spots]
        leader_ids = {team.id for team in leaders}
        remainder = [team for team in pool if team.id not in leader_ids]
        # Plain: break the tie among co-leaders for one survivor, append non-leaders.
        pool = _play_knockout_chain(db, leaders, 1, context) + remainder
    return _rank_by_standings_chain(db, teams, context)[:spots]


def _split_group_spot_resolution(
    db: Session,
    teams: list[Team],
    spots: int,
    context: TiebreakerContext,
) -> list[Team]:
    """
    When many teams need several spots: split into `spots` sub-groups round-robin style.

    Shuffled teams are dealt into `spots` piles (team i → pile i % spots).
    Each pile resolves to one winner via _resolve_with_games(..., spots=1).
    """
    shuffled = teams[:]
    context.rng.shuffle(shuffled)
    groups: list[list[Team]] = [[] for _ in range(spots)]
    for index, team in enumerate(shuffled):
        groups[index % spots].append(team)
    selected: list[Team] = []
    for group in groups:
        if not group:
            continue
        selected.extend(_resolve_with_games(db, group, 1, context))
    return selected[:spots]


def _play_knockout_chain(
    db: Session,
    teams: list[Team],
    spots: int,
    context: TiebreakerContext,
) -> list[Team]:
    """
    Generic fallback: repeatedly eliminate the bottom two by a tiebreaker game.

    After each game the winner is re-inserted at the front and the pool is
    re-sorted by record until only `spots` teams remain.
    """
    pool = sort_teams_by_record(teams, context.record_lookup)
    while len(pool) > spots:
        home_team, away_team = pool[0], pool[1]
        winner = _two_team_tiebreaker_game(db, home_team, away_team, context)
        pool = [team for team in pool if team.id not in {home_team.id, away_team.id}]
        pool.insert(0, winner)
        pool = sort_teams_by_record(pool, context.record_lookup)
    return pool[:spots]


# =============================================================================
# SIMULATED TIEBREAKER GAMES & STAT LOOKUPS
# =============================================================================


def _simulate_tiebreaker_game(
    db: Session,
    home_team: Team,
    away_team: Team,
    context: TiebreakerContext,
) -> Team:
    """
    Create, simulate, and persist one tiebreaker Game row; return the winner Team.

    Uses game_type="tiebreaker" and EPOCH_DATE so these games are identifiable
    and separate from the regular schedule.
    """
    game = Game(
        league_id=home_team.league_id,
        tournament_id=None,
        home_team_id=home_team.id,
        away_team_id=away_team.id,
        date=EPOCH_DATE,
        season=context.season,
        home_score=0,
        away_score=0,
        status="scheduled",
        inning_scores=None,
        game_type="tiebreaker",
    )
    stamp_game_venue(db, game, home_team=home_team)
    db.add(game)
    db.flush()
    simulate_game(db, game.id, rng=context.rng, write_logs=False, flush=True)
    db.refresh(game)
    winner_id = game.home_team_id if game.home_score > game.away_score else game.away_team_id
    return db.get(Team, winner_id) or home_team


def _team_metrics(db: Session, teams: list[Team], context: TiebreakerContext) -> dict[int, dict[str, int]]:
    """
    Load runs scored, runs allowed, and run differential per team for the season.

    Uses build_team_run_lookup scoped to context.season and context.league_id.
    """
    league_id = context.league_id or (teams[0].league_id if teams else None)
    lookup = build_team_run_lookup(
        db,
        season=context.season,
        league_id=league_id,
        team_ids={team.id for team in teams},
    )
    return {
        team.id: {
            "runs_scored": lookup.get(team.id, (0, 0))[0],
            "runs_allowed": lookup.get(team.id, (0, 0))[1],
            "run_diff": lookup.get(team.id, (0, 0))[0] - lookup.get(team.id, (0, 0))[1],
        }
        for team in teams
    }


def _head_to_head_record(db: Session, team_a_id: int, team_b_id: int, context: TiebreakerContext) -> tuple[int, int]:
    """
    Count regular-season head-to-head wins between two teams (ties ignored).

    Returns (wins_for_a, wins_for_b) for final league games in context.season.
    """
    wins_a = 0
    wins_b = 0
    query = select(Game).where(
        Game.season == context.season,
        Game.status == "final",
        Game.league_id.isnot(None),
        Game.game_type == "regular",
        or_(
            and_(Game.home_team_id == team_a_id, Game.away_team_id == team_b_id),
            and_(Game.home_team_id == team_b_id, Game.away_team_id == team_a_id),
        ),
    )
    for game in db.scalars(query):
        if game.home_score == game.away_score:
            continue
        winner_id = game.home_team_id if game.home_score > game.away_score else game.away_team_id
        if winner_id == team_a_id:
            wins_a += 1
        else:
            wins_b += 1
    return wins_a, wins_b


def _head_to_head_runs(db: Session, team_a_id: int, team_b_id: int, context: TiebreakerContext) -> dict[str, int]:
    """
    Aggregate runs scored/allowed between two teams in head-to-head games.

    Returns dict with runs_scored, runs_allowed, and run_diff from team_a's view.
    """
    scored = 0
    allowed = 0
    query = select(Game).where(
        Game.season == context.season,
        Game.status == "final",
        Game.league_id.isnot(None),
        Game.game_type == "regular",
        or_(
            and_(Game.home_team_id == team_a_id, Game.away_team_id == team_b_id),
            and_(Game.home_team_id == team_b_id, Game.away_team_id == team_a_id),
        ),
    )
    for game in db.scalars(query):
        if game.home_team_id == team_a_id:
            scored += game.home_score or 0
            allowed += game.away_score or 0
        else:
            scored += game.away_score or 0
            allowed += game.home_score or 0
    return {"runs_scored": scored, "runs_allowed": allowed, "run_diff": scored - allowed}


def _is_power_of_two(value: int) -> bool:
    """Return True if value is a positive power of two (2, 4, 8, 16, ...)."""
    return value > 0 and (value & (value - 1)) == 0
