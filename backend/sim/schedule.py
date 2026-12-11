# =============================================================================
# FILE GUIDE — backend/sim/schedule.py
# =============================================================================
# What this file does:
#   Creates the regular-season game schedule for a league — which teams play
#   each other, how many times, and on which dates.
#
# In plain English:
#   Before the season can be simulated day by day, every club needs a calendar
#   of home and away games. This file reads league schedule settings (games vs
#   division rivals, total games per team, etc.), builds all matchups, spreads
#   them across dates so no team plays twice on the same day when possible,
#   and saves scheduled Game rows to the database.
# =============================================================================

from __future__ import annotations

import itertools
import math
import random
from collections import defaultdict
from datetime import date, timedelta
from typing import NamedTuple

from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy.orm import Session

from backend.game_venue import stamp_game_venue
from backend.home_venue import HomeVenueRotator
from backend.models import CurrentSeasonState, Game, League, LeagueScheduleConfig, Team


class OpponentClassCounts(NamedTuple):
    """Resolved per-class series lengths used for pairing."""

    games_vs_division: int
    games_vs_same_subleague: int
    games_vs_other_subleague: int
    warnings: list[str]


# -----------------------------------------------------------------------------
# Public API
# -----------------------------------------------------------------------------


def generate_league_schedule(
    db: Session,
    league_id: int,
    season: int,
    start_date: date,
    rng: random.Random | None = None,
) -> list[Game]:
    """Generate and persist a full regular-season schedule for one league."""
    rng = rng or random.Random()
    league = db.get(League, league_id)
    if league is None:
        raise ValueError(f"League {league_id} not found.")

    config = db.scalar(select(LeagueScheduleConfig).where(LeagueScheduleConfig.league_id == league_id))
    if config is None:
        raise ValueError(f"League {league.name} is missing schedule configuration.")

    teams = db.scalars(select(Team).where(Team.league_id == league_id).order_by(Team.id)).all()
    if len(teams) < 2:
        return []

    # Plain: Remove old unplayed regular games before replacing the schedule.
    db.execute(
        delete(Game).where(
            and_(
                Game.league_id == league_id,
                Game.season == season,
                Game.game_type == "regular",
                Game.status == "scheduled",
            )
        )
    )

    schedule_warnings: list[str] = []
    pairings = _pairing_plan(teams, config, rng, warning_sink=schedule_warnings)
    if schedule_warnings:
        # Non-blocking: callers / tests can read db.info["schedule_warnings"].
        existing = list(db.info.get("schedule_warnings") or [])
        existing.extend(schedule_warnings)
        db.info["schedule_warnings"] = existing
    schedule = _schedule_pairings(league_id, pairings, season, start_date, rng, teams)
    teams_by_id = {team.id: team for team in teams}
    # Plain: fresh rotator + date order so multi-city clubs alternate venues
    # chronologically regardless of how many schedules this process generated.
    rotator = HomeVenueRotator()
    for game in sorted(schedule, key=lambda g: g.date):
        stamp_game_venue(db, game, home_team=teams_by_id.get(game.home_team_id), home_rotator=rotator)
    db.add_all(schedule)
    db.flush()
    return schedule


def regenerate_league_schedule_for_season(
    db: Session,
    league_id: int,
    season: int,
    *,
    rng: random.Random | None = None,
) -> list[Game]:
    """
    Rebuild scheduled regular games for a league/season and sync league phase length.

    Finals are preserved (``generate_league_schedule`` only deletes ``scheduled`` rows).
    """
    from backend.sim.league_calendar import sync_league_phase_end_day

    games = generate_league_schedule(db, league_id, season, date(season, 1, 1), rng=rng)
    sync_league_phase_end_day(db, season)
    return games


def align_regular_season_dates_to_clock(
    db: Session,
    season: int,
    start_date: date,
) -> int:
    """
    Shift unplayed regular-season dates so the earliest lands on ``start_date``.

    League schedules are generated from Jan 1 at year start, but pre-league
    tournaments already advance ``current_date``. Without this rebase, Next Event
    either skips early games or snaps the clock backward when it rescans — both
    look like multi-day jumps. Relative gaps between remaining dates are kept.
    Returns the day delta applied (0 when already aligned or nothing to move).
    """
    from backend.sim.league_calendar import sync_league_phase_end_day

    games = list(
        db.scalars(
            select(Game).where(
                and_(
                    Game.season == season,
                    Game.game_type == "regular",
                    Game.status == "scheduled",
                    Game.date.is_not(None),
                )
            )
        ).all()
    )
    if not games:
        return 0
    min_date = min(game.date for game in games)
    delta_days = (start_date - min_date).days
    if delta_days == 0:
        return 0
    shift = timedelta(days=delta_days)
    for game in games:
        game.date = game.date + shift
    sync_league_phase_end_day(db, season)
    db.flush()
    return delta_days


def leagues_with_unscheduled_teams(db: Session, season: int) -> list[int]:
    """League ids that have ≥1 team with zero regular games in ``season`` while the league has ≥2 teams."""
    team_has_game = exists(
        select(Game.id).where(
            and_(
                Game.season == season,
                Game.game_type == "regular",
                or_(Game.home_team_id == Team.id, Game.away_team_id == Team.id),
            )
        )
    )
    rows = db.execute(
        select(Team.league_id)
        .where(Team.league_id.is_not(None), ~team_has_game)
        .group_by(Team.league_id)
        .having(func.count(Team.id) >= 1)
    ).all()
    league_ids: list[int] = []
    for (league_id,) in rows:
        if league_id is None:
            continue
        team_count = int(db.scalar(select(func.count(Team.id)).where(Team.league_id == league_id)) or 0)
        if team_count < 2:
            continue
        config = db.scalar(select(LeagueScheduleConfig).where(LeagueScheduleConfig.league_id == league_id))
        if config is None:
            continue
        league_ids.append(int(league_id))
    return league_ids


def repair_unscheduled_league_teams(db: Session, rng: random.Random | None = None) -> bool:
    """
    Ensure every league team is on a schedule when membership drifted past generation.

    - Offseason / league phase, or any remaining scheduled games: rebuild current season
      (keeps finals; replaces unplayed regulars so new clubs are included).
    - After the league slate is complete (e.g. postseason): build next season's schedule
      so new clubs play next year without inventing orphan current-season games.
    """
    state = db.get(CurrentSeasonState, 1)
    if state is None:
        return False

    season = int(state.season)
    phase = str(state.current_phase or "")
    affected = leagues_with_unscheduled_teams(db, season)
    if not affected:
        return False

    changed = False
    for league_id in affected:
        scheduled_remaining = int(
            db.scalar(
                select(func.count(Game.id)).where(
                    and_(
                        Game.league_id == league_id,
                        Game.season == season,
                        Game.game_type == "regular",
                        Game.status == "scheduled",
                    )
                )
            )
            or 0
        )
        if phase in {"offseason", "league"} or scheduled_remaining > 0:
            target_season = season
        else:
            target_season = season + 1

        before = int(
            db.scalar(
                select(func.count(Game.id)).where(
                    and_(
                        Game.league_id == league_id,
                        Game.season == target_season,
                        Game.game_type == "regular",
                        Game.status == "scheduled",
                    )
                )
            )
            or 0
        )
        regenerate_league_schedule_for_season(db, league_id, target_season, rng=rng)
        after = int(
            db.scalar(
                select(func.count(Game.id)).where(
                    and_(
                        Game.league_id == league_id,
                        Game.season == target_season,
                        Game.game_type == "regular",
                        Game.status == "scheduled",
                    )
                )
            )
            or 0
        )
        if after != before or after > 0:
            changed = True
    return changed


# -----------------------------------------------------------------------------
# Pairing generation
# -----------------------------------------------------------------------------


def _pairing_plan(
    teams: list[Team],
    config: LeagueScheduleConfig,
    rng: random.Random,
    *,
    warning_sink: list[str] | None = None,
) -> list[tuple[int, int]]:
    """Build the list of (home_id, away_id) matchups before dates are assigned."""
    pairings: list[tuple[int, int]] = []
    if config.config_type == "total_games":
        target_games = config.total_games or 162
        pairings.extend(
            _total_game_pairings(teams, target_games, rng, warning_sink=warning_sink)
        )
    else:
        resolved = resolve_opponent_class_counts(teams, config)
        if warning_sink is not None:
            warning_sink.extend(resolved.warnings)
        for team_a, team_b in itertools.combinations(teams, 2):
            games = _games_for_pair_counts(
                team_a,
                team_b,
                resolved.games_vs_division,
                resolved.games_vs_same_subleague,
                resolved.games_vs_other_subleague,
            )
            for index in range(games):
                # Plain: Alternate home team for each game in a series.
                if index % 2 == 0:
                    pairings.append((team_a.id, team_b.id))
                else:
                    pairings.append((team_b.id, team_a.id))
        if config.total_games is not None and int(config.total_games) >= 1:
            pairings = _cap_pairings_at_total(
                pairings,
                teams,
                int(config.total_games),
                rng,
                warning_sink=warning_sink,
            )
    rng.shuffle(pairings)
    return pairings


def resolve_opponent_class_counts(
    teams: list[Team],
    config: LeagueScheduleConfig,
) -> OpponentClassCounts:
    """
    Resolve class series lengths for ``by_opponent_class``.

    * No ``total_games`` → exact configured counts (legacy).
    * With ``total_games`` → counts are floors; ratio-scale then polish toward the max.
    """
    mins = (
        int(config.games_vs_division or 0),
        int(config.games_vs_same_subleague or 0),
        int(config.games_vs_other_subleague or 0),
    )
    total = config.total_games
    if total is None or int(total) < 1:
        return OpponentClassCounts(*mins, warnings=[])

    return _hybrid_opponent_class_counts(teams, mins, int(total))


def _hybrid_opponent_class_counts(
    teams: list[Team],
    mins: tuple[int, int, int],
    total: int,
) -> OpponentClassCounts:
    """Ratio fill (vDiv-first unit step) then polish vDiv → vSL → vOL under ``total``."""
    warnings: list[str] = []
    d, s, o = mins
    base_games = _max_team_games(teams, d, s, o)

    if base_games > total:
        warnings.append(
            f"Opponent-class minimums require {base_games} games but total_games max is {total}; "
            "reducing class counts to stay at or under the max."
        )
        d, s, o = _reduce_counts_to_cap(teams, d, s, o, total)
        return OpponentClassCounts(d, s, o, warnings=warnings)

    step_d, step_s, step_o = _ratio_unit_step(d, s, o)
    if step_d or step_s or step_o:
        while True:
            cand = (d + step_d, s + step_s, o + step_o)
            cand_games = _max_team_games(teams, *cand)
            if cand_games > total:
                break
            if cand_games <= _max_team_games(teams, d, s, o):
                break
            d, s, o = cand

    # Prefer vDiv when the next ratio step would overshoot — polish one bucket at a time.
    for bump_index in (0, 1, 2):
        while True:
            cand_list = [d, s, o]
            cand_list[bump_index] += 1
            cand = (cand_list[0], cand_list[1], cand_list[2])
            cand_games = _max_team_games(teams, *cand)
            if cand_games > total:
                break
            if cand_games <= _max_team_games(teams, d, s, o):
                # Bucket has no opponents (e.g. vOL=0 structurally) — skip.
                break
            d, s, o = cand

    final_games = _max_team_games(teams, d, s, o)
    if final_games < total:
        warnings.append(
            f"Schedule fill stopped at {final_games} games per team (max {total}); "
            "remaining capacity could not be used without breaking class ratios or the hard cap."
        )
    return OpponentClassCounts(d, s, o, warnings=warnings)


def _ratio_unit_step(d: int, s: int, o: int) -> tuple[int, int, int]:
    """Smallest integer step preserving min ratios; vDiv gets the first non-zero when tied."""
    positive = [value for value in (d, s, o) if value > 0]
    if not positive:
        return (0, 0, 0)
    divisor = positive[0]
    for value in positive[1:]:
        divisor = math.gcd(divisor, value)
    return (d // divisor, s // divisor, o // divisor)


def _reduce_counts_to_cap(
    teams: list[Team],
    d: int,
    s: int,
    o: int,
    total: int,
) -> tuple[int, int, int]:
    """Lower counts (vOL → vSL → vDiv) until no team exceeds ``total``."""
    while _max_team_games(teams, d, s, o) > total:
        if o > 0:
            o -= 1
        elif s > 0:
            s -= 1
        elif d > 0:
            d -= 1
        else:
            break
    return d, s, o


def _opponent_class_for_pair(team_a: Team, team_b: Team) -> str:
    if team_a.division_id and team_a.division_id == team_b.division_id:
        return "division"
    if team_a.subleague_id and team_a.subleague_id == team_b.subleague_id:
        return "same_subleague"
    return "other_subleague"


def _games_for_pair_counts(
    team_a: Team,
    team_b: Team,
    games_vs_division: int,
    games_vs_same_subleague: int,
    games_vs_other_subleague: int,
) -> int:
    kind = _opponent_class_for_pair(team_a, team_b)
    if kind == "division":
        return games_vs_division
    if kind == "same_subleague":
        return games_vs_same_subleague
    return games_vs_other_subleague


def _team_games_for_counts(
    team: Team,
    teams: list[Team],
    games_vs_division: int,
    games_vs_same_subleague: int,
    games_vs_other_subleague: int,
) -> int:
    total = 0
    for other in teams:
        if other.id == team.id:
            continue
        total += _games_for_pair_counts(
            team,
            other,
            games_vs_division,
            games_vs_same_subleague,
            games_vs_other_subleague,
        )
    return total


def _max_team_games(
    teams: list[Team],
    games_vs_division: int,
    games_vs_same_subleague: int,
    games_vs_other_subleague: int,
) -> int:
    if not teams:
        return 0
    return max(
        _team_games_for_counts(
            team,
            teams,
            games_vs_division,
            games_vs_same_subleague,
            games_vs_other_subleague,
        )
        for team in teams
    )


def _pairings_per_team(pairings: list[tuple[int, int]], team_ids: list[int]) -> dict[int, int]:
    """Count scheduled games for each team id."""
    counts = {team_id: 0 for team_id in team_ids}
    for home_id, away_id in pairings:
        counts[home_id] = counts.get(home_id, 0) + 1
        counts[away_id] = counts.get(away_id, 0) + 1
    return counts


def _pairings_even_game_target(team_ids: list[int], requested: int) -> tuple[int, int]:
    """Return ``(target_per_team, total_games)`` for the largest equal slate.

    A game consumes one slot from each of two clubs, so an odd number of clubs
    cannot all play the same odd number of games. Rounding down only in that
    parity-impossible case keeps every club on an equal, fully-played slate.
    """
    if not team_ids:
        return 0, 0
    target = max(0, int(requested))
    if target % 2 == 1 and len(team_ids) % 2 == 1:
        target -= 1
    return target, target * len(team_ids) // 2


def _round_robin_rounds(team_ids: list[int], rng: random.Random) -> list[list[tuple[int, int]]]:
    """Circle-method rounds: every club appears at most once per round."""
    rotation = list(team_ids)
    rng.shuffle(rotation)
    if len(rotation) % 2 == 1:
        rotation.append(None)  # bye marker
    rounds: list[list[tuple[int, int]]] = []
    slots = len(rotation)
    for _ in range(slots - 1):
        games: list[tuple[int, int]] = []
        for index in range(slots // 2):
            home_id = rotation[index]
            away_id = rotation[slots - 1 - index]
            if home_id is None or away_id is None:
                continue
            if rng.random() < 0.5:
                home_id, away_id = away_id, home_id
            games.append((home_id, away_id))
        rounds.append(games)
        # Keep slot 0 fixed; rotate the remaining clubs.
        rotation = [rotation[0], rotation[-1], *rotation[1:-1]]
    return rounds


def _regular_graph_pairings(
    team_ids: list[int],
    degree: int,
    rng: random.Random,
) -> list[tuple[int, int]]:
    """Build an exactly ``degree``-regular multigraph on ``team_ids``.

    Even club counts use circle-method 1-factors: one round gives every club
    exactly one game, so repeating complete rounds cannot strand a club.

    Odd club counts cannot play an odd degree (handshaking lemma), so callers
    pass an even degree. A circulant 2-factor gives every club exactly two
    games per step and avoids slicing a round into unequal partial games.
    """
    if len(team_ids) < 2 or degree <= 0:
        return []
    games: list[tuple[int, int]] = []
    if len(team_ids) % 2 == 0:
        rounds = _round_robin_rounds(team_ids, rng)
        for index in range(degree):
            games.extend(rounds[index % len(rounds)])
            if (index + 1) % len(rounds) == 0:
                rng.shuffle(rounds)
    else:
        if degree % 2:
            raise ValueError("An odd-sized league needs an even per-club target.")
        steps = list(range(1, (len(team_ids) - 1) // 2 + 1))
        rng.shuffle(steps)
        for index in range(degree // 2):
            step = steps[index % len(steps)]
            for home_index, home_id in enumerate(team_ids):
                away_id = team_ids[(home_index + step) % len(team_ids)]
                games.append(
                    (home_id, away_id) if rng.random() < 0.5 else (away_id, home_id)
                )
            if (index + 1) % len(steps) == 0:
                rng.shuffle(steps)
    rng.shuffle(games)
    return games


def _class_pairings_for_counts(
    teams: list[Team],
    games_vs_division: int,
    games_vs_same_subleague: int,
    games_vs_other_subleague: int,
) -> list[tuple[int, int]]:
    """Build pairings for explicit per-class series lengths."""
    pairings: list[tuple[int, int]] = []
    for team_a, team_b in itertools.combinations(teams, 2):
        games = _games_for_pair_counts(
            team_a,
            team_b,
            games_vs_division,
            games_vs_same_subleague,
            games_vs_other_subleague,
        )
        for index in range(games):
            if index % 2 == 0:
                pairings.append((team_a.id, team_b.id))
            else:
                pairings.append((team_b.id, team_a.id))
    return pairings


def _class_counts_in_pairings(
    pairings: list[tuple[int, int]],
    teams: list[Team],
) -> tuple[int, int, int]:
    """Recover per-class series lengths from existing class-built pairings."""
    pair_counts: dict[tuple[int, int], int] = defaultdict(int)
    for home_id, away_id in pairings:
        key = (min(home_id, away_id), max(home_id, away_id))
        pair_counts[key] += 1
    class_counts = {"division": 0, "same_subleague": 0, "other_subleague": 0}
    for team_a, team_b in itertools.combinations(teams, 2):
        kind = _opponent_class_for_pair(team_a, team_b)
        key = (min(team_a.id, team_b.id), max(team_a.id, team_b.id))
        class_counts[kind] = max(class_counts[kind], pair_counts.get(key, 0))
    return (
        class_counts["division"],
        class_counts["same_subleague"],
        class_counts["other_subleague"],
    )


def _class_counts_for_equal_target(
    teams: list[Team],
    original: tuple[int, int, int],
    target: int,
) -> tuple[int, int, int] | None:
    """Find the most division-preserving class mix giving every club ``target``.

    The three class lengths are shared by the whole league, so a candidate is
    valid only when every club's class-opponent counts sum to the same target.
    """
    if not teams:
        return None
    original_d, original_s, original_o = original
    best: tuple[int, int, int] | None = None
    for division_games in range(original_d, -1, -1):
        for same_subleague_games in range(original_s, -1, -1):
            base_totals = [
                _team_games_for_counts(
                    team,
                    teams,
                    division_games,
                    same_subleague_games,
                    0,
                )
                for team in teams
            ]
            other_opponents = [
                sum(
                    1
                    for other in teams
                    if other.id != team.id
                    and _opponent_class_for_pair(team, other) == "other_subleague"
                )
                for team in teams
            ]
            required_o: int | None = None
            valid = True
            for index, base in enumerate(base_totals):
                opponents = other_opponents[index]
                if opponents == 0:
                    if base != target:
                        valid = False
                        break
                    continue
                numerator = target - base
                if numerator < 0 or numerator % opponents:
                    valid = False
                    break
                candidate_o = numerator // opponents
                if candidate_o < 0 or candidate_o > original_o:
                    valid = False
                    break
                if required_o is None:
                    required_o = candidate_o
                elif required_o != candidate_o:
                    valid = False
                    break
            if not valid:
                continue
            other_games = required_o or 0
            candidate = (division_games, same_subleague_games, other_games)
            # Preserve division series first, then same-subleague series, then
            # interleague series, matching _reduce_counts_to_cap's priority.
            if best is None or candidate > best:
                best = candidate
    return best


def _balanced_cap_pairings(
    pairings: list[tuple[int, int]],
    teams: list[Team],
    total: int,
    rng: random.Random,
) -> tuple[list[tuple[int, int]], int, bool]:
    """Return ``(pairings, target_per_team, preserved_class_mix)``.

    If the incoming slate is already equal and within ``total``, it is kept
    unchanged (legacy ``by_opponent_class`` max semantics). Otherwise class
    lengths are reduced to an equal target; if no class mix can represent that
    target, an exact regular graph is used so no club is left short.
    """
    team_ids = [team.id for team in teams]
    if not team_ids:
        return [], 0, True
    counts = _pairings_per_team(pairings, team_ids)
    current = min(counts.values(), default=0)
    if counts and set(counts.values()) == {current} and current <= total:
        return list(pairings), current, True

    target = min(int(total), current)
    if len(team_ids) % 2 == 1 and target % 2 == 1:
        target -= 1
    target = max(0, target)
    if target <= 0:
        return [], 0, False

    original = _class_counts_in_pairings(pairings, teams)
    class_counts = _class_counts_for_equal_target(teams, original, target)
    if class_counts is not None:
        kept = _class_pairings_for_counts(teams, *class_counts)
        rng.shuffle(kept)
        return kept, target, True

    return _regular_graph_pairings(team_ids, target, rng), target, False


def _cap_pairings_at_total(
    pairings: list[tuple[int, int]],
    teams: list[Team],
    total: int,
    rng: random.Random,
    *,
    warning_sink: list[str] | None = None,
) -> list[tuple[int, int]]:
    """Cap at a common per-team total without leaving clubs short.

    The old implementation shuffled every pairing and dropped any game that
    would push either club past ``total``. That randomly stranded clubs
    (87/92/97/99-game seasons) whenever a mix exceeded the cap. Now trimming
    preserves an equal target for every club.
    """
    kept, target, preserved_class_mix = _balanced_cap_pairings(
        pairings, teams, total, rng
    )
    if warning_sink is not None and target < total:
        warning_sink.append(
            f"Schedule capped at {target} games per team (max {total}); "
            "the authored opponent-class mix did not contain a fully balanced "
            f"{total}-game slate for all {len(teams)} clubs."
        )
    elif warning_sink is not None and not preserved_class_mix:
        warning_sink.append(
            f"Schedule balanced at {target} games per team; the authored "
            "opponent-class mix could not provide an equal slate, so opponents "
            "were redistributed evenly."
        )
    return kept


def _total_game_pairings(
    teams: list[Team],
    target_games: int,
    rng: random.Random,
    *,
    warning_sink: list[str] | None = None,
) -> list[tuple[int, int]]:
    """Distribute a fixed number of games per team across random opponents.

    Every club gets the same number of games. An odd club count plus an odd
    requested total has no perfectly equal solution, so the slate is rounded
    down to the nearest feasible even total and a visible warning is emitted.
    """
    team_ids = [team.id for team in teams]
    if len(team_ids) < 2:
        return []
    target, _total_slots = _pairings_even_game_target(team_ids, target_games)
    if warning_sink is not None and target != target_games:
        warning_sink.append(
            f"Requested {target_games} games per club across an odd {len(team_ids)}-club "
            f"league is impossible to balance; scheduling {target} games per club so every "
            "club plays the same number."
        )
    if target <= 0:
        return []
    return _regular_graph_pairings(team_ids, target, rng)


def _games_for_pair(team_a: Team, team_b: Team, config: LeagueScheduleConfig) -> int:
    """Return how many games two teams should play based on division/subleague."""
    return _games_for_pair_counts(
        team_a,
        team_b,
        config.games_vs_division or 0,
        config.games_vs_same_subleague or 0,
        config.games_vs_other_subleague or 0,
    )


# -----------------------------------------------------------------------------
# Date assignment
# -----------------------------------------------------------------------------


def _schedule_pairings(
    league_id: int,
    pairings: list[tuple[int, int]],
    season: int,
    start_date: date,
    rng: random.Random,
    teams: list[Team],
) -> list[Game]:
    """Assign each pairing to a calendar date without double-booking teams when possible."""
    games_by_date: dict[date, list[tuple[int, int]]] = defaultdict(list)
    remaining = pairings[:]
    current_date = start_date

    while remaining:
        used_teams: set[int] = set()
        next_remaining: list[tuple[int, int]] = []

        for home_id, away_id in remaining:
            if home_id in used_teams or away_id in used_teams:
                next_remaining.append((home_id, away_id))
                continue
            games_by_date[current_date].append((home_id, away_id))
            used_teams.add(home_id)
            used_teams.add(away_id)

        if not games_by_date[current_date]:
            # Plain: If all remaining pairs conflict, force one pairing onto the date.
            games_by_date[current_date].append(next_remaining.pop(0))

        remaining = next_remaining
        current_date += timedelta(days=1)

    schedule: list[Game] = []
    for game_date, daily_games in games_by_date.items():
        rng.shuffle(daily_games)
        for home_id, away_id in daily_games:
            game = Game(
                league_id=league_id,
                tournament_id=None,
                home_team_id=home_id,
                away_team_id=away_id,
                date=game_date,
                season=season,
                home_score=0,
                away_score=0,
                status="scheduled",
                inning_scores=None,
                game_type="regular",
            )
            schedule.append(game)
    return schedule
