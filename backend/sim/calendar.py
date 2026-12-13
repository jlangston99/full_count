"""
================================================================================
FILE GUIDE: Season Calendar Advancement
================================================================================

This module is the single entry point for moving the game forward through a
season's calendar. It reads and updates ``CurrentSeasonState`` (season number,
current phase, phase day, current date) and dispatches each "advance" step to
the right simulator.

HOW A SEASON FLOWS
------------------
The year is the ordered ``season_schedule`` list (SIM-320), not phase buckets.
``advance_next_event`` runs the current row, then starts the next row:

  offseason  -> relegation, player development, then the next schedule row
  tournament -> that one event (Big XII family is one row and plays together)
  league     -> regular-season games on the next scheduled date
  playoffs   -> league playoff tournaments, still their own row
  gac        -> grand championship; the last row rolls into the next year

``current_phase`` is only a coarse engine token (offseason, event, league,
postseason_i, gac). It does not choose what runs next.

DAYS AND DATES
--------------
The user-facing clock is **Day X, Year 2XXX** (epoch year 2000). Internally,
``current_date`` is still a ``date`` whose Jan 1 of the season year is Day 1.
``phase_day`` counts steps inside the current phase for engine math.
SIM-339: the header Day is ``season_progress_day`` — a monotonic counter that
bumps on every calendar advance and does **not** reset on phase changes (only
in offseason). It may exceed 365. Header Game N is season-wide finalized games,
not phase-local. League days play the next packed game date (SIM-511 rebases
the Jan-1-authored slate onto the live clock after cups so Next Event is one day).

TOURNAMENTS
-----------
Phases listed in ``TOURNAMENT_CALENDAR_PHASES`` (and ``gac``) run tournaments
attached to that phase. Each advance picks the next incomplete tournament, ensures
entries are assembled, then simulates one pool/swiss/bracket step. When every
tournament in the phase is done, the calendar moves to the next phase.

BULK VS INTERACTIVE SIMULATION
------------------------------
Most functions accept ``bulk=True``. In bulk mode the sim runs without writing
per-event ``SimulationResult`` rows or pausing for UI review; at the end,
``_finalize_bulk_advance`` rolls up stats and stores one summary result.
``advance_days`` and ``advance_to_season_milestone`` always bulk-advance in a
loop (capped by ``MAX_ADVANCE_STEPS``) until a target day count or milestone is
reached.

Large bulk slates (rest of a round-robin / Big XII conference table, or a run
of small league days whose combined games clear the existing 8-game parallel
floor) go through one ``simulate_games_batch`` per slate. The floor itself is
unchanged. One interactive round or one league day still advances on its own.

PUBLIC API (typical callers)
----------------------------
  advance_next_event     - one step: offseason, tournament round, or league day
  simulate_next_day      - league phase only: sim games on next scheduled date
  simulate_to_date       - league bulk sim up to a date
  simulate_full_season   - league bulk sim until regular season ends
  advance_days           - bulk N calendar events
  advance_to_season_milestone - bulk until midseason, end of phase, next round, etc.
  finish_checkpointed_milestone - job result after checkpoints already hit the target
  get_season_progress_metrics - user-facing Day / Game (season-monotonic) + global_day
  repair_tournament_phase_day - fix runaway phase_day counters (maintenance)
  bump_season_progress / reset_season_progress - SIM-339 header Day counter

================================================================================
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from time import perf_counter
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.models import (
    CurrentSeasonState,
    Game,
    League,
    SeasonCalendar,
    SimulationResult,
    Team,
    Tournament,
    TournamentEntry,
    TournamentGame,
    TournamentGroup,
    TournamentStage,
    SeasonSchedule,
)
from backend.seed import prepare_new_season
from backend.sim.league_calendar import compute_league_phase_end_day
from backend.sim_clock import clock_fields, day_of_year, format_sim_clock, prior_completed_season
from backend.sim.development import maybe_monthly_in_season_bumps, run_offseason_development
from backend.sim.engine import SimDayCache, simulate_game, simulate_games_batch
from backend.sim.relegation import process_season_end
from backend.sim.tournament_entries import assemble_tournament_entries
from backend.sim.tournament_engine import (
    _is_multi_elim_format,
    _pool_max_rounds,
    is_stage_round_complete,
    starting_tournament_round_complete,
    repair_orphaned_pool_games,
    repair_unfinished_swiss_pool_race,
    simulate_bracket_round,
    simulate_pool_stage,
    simulate_swiss_pool_race_round,
    simulate_swiss_round,
)
from backend.sim.headlines import (
    build_phase_advance_headline,
    build_tournament_finished_headline,
    build_tournament_round_headline,
    merge_highlights_into_payload,
)

logger = logging.getLogger(__name__)


# =============================================================================
# PHASE CONSTANTS
# =============================================================================
# Canonical order of phases in a season. ``_next_phase`` walks this list.
# Offseason is both the start of a new season year and the wrap target after gac.

PHASE_SEQUENCE = [
    "offseason",
    "intl_phase_i",
    "intl_phase_ii",
    "intl_phase_iii",
    "preseason_phase_i",
    "preseason_phase_ii",
    "preseason_phase_iii",
    "league",
    "postseason_i",
    "postseason_ii",
    "gac",
]

# Phases where advancement means simulating tournament rounds, not league days.
TOURNAMENT_CALENDAR_PHASES = {
    "intl_phase_i",
    "intl_phase_ii",
    "intl_phase_iii",
    "preseason_phase_i",
    "preseason_phase_ii",
    "preseason_phase_iii",
    "postseason_i",
    "postseason_ii",
}

# Older saves or APIs may still say "playoffs"; map them to the modern phase name.
LEGACY_PHASE_ALIASES = {
    "playoffs": "postseason_i",
}

# Session flags for SIM-314 bulk slates. Interactive "next event" leaves them unset.
_BATCH_POOL_SLATE = "batch_pool_slate"
_LEAGUE_SLATE_CHUNK = "league_slate_chunk"
_LEAGUE_SLATE_DATE_CAP = "league_slate_date_cap"
# How many league games to pack into one snapshot once a stretch of small days
# is large enough for the existing worker pool. Not a new parallel floor.
_LEAGUE_SLATE_CHUNK_MAX = 32
_POOL_SLATE_MILESTONES = frozenset({"end_stage", "end_tournament", "end_phase", "end"})
_LEAGUE_CHUNK_MILESTONES = frozenset({"midseason", "end_season", "end_phase", "end"})


# =============================================================================
# HELPERS — dates, league calendar rows, game counts
# =============================================================================


def _season_epoch(season: int) -> date:
    """Return January 1 of the given season year (anchor for current_date math)."""
    return date(season, 1, 1)


def _result_clock(state: CurrentSeasonState) -> dict[str, Any]:
    """Day X, Year Y fragment for stored sim results and API payloads.

    Prefer ``season_progress_day`` (one bump per Next Event) over day-of-year from
    ``current_date``. League sim can snap ``current_date`` to a stored game date;
    that snap must not make news/result lines jump by many days in one click.
    """
    progress = int(getattr(state, "season_progress_day", 0) or 0)
    if progress > 0:
        return {
            "day": progress,
            "year": int(state.season),
            "display_day": format_sim_clock(progress, state.season),
        }
    return clock_fields(state.current_date, state.season, fallback_day=state.phase_day)


def bump_season_progress(state: CurrentSeasonState, steps: int = 1) -> None:
    """SIM-339: advance the user-facing Day counter (never clamped to 365)."""
    amount = max(0, int(steps))
    if amount == 0:
        return
    current = int(getattr(state, "season_progress_day", 0) or 0)
    state.season_progress_day = current + amount


def reset_season_progress(state: CurrentSeasonState) -> None:
    """SIM-339: park the header Day at 0 for offseason / new year."""
    state.season_progress_day = 0


def _continue_calendar_date(state: CurrentSeasonState, *, days: int = 1) -> None:
    """Advance the season clock. Never move backward inside the same year."""
    epoch = _season_epoch(state.season)
    base = state.current_date or epoch
    if base < epoch:
        base = epoch
    state.current_date = base + timedelta(days=days)


def _bump_event_clock_if_progressed(
    state: CurrentSeasonState,
    *,
    games: int,
    round_complete: bool = False,
    finished: bool = False,
) -> bool:
    """Advance phase_day / current_date only when games were actually played.

    SIM-528: empty setup / bye / completion ticks must not burn calendar days.
    ``round_complete`` / ``finished`` alone are not enough — callers collapse
    those no-ops into the next real step or a single handoff transition.
    """
    del round_complete, finished  # accepted for call-site clarity; games gate the bump
    if int(games or 0) <= 0:
        return False
    state.phase_day += 1
    bump_season_progress(state)
    _continue_calendar_date(state)
    return True


_EMPTY_TICK_COLLAPSE_LIMIT = 12


def _payload_game_count(payload: dict | None) -> int:
    """Games played in a round payload or a wrapped Next Event result."""
    if not payload:
        return 0
    details = payload.get("details")
    if isinstance(details, dict) and "games" in details:
        return int(details.get("games") or 0)
    return int(payload.get("games") or 0)


def _should_collapse_empty_tournament_tick(payload: dict) -> bool:
    """True when this result is padded fluff (no games, not waiting, not a handoff)."""
    if _payload_game_count(payload) > 0:
        return False
    details = payload.get("details") if isinstance(payload.get("details"), dict) else {}
    if payload.get("waiting_for_entries") or details.get("waiting_for_entries"):
        return False
    # Schedule-row / phase handoffs are the one allowed empty transition.
    if payload.get("schedule_kind") is not None:
        return False
    if payload.get("yearly_report_path") or payload.get("year_end_quicksave"):
        return False
    message = str(payload.get("message") or "").lower()
    if "next:" in message:
        return False
    if "beginning next offseason" in message or "season complete" in message:
        return False
    return True


def _league_calendar_row(db: Session, season: int) -> SeasonCalendar | None:
    """Fetch the SeasonCalendar row for the league phase of a season, if it exists."""
    return db.scalar(
        select(SeasonCalendar).where(and_(SeasonCalendar.season == season, SeasonCalendar.phase == "league"))
    )


def _count_scheduled_regular_games(db: Session, season: int) -> int:
    """Count regular-season games still marked scheduled (not yet simulated)."""
    return int(
        db.scalar(
            select(func.count(Game.id)).where(
                and_(
                    Game.season == season,
                    Game.game_type == "regular",
                    Game.status == "scheduled",
                )
            )
        )
        or 0
    )


def _count_regular_games(db: Session, season: int) -> int:
    """Count all regular-season games for a season (any status)."""
    return int(
        db.scalar(
            select(func.count(Game.id)).where(
                and_(Game.season == season, Game.game_type == "regular")
            )
        )
        or 0
    )


# =============================================================================
# MAIN ADVANCE API
# =============================================================================


def advance_next_event(db: Session, rng: random.Random | None = None, *, bulk: bool = False) -> dict:
    """
    Advance the calendar by exactly one logical event.

    Dispatches based on ``current_phase``: offseason processing, a tournament
    step, one league game-day, or a GAC bracket round. Clears ``paused_for_review``
    on interactive (non-bulk) advances unless the caller is bulk-simming.

    Returns a payload dict describing what happened (phase, games, headlines, etc.).
  """
    rng = rng or random.Random()
    state = _get_state(db)
    if state.paused_for_review and not bulk:
        state.paused_for_review = False

    from backend.sim.season_schedule import prepare_advance

    row = prepare_advance(db, state)
    kind = row.kind if row is not None else None
    # Plain: The schedule row picks the step. current_phase is not the year clock.
    if kind == "offseason" or (row is None and state.current_phase == "offseason"):
        return _run_offseason_event(db, state, rng, bulk=bulk)
    if kind == "league" or (row is None and state.current_phase == "league"):
        return simulate_next_day(db, rng=rng, bulk=bulk)
    if kind == "gac" or (row is None and _normalize_phase(state.current_phase) == "gac"):
        return _run_gac_schedule_event(db, state, bulk=bulk)
    if kind in {"tournament", "family", "playoffs"} or (
        row is None and _normalize_phase(state.current_phase) in TOURNAMENT_CALENDAR_PHASES
    ):
        return _run_schedule_row_event(db, state, row, bulk=bulk)
    raise ValueError(f"Unsupported schedule row {kind or state.current_phase}")


def large_slate_batch_kwargs(
    milestone: str | None = None,
    *,
    full_season: bool = False,
    date_cap: date | None = None,
) -> dict[str, Any]:
    """Which bulk slates should collapse into one simulate_games_batch.

    ``next_round`` and a single calendar step stay one round / one day.
    Finishing a stage, a conference table, or a league stretch batches.
    """
    if full_season:
        return {"pool": False, "league": "rest", "date_cap": date_cap}
    name = (milestone or "").strip().lower()
    league: str | None = None
    if name == "midseason":
        league = "midseason"
    elif name in _LEAGUE_CHUNK_MILESTONES:
        league = "rest"
    return {
        "pool": name in _POOL_SLATE_MILESTONES,
        "league": league,
        "date_cap": date_cap,
    }


@contextmanager
def large_slate_batch(
    db: Session,
    *,
    pool: bool = False,
    league: str | None = None,
    date_cap: date | None = None,
) -> Iterator[None]:
    """Set SIM-314 slate flags for the duration of a bulk run, then restore them."""
    keys = (_BATCH_POOL_SLATE, _LEAGUE_SLATE_CHUNK, _LEAGUE_SLATE_DATE_CAP)
    previous = {key: db.info.get(key) for key in keys}
    if pool:
        db.info[_BATCH_POOL_SLATE] = True
    if league:
        db.info[_LEAGUE_SLATE_CHUNK] = league
    if date_cap is not None:
        db.info[_LEAGUE_SLATE_DATE_CAP] = date_cap
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                db.info.pop(key, None)
            else:
                db.info[key] = value


# =============================================================================
# LEAGUE DAY SIMULATION
# =============================================================================


def _bulk_writes_full_logs(db: Session, *, bulk: bool) -> bool:
    """Interactive days write GameLog rows. Bulk writes compact archives unless verbose PBP is on."""
    if not bulk:
        return True
    from backend.sim.play_archive import verbose_pbp_enabled

    return verbose_pbp_enabled(db)


def refresh_deferred_bulk_storylines(db: Session) -> None:
    """One storyline pass after a bulk run (SIM-298 skips per-day UI recaps)."""
    if not db.info.get("sim298_storylines_pending"):
        return
    state = db.get(CurrentSeasonState, 1)
    db.info["sim298_storylines_pending"] = False
    if state is None:
        return
    token = (int(state.season), str(state.current_phase), int(state.phase_day))
    if db.info.get("sim298_storylines_token") == token:
        return
    from backend.storylines import update_storylines_after_league_day

    update_storylines_after_league_day(
        db,
        season=state.season,
        game_date=state.current_date,
        phase_day=state.phase_day,
        day_games=[],
        scan_all_clubs=True,
    )
    db.info["sim298_storylines_token"] = token


def _parallel_slate_floor() -> int:
    from backend.sim.parallel_day import _MIN_GAMES_FOR_PARALLEL

    return _MIN_GAMES_FOR_PARALLEL


def _expand_league_slate(db: Session, state: CurrentSeasonState, games: list[Game], *, target_date: date) -> list[Game]:
    """Pack later small league days into this slate when the stretch is large.

    A day that already meets the parallel floor stays one day, so a fat league
    card is unchanged. A run of sub-floor days (the 6+8 rest-of-season shape)
    becomes one simulate_games_batch so the worker pool runs. Games in the
    chunk share one snapshot: later dates do not see pitcher usage from earlier
    dates in the same chunk. Seeds are drawn once for the chunk, not once per day.
    """
    mode = db.info.get(_LEAGUE_SLATE_CHUNK)
    if not mode:
        return games
    floor = _parallel_slate_floor()
    if len(games) >= floor:
        return games
    if _count_scheduled_regular_games(db, state.season) < floor:
        return games

    games_needed: int | None = None
    if mode == "midseason":
        final, total = _league_regular_game_counts(db, state.season)
        games_needed = max(0, (total // 2) - final)
        if games_needed <= len(games):
            return games

    date_cap = db.info.get(_LEAGUE_SLATE_DATE_CAP)
    later = list(
        db.scalars(
            select(Game)
            .where(
                and_(
                    Game.season == state.season,
                    Game.status == "scheduled",
                    Game.game_type == "regular",
                    Game.date > target_date,
                )
            )
            .order_by(Game.date, Game.id)
        ).all()
    )
    buckets: list[list[Game]] = []
    current_bucket: list[Game] = []
    current_date: date | None = None
    for game in later:
        if date_cap is not None and game.date > date_cap:
            break
        if current_date != game.date:
            if current_bucket:
                buckets.append(current_bucket)
            current_bucket = [game]
            current_date = game.date
        else:
            current_bucket.append(game)
    if current_bucket:
        buckets.append(current_bucket)

    def _chunk_full(count: int) -> bool:
        if count >= _LEAGUE_SLATE_CHUNK_MAX and count >= floor:
            return True
        if games_needed is not None and count >= games_needed and count >= floor:
            return True
        return False

    for bucket in buckets:
        if _chunk_full(len(games)):
            break
        if len(games) >= floor and len(games) + len(bucket) > _LEAGUE_SLATE_CHUNK_MAX:
            break
        games.extend(bucket)
    return games


def _align_league_schedule_to_clock(db: Session, state: CurrentSeasonState) -> None:
    """SIM-511: keep unplayed league dates contiguous with the live season clock.

    Schedules are authored from Jan 1; cups may already have advanced
    ``current_date``. Rebase before the next league day so Next Event plays one
    packed game-day at a time instead of snapping across a multi-day gap.
    A one-day lead (clock on the day just played, next game tomorrow) is normal
    and must not pull the slate backward onto a finished date.
    """
    from backend.sim.schedule import align_regular_season_dates_to_clock

    clock_date = state.current_date or _season_epoch(state.season)
    earliest = _next_scheduled_game_date(db, state.season, None)
    if earliest is None or earliest == clock_date:
        return
    gap = (earliest - clock_date).days
    if gap == 1:
        return
    align_regular_season_dates_to_clock(db, state.season, clock_date)


def simulate_next_day(db: Session, rng: random.Random | None = None, *, bulk: bool = False) -> dict:
    """
    Simulate the next league game-day: all regular games on the earliest upcoming
    scheduled date at or after ``current_date``.

    If no games remain, advances the calendar to ``postseason_i``. Updates
    ``phase_day``, ``current_date``, and optionally stores a SimulationResult.
    """
    rng = rng or random.Random()
    state = _get_state(db)
    # SIM-310: national-team duty is current before club lineups are built.
    from backend.sim.nt_duty import sync_national_tournament_duty

    sync_national_tournament_duty(db, state.season)
    db.info["sim353_nt_duty_synced"] = True
    # SIM-511: cups leave the clock past Jan-1-dated league games — align first.
    _align_league_schedule_to_clock(db, state)
    target_date = _next_scheduled_game_date(db, state.season, state.current_date)
    # Plain: No future games from today — either season is done or we need to scan from epoch.
    if target_date is None:
        if _count_scheduled_regular_games(db, state.season) == 0:
            return _leave_league_row(db, state, bulk=bulk)
        # After align, a rescan should not be needed; keep as a safe fallback.
        target_date = _next_scheduled_game_date(db, state.season, None)
        if target_date is None:
            return _leave_league_row(db, state, bulk=bulk)

    games = list(
        db.scalars(
            select(Game).where(
                and_(
                    Game.season == state.season,
                    Game.date == target_date,
                    Game.status == "scheduled",
                    Game.game_type == "regular",
                )
            )
        ).all()
    )
    if bulk:
        games = _expand_league_slate(db, state, games, target_date=target_date)
    slate_dates = sorted({game.date for game in games if game.date is not None})
    slate_date = slate_dates[0] if slate_dates else target_date
    day_cache = SimDayCache(season=state.season, game_date=slate_date)
    team_ids = {game.home_team_id for game in games} | {game.away_team_id for game in games}
    if team_ids:
        for team in db.scalars(select(Team).where(Team.id.in_(team_ids))).all():
            day_cache.teams[team.id] = team
        league_ids = {team.league_id for team in day_cache.teams.values() if team.league_id}
        if league_ids:
            for league in db.scalars(select(League).where(League.id.in_(league_ids))).all():
                day_cache.leagues[league.id] = league
        # One recent-SP query for the whole day instead of per team.
        day_cache.warm_recent_starters(db, team_ids)
        for team in list(day_cache.teams.values()):
            day_cache.ensure_team(db, team)
    for game in games:
        day_cache.games[game.id] = game
    results = simulate_games_batch(
        db,
        games,
        rng=rng,
        write_logs=_bulk_writes_full_logs(db, bulk=bulk),
        flush=not bulk,
        cache=day_cache,
    )
    # SIM-511: interactive Next Event is always one calendar day. Bulk slates may
    # pack several packed game-dates into one worker batch — count those dates.
    if bulk and len(slate_dates) > 1:
        state.current_date = slate_dates[-1]
        steps = len(slate_dates)
    else:
        # Land on the day just played, then +1 so the next click is the next date.
        state.current_date = slate_dates[0] if slate_dates else target_date
        _continue_calendar_date(state, days=1)
        steps = 1
    state.phase_day += steps
    bump_season_progress(state, steps)
    # SIM-40: advance IL clocks one calendar day per date in this slate.
    from backend.sim.injuries import tick_injuries

    for game_date in slate_dates or [target_date]:
        tick_injuries(db)
        # SIM-291: once per calendar month, +1 for call-ups and heavy-PT players.
        # Same-month days return before any roster query.
        maybe_monthly_in_season_bumps(db, state.season, game_date)
    # SIM-238 / SIM-298: interactive days recap immediately. Bulk defers one
    # refresh to the end of the run so rest-of-season is not storyline-bound.
    if bulk:
        db.info["sim298_storylines_pending"] = True
    else:
        from backend.storylines import update_storylines_after_league_day

        update_storylines_after_league_day(
            db,
            season=state.season,
            game_date=target_date,
            phase_day=state.phase_day,
            day_games=games,
        )
    # Plain: Interactive sim pauses for review; bulk keeps going until finalize.
    state.paused_for_review = not bulk
    clock = _result_clock(state)
    display_day = clock["display_day"] or f"Day {state.phase_day}"
    payload = {
        "phase": state.current_phase,
        "phase_day": state.phase_day,
        **clock,
        "games": results,
    }
    if not bulk:
        _store_result(db, state.season, "league_day", f"League {display_day} completed.", payload)
    else:
        from backend.sim.engine import flush_bulk_day

        flush_bulk_day(db)
    return payload


def simulate_to_date(db: Session, target_date: date, rng: random.Random | None = None, *, bulk: bool = True) -> list[dict]:
    """
    Bulk-simulate league days until ``current_date`` passes ``target_date`` or
    the league phase ends.

    Returns a list of per-day payloads from ``simulate_next_day``.
    """
    state = _get_state(db)
    results = []
    with large_slate_batch(db, league="rest", date_cap=target_date):
        # Plain: Keep simming league days while still in league and next game date is on or before target.
        while state.current_phase == "league" and state.current_date <= target_date:
            next_date = _next_scheduled_game_date(db, state.season, state.current_date)
            if next_date is None or next_date > target_date:
                break
            results.append(simulate_next_day(db, rng=rng, bulk=bulk))
            if bulk:
                state.paused_for_review = False
    if bulk and results:
        state = _get_state(db)
        _finalize_bulk_advance(db, state, len(results))
    return results


def simulate_full_season(db: Session, rng: random.Random | None = None, *, bulk: bool = True) -> list[dict]:
    """
    Bulk-simulate the entire regular league schedule for the current season.

    Stops when no scheduled regular games remain (may auto-advance to postseason).
    """
    state = _get_state(db)
    results = []
    with large_slate_batch(db, **large_slate_batch_kwargs(full_season=True)):
        while state.current_phase == "league":
            next_date = _next_scheduled_game_date(db, state.season, state.current_date)
            if next_date is None:
                results.append(_leave_league_row(db, state, bulk=bulk))
                break
            results.append(simulate_next_day(db, rng=rng, bulk=bulk))
            if bulk:
                state.paused_for_review = False
    if bulk and results:
        state = _get_state(db)
        _finalize_bulk_advance(db, state, len(results))
    return results


# =============================================================================
# OFFSEASON / TOURNAMENT EVENT HANDLERS
# =============================================================================


def offseason_needs_confirm(state: CurrentSeasonState) -> bool:
    """True when offseason movement/BQ has not been confirmed for this season year."""
    if state is None or _normalize_phase(state.current_phase) != "offseason":
        return False
    return int(state.offseason_applied_season or 0) != int(state.season)


def is_offseason_confirm_checkpoint(payload: dict | None) -> bool:
    """True when a bulk/interactive step paused for the offseason movement report."""
    if not payload:
        return False
    return bool(payload.get("needs_confirm")) or payload.get("checkpoint") == "offseason_confirm"


def preview_offseason_report(db: Session, state: CurrentSeasonState | None = None) -> dict:
    """Dry-run promo/rel + BQ for the prior season; no writes."""
    from backend.bq_auto_adjust import run_bq_auto_adjust

    state = state or _get_state(db)
    # Epoch year 2000 has no prior baseball season — do not invent 1999 archives.
    prior_season = prior_completed_season(state.season)
    # BQ reflects the season that just finished, before clubs change leagues.
    bq_as_of = prior_season if prior_season is not None else int(state.season)
    bq_summary = run_bq_auto_adjust(db, as_of_season=bq_as_of, dry_run=True)
    movement_summary = (
        process_season_end(prior_season, db, dry_run=True)
        if prior_season is not None
        else {"applied_moves": [], "warnings": [], "playoffs": [], "dry_run": True}
    )
    promotions = [row for row in movement_summary.get("applied_moves") or [] if row.get("movement") == "promoted"]
    relegations = [row for row in movement_summary.get("applied_moves") or [] if row.get("movement") == "relegated"]
    def _stored_pair(row: dict) -> tuple[float, float]:
        start = row.get("from_stored", row.get("from"))
        end = row.get("to_stored", row.get("to"))
        return float(start or 0), float(end or 0)

    bq_up = [row for row in bq_summary.get("changed") or [] if _stored_pair(row)[1] > _stored_pair(row)[0]]
    bq_down = [row for row in bq_summary.get("changed") or [] if _stored_pair(row)[1] < _stored_pair(row)[0]]
    team_move_count = len(promotions) + len(relegations)
    bq_move_count = len(bq_up) + len(bq_down)
    team_note = (
        "No teams moved this offseason."
        if team_move_count == 0
        else f"{len(promotions)} team promotion(s), {len(relegations)} relegation(s)."
    )
    bq_note = (
        "No baseball-quality promotions or relegations."
        if bq_move_count == 0
        else f"{len(bq_up)} BQ promotion(s), {len(bq_down)} BQ relegation(s)."
    )
    from backend.sim.relegation import clubs_needing_division_assignment

    # Include clubs that will land without a division after promo/rel, not only
    # current orphans (those show up a year too late for schedule generation).
    unassigned = clubs_needing_division_assignment(db, movement_summary.get("applied_moves") or [])
    pending_unassigned = [row for row in unassigned if row.get("pending_move")]
    return {
        "needs_confirm": True,
        "checkpoint": "offseason_confirm",
        "season": state.season,
        "prior_season": prior_season,
        "phase": state.current_phase,
        "phase_day": state.phase_day,
        "already_applied": not offseason_needs_confirm(state),
        "movement": movement_summary,
        "bq_auto_adjust": bq_summary,
        "promotions": promotions,
        "relegations": relegations,
        "bq_promotions": bq_up,
        "bq_relegations": bq_down,
        "bq_groups": bq_summary.get("bq_groups") or [],
        "bq_spread_mode": bq_summary.get("spread_mode"),
        "bq_spread_label": bq_summary.get("spread_label"),
        "no_team_moves": team_move_count == 0,
        "no_bq_moves": bq_move_count == 0,
        "unassigned_divisions": unassigned,
        "pending_division_assignments": pending_unassigned,
        "message": (
            f"{team_note} {bq_note} Confirm and proceed to apply, then player development runs automatically."
        ),
    }


CONFIRM_STEP_TOTAL = 7


def _notify_confirm_step(on_step, key: str, message: str, current: int) -> None:
    """Progress-only hook. Never changes offseason writes or order."""
    if on_step is None:
        return
    on_step(key, message, current, CONFIRM_STEP_TOTAL)


def confirm_offseason(
    db: Session,
    rng: random.Random | None = None,
    *,
    division_assignments: dict[int, int] | None = None,
    on_step=None,
) -> dict:
    """Apply the pending offseason report, run player development, advance to intl_phase_i."""
    rng = rng or random.Random()
    state = _get_state(db)
    if _normalize_phase(state.current_phase) != "offseason":
        raise ValueError("Offseason confirm is only available during the offseason phase.")
    return _apply_offseason_and_advance(
        db,
        state,
        rng,
        bulk=False,
        division_assignments=division_assignments,
        on_step=on_step,
    )


def _run_offseason_trade_window(db: Session, season: int, rng: random.Random, *, on_step=None) -> dict:
    """Trade window, then free agency (SIM-225).

    Retirements and rare position changes have already run, so clubs carry
    holes (and occasional surplus). The FA pool is normalized first so
    amateurs are eligible to sign, but *signings* wait until after trades —
    a full FA pass before the window fills every hole and yields zero deals
    (reproduced on Universe Game). Trades match surplus vs need; FA then
    fills whatever remains. There is no draft and no in-season FA window.
    """
    from time import perf_counter

    from backend.sim.trades import run_trade_window

    try:
        from backend.sim.free_agency import (
            enter_amateurs_into_free_agency,
            normalize_free_agent_pool,
            run_free_agency,
        )
    except ImportError:
        enter_amateurs_into_free_agency = None
        normalize_free_agent_pool = None
        run_free_agency = None

    timing_ms: dict[str, float] = {}
    if enter_amateurs_into_free_agency is not None:
        enter_amateurs_into_free_agency(db)
    if normalize_free_agent_pool is not None:
        normalize_free_agent_pool(db)

    _notify_confirm_step(on_step, "trades", "Confirm: trades", 5)
    step = perf_counter()
    trade_summary = run_trade_window(db, season, rng)
    timing_ms["trades"] = round((perf_counter() - step) * 1000, 1)

    fa_summary: dict = {
        "season": int(season),
        "skipped": True,
        "reason": "not_built",
        "new_players": [],
        "from_pool": 0,
        "generated": 0,
        "remaining_free_agents": 0,
    }
    if run_free_agency is not None:
        _notify_confirm_step(on_step, "free_agency", "Confirm: free agency", 6)
        step = perf_counter()
        fa_summary = run_free_agency(db, season, rng)
        timing_ms["free_agency"] = round((perf_counter() - step) * 1000, 1)

    trade_summary["free_agency"] = fa_summary
    trade_summary["timing_ms"] = timing_ms
    return trade_summary


def _apply_offseason_and_advance(
    db: Session,
    state: CurrentSeasonState,
    rng: random.Random,
    *,
    bulk: bool = False,
    division_assignments: dict[int, int] | None = None,
    on_step=None,
) -> dict:
    """Write promo/rel + BQ, auto-run PD and the trade window, then leave offseason."""
    from backend.bq_auto_adjust import run_bq_auto_adjust
    from backend.models import PlayerSkills
    from backend.sim.relegation import apply_division_assignments

    # None on the opening offseason of epoch year 2000 (no fictional 1999).
    prior_season = prior_completed_season(state.season)
    overrides = {
        int(team_id): int(division_id)
        for team_id, division_id in (division_assignments or {}).items()
        if team_id is not None and division_id is not None
    }
    hof_summary: dict = {"skipped": True, "reason": "already_applied", "inducted": [], "eligible_count": 0}
    trade_summary: dict = {
        "season": int(state.season),
        "trade_count": 0,
        "trades": [],
        "skipped": True,
        "reason": "already_applied",
    }
    division_assignment_summary: list[dict] = []
    timing_ms: dict[str, float] = {}
    apply_started = perf_counter()
    if int(state.offseason_applied_season or 0) == int(state.season):
        movement_summary = {"applied_moves": [], "warnings": [], "playoffs": [], "already_applied": True}
        bq_summary = {"changed": [], "already_applied": True}
        development_summary = {"retired_players": [], "new_players": [], "already_applied": True}
    else:
        bq_as_of = prior_season if prior_season is not None else int(state.season)
        _notify_confirm_step(on_step, "bq", "Confirm: baseball quality", 1)
        step = perf_counter()
        bq_summary = run_bq_auto_adjust(db, as_of_season=bq_as_of)
        timing_ms["bq"] = round((perf_counter() - step) * 1000, 1)
        _notify_confirm_step(on_step, "promo", "Confirm: promotion and relegation", 2)
        step = perf_counter()
        movement_summary = (
            process_season_end(prior_season, db, division_overrides=overrides)
            if prior_season is not None
            else {"applied_moves": [], "warnings": []}
        )
        timing_ms["season_end"] = round((perf_counter() - step) * 1000, 1)
        moved_with_division = {
            int(row["team_id"])
            for row in (movement_summary.get("applied_moves") or [])
            if row.get("to_division_id")
        }
        leftover = {
            team_id: division_id
            for team_id, division_id in overrides.items()
            if team_id not in moved_with_division
        }
        step = perf_counter()
        division_assignment_summary = apply_division_assignments(db, leftover)
        timing_ms["divisions"] = round((perf_counter() - step) * 1000, 1)
        if prior_season is not None:
            # BQ has already been applied; fold those deltas into the frozen yearbook.
            from backend.yearbook import write_yearbook_snapshot

            step = perf_counter()
            write_yearbook_snapshot(db, prior_season, bq_summary=bq_summary)
            timing_ms["yearbook"] = round((perf_counter() - step) * 1000, 1)
        # Develop from the season that has skill rows. Post-GAC offseason uses
        # prior_season; a fresh seed already in offseason only has state.season skills.
        development_from = None
        if prior_season is not None and db.scalar(
            select(PlayerSkills.id).where(PlayerSkills.season == prior_season).limit(1)
        ):
            development_from = prior_season
        elif db.scalar(select(PlayerSkills.id).where(PlayerSkills.season == int(state.season)).limit(1)):
            development_from = int(state.season)
        _notify_confirm_step(on_step, "development", "Confirm: player development", 3)
        step = perf_counter()
        development_summary = (
            run_offseason_development(db, development_from, rng=rng)
            if development_from is not None
            else {"retired_players": [], "new_players": []}
        )
        timing_ms["development"] = round((perf_counter() - step) * 1000, 1)
        # SIM-240: HOF class after retirement processing (wait years use retired_season).
        from backend.hall_of_fame import run_hall_of_fame_induction

        _notify_confirm_step(on_step, "hof", "Confirm: Hall of Fame", 4)
        step = perf_counter()
        hof_summary = run_hall_of_fame_induction(db, class_season=int(state.season))
        timing_ms["hall_of_fame"] = round((perf_counter() - step) * 1000, 1)
        # SIM-225 / SIM-224: trade window on post-retirement holes, then FA
        # fills remaining spots (amateurs enter the pool in that pass; no draft).
        step = perf_counter()
        trade_summary = _run_offseason_trade_window(db, int(state.season), rng, on_step=on_step)
        timing_ms["trades_fa"] = round((perf_counter() - step) * 1000, 1)
        nested = trade_summary.get("timing_ms") if isinstance(trade_summary, dict) else None
        if isinstance(nested, dict):
            for key, value in nested.items():
                timing_ms[f"trades_fa.{key}"] = value
        season_nested = movement_summary.get("timing_ms") if isinstance(movement_summary, dict) else None
        if isinstance(season_nested, dict):
            for key, value in season_nested.items():
                timing_ms[f"season_end.{key}"] = value
        fa_names = list((trade_summary.get("free_agency") or {}).get("new_players") or [])
        if fa_names:
            development_summary["new_players"] = [
                *list(development_summary.get("new_players") or []),
                *fa_names,
            ]
        state.offseason_applied_season = int(state.season)

    _notify_confirm_step(on_step, "leave", "Confirm: leaving offseason", 7)
    _mark_phase_complete(db, state.season, "offseason")
    payload = _finish_schedule_row(db, state, f"Offseason for {state.season} completed.", bulk=bulk)
    payload["movement"] = movement_summary
    payload["bq_auto_adjust"] = bq_summary
    payload["development"] = development_summary
    payload["free_agency"] = trade_summary.get("free_agency") or {}
    payload["hall_of_fame"] = hof_summary
    payload["trades"] = trade_summary
    payload["division_assignments"] = division_assignment_summary
    payload["needs_confirm"] = False
    payload["checkpoint"] = None
    timing_ms["apply"] = round((perf_counter() - apply_started) * 1000, 1)
    payload["timing_ms"] = timing_ms
    logger.info("offseason confirm timing_ms=%s", timing_ms)
    return payload


def _run_offseason_event(db: Session, state: CurrentSeasonState, rng: random.Random, *, bulk: bool = False) -> dict:
    """
    Offseason step: preview promo/rel + BQ until confirmed; never apply outside offseason.

    Bulk jobs always stop at this checkpoint (do not auto-confirm). After confirm,
    player development runs in the same apply step.
    """
    if _normalize_phase(state.current_phase) != "offseason":
        raise ValueError("Offseason processing can only run during the offseason phase.")

    if offseason_needs_confirm(state):
        report = preview_offseason_report(db, state)
        state.paused_for_review = True
        if not bulk:
            _store_result(db, state.season, "offseason_preview", report["message"], report)
        return report

    return _apply_offseason_and_advance(db, state, rng, bulk=bulk)


def _incomplete_family_tournaments(
    db: Session, season: int, phase: str | None, family_key: str
) -> list[Tournament]:
    """Incomplete ladder events in this season, lowest tier first.

    A schedule family row ignores the legacy phase bucket (``event`` or blank).
    """
    conditions = [
        Tournament.season == season,
        Tournament.family_key == family_key,
        Tournament.status != "complete",
    ]
    if phase and phase not in {"event"}:
        conditions.append(Tournament.phase == phase)
    return list(
        db.scalars(
            select(Tournament).where(and_(*conditions)).order_by(Tournament.family_tier, Tournament.id)
        ).all()
    )


def _family_tournaments_complete(db: Session, season: int, phase: str, family_key: str) -> bool:
    """True when no conference in this family still has games this phase."""
    return not _incomplete_family_tournaments(db, season, phase, family_key)


def _run_one_tournament_round(
    db: Session, state: CurrentSeasonState, tournament: Tournament, *, bulk: bool = False
) -> tuple[dict, bool, TournamentStage | None]:
    """Assemble and simulate one round. Does not bump the calendar.

    Returns (payload, tournament_finished, stage_just_played).
    """
    from backend.sim.nt_duty import sync_national_tournament_duty

    repair_unfinished_swiss_pool_race(db, tournament)

    # SIM-353: assemble only this tournament. Do not recalculate every club
    # record or re-resolve every unstarted league playoff on each round — that
    # path was ~minutes on large universes even when the step was one game.
    # assemble_club_entries already refreshes this event while it is unplayed;
    # world-wide repair stays on seed / explicit maintenance.
    if tournament.type == "gac":
        assemble_tournament_entries(db, tournament)
        db.flush()
    elif tournament.team_source == "club" and tournament.entry_config:
        # Mid-series rounds already have a final game — skip assemble entirely.
        has_final = (
            db.scalar(
                select(func.count())
                .select_from(Game)
                .where(Game.tournament_id == tournament.id, Game.status == "final")
            )
            or 0
        ) > 0
        if not has_final:
            assemble_tournament_entries(db, tournament)
            db.flush()
    elif tournament.team_source == "national":
        assemble_tournament_entries(db, tournament)
        db.flush()
        sync_national_tournament_duty(db, state.season)

    stage = db.scalar(
        select(TournamentStage)
        .where(and_(TournamentStage.tournament_id == tournament.id, TournamentStage.status != "complete"))
        .order_by(TournamentStage.stage_number)
    )
    if stage is None:
        tournament.status = "complete"
        sync_national_tournament_duty(db, state.season)
        return {"games": 0, "status": "complete"}, True, None

    write_logs = _bulk_writes_full_logs(db, bulk=bulk)
    payload = _simulate_stage_round(db, stage, write_logs=write_logs)
    db.refresh(stage)
    db.refresh(tournament)
    from backend.storylines import update_tournament_run_storylines

    update_tournament_run_storylines(db, tournament=tournament, phase_day=state.phase_day)
    if tournament.status == "complete":
        sync_national_tournament_duty(db, state.season)
    return payload, tournament.status == "complete", stage


def _simulate_stage_round(db: Session, stage: TournamentStage, *, write_logs: bool) -> dict:
    """Dispatch one calendar round by stage format (pool, swiss, or bracket).

    SIM-349: GAC used to always call simulate_bracket_round, which orphaned pool
    games (group_id null) so pool standings never updated.
    """
    repair_orphaned_pool_games(db, stage)
    if stage.format in {"pool_play", "round_robin"}:
        return simulate_pool_stage(db, stage.id, write_logs=write_logs)
    if stage.format == "swiss_pool_race":
        return simulate_swiss_pool_race_round(db, stage.id, write_logs=write_logs)
    if stage.format == "swiss":
        return simulate_swiss_round(db, stage.id, write_logs=write_logs)
    return simulate_bracket_round(db, stage.id, write_logs=write_logs)


def _family_remaining_work(db: Session, season: int, phase: str, family_key: str) -> tuple[int, int]:
    """Calendar steps = longest remaining conference; games = all conferences this family round."""
    remaining_events = 0
    remaining_games = 0
    for event in _incomplete_family_tournaments(db, season, phase, family_key):
        stage = db.scalar(
            select(TournamentStage)
            .where(and_(TournamentStage.tournament_id == event.id, TournamentStage.status != "complete"))
            .order_by(TournamentStage.stage_number)
        )
        if stage is None:
            continue
        events, games = _estimate_stage_remaining_work(db, stage)
        remaining_events = max(remaining_events, events)
        remaining_games += games
    return remaining_events, remaining_games


def _run_family_tournament_round(
    db: Session, state: CurrentSeasonState, family_key: str, *, bulk: bool = False
) -> dict:
    """One calendar step plays a round in every incomplete conference of the family."""
    from backend.sim.nt_duty import sync_national_tournament_duty
    from backend.wbl import FAMILY_NAME

    siblings = _incomplete_family_tournaments(db, state.season, state.current_phase, family_key)
    game_count = 0
    last_event = siblings[-1] if siblings else None
    for event in siblings:
        payload, _finished, _stage = _run_one_tournament_round(db, state, event, bulk=bulk)
        game_count += int(payload.get("games") or 0)
        last_event = event

    sync_national_tournament_duty(db, state.season)
    _bump_event_clock_if_progressed(state, games=game_count)
    state.paused_for_review = not bulk
    conference_count = len(siblings)
    headline = (
        f"{FAMILY_NAME}: {game_count} game{'s' if game_count != 1 else ''} "
        f"across {conference_count} table{'s' if conference_count != 1 else ''}."
    )
    wrapped = {
        "phase": state.current_phase,
        "phase_day": state.phase_day,
        **_result_clock(state),
        "details": {"games": game_count, "conferences": conference_count},
        "tournament_id": last_event.id if last_event is not None else None,
        "tournament_name": FAMILY_NAME,
        "family_key": family_key,
        "message": headline,
    }
    # SIM-528: do not persist empty family ticks — caller may collapse into the next step.
    if not bulk and game_count > 0:
        _store_result(db, state.season, "tournament_pool", headline, wrapped)
    return wrapped


def _run_tournament_phase_event(
    db: Session,
    state: CurrentSeasonState,
    *,
    bulk: bool = False,
    _collapse_depth: int = 0,
) -> dict:
    """
    Advance one tournament calendar phase (intl, preseason, postseason) by one round
    or finish/advance phase when no incomplete tournaments remain.

    Big XII conferences share one step: every incomplete conference plays a round.
    """
    from backend.wbl import FAMILY_KEY

    # SIM-408: mid-session activate skips heavy repair_database — reopen ghost-complete
    # knockout dests (e.g. STPC Final Four) before picking the next incomplete event.
    try:
        from backend.super_test_gac import ensure_super_test_gac_matrix

        ensure_super_test_gac_matrix(db)
    except Exception:
        pass
    try:
        from backend.sim.tournament_engine import repair_best_of_series_group_advancement

        repair_best_of_series_group_advancement(db)
    except Exception:
        pass

    tournament = _next_incomplete_tournament(db, state.season, state.current_phase)
    # Plain: No tournaments left — end season after postseason_ii, else go to next phase.
    if tournament is None:
        if state.current_phase == "postseason_ii":
            return _complete_season(db, state, bulk=bulk)
        return _advance_phase(db, state, _next_phase(state.current_phase), f"{state.current_phase} complete.", bulk=bulk)

    if (tournament.family_key or "") == FAMILY_KEY:
        wrapped = _run_family_tournament_round(db, state, FAMILY_KEY, bulk=bulk)
        if (
            _should_collapse_empty_tournament_tick(wrapped)
            and _collapse_depth < _EMPTY_TICK_COLLAPSE_LIMIT
        ):
            return _run_tournament_phase_event(
                db, state, bulk=bulk, _collapse_depth=_collapse_depth + 1
            )
        return wrapped

    payload, finished, stage = _run_one_tournament_round(db, state, tournament, bulk=bulk)
    games = int(payload.get("games") or 0)
    if finished and games == 0:
        return _finish_tournament_in_phase(
            db,
            state,
            tournament,
            f"{tournament.name} complete.",
            bulk=bulk,
        )

    if (
        games == 0
        and not payload.get("waiting_for_entries")
        and not finished
        and _collapse_depth < _EMPTY_TICK_COLLAPSE_LIMIT
    ):
        return _run_tournament_phase_event(
            db, state, bulk=bulk, _collapse_depth=_collapse_depth + 1
        )

    result_type = "tournament_pool"
    if stage is not None and stage.format not in {"pool_play", "round_robin"}:
        result_type = "tournament_swiss" if "swiss" in (stage.format or "") else "tournament_round"
    if stage is None:
        headline, highlights = f"{tournament.name} complete.", []
    else:
        headline, highlights = build_tournament_round_headline(db, tournament, stage, payload)
    _bump_event_clock_if_progressed(
        state,
        games=games,
        round_complete=bool(payload.get("round_complete")),
        finished=bool(finished),
    )
    state.paused_for_review = not bulk
    wrapped_payload = merge_highlights_into_payload(
        {
            "phase": state.current_phase,
            "phase_day": state.phase_day,
            **_result_clock(state),
            "details": payload,
            "tournament_id": tournament.id,
            "tournament_name": tournament.name,
            "message": headline,
        },
        headline,
        highlights,
    )
    if not bulk:
        _store_result(db, state.season, result_type, headline, wrapped_payload)
    return wrapped_payload


def _run_bracket_phase_event(
    db: Session,
    state: CurrentSeasonState,
    *,
    bulk: bool = False,
    _collapse_depth: int = 0,
) -> dict:
    """
    Advance the GAC (grand championship) phase: one bracket round, or roll season
    forward to offseason when GAC is fully complete.
    """
    tournament = db.scalar(
        select(Tournament).where(
            and_(
                Tournament.season == state.season,
                Tournament.phase == state.current_phase,
                Tournament.status != "complete",
            )
        )
    )
    if tournament is not None and state.current_phase == "gac":
        assemble_tournament_entries(db, tournament)

    # Plain: GAC finished — increment season, seed next year, start offseason.
    if tournament is None:
        if state.current_phase == "gac":
            completed_season = state.season
            payload = {
                "season": completed_season,
                "phase": state.current_phase,
                "phase_day": state.phase_day,
                "message": "Season complete. Beginning next offseason.",
                "yearly_report_path": f"/yearly-report/{completed_season}",
                "yearly_report_season": completed_season,
            }
            try:
                from backend.yearly_report import archive_standings_for_report

                archive = archive_standings_for_report(db, completed_season)
                payload["yearly_report"] = bool(archive.get("yearly_report"))
            except Exception:
                payload["yearly_report"] = False
            _mark_phase_complete(db, state.season, "gac")
            state.season += 1
            state.current_phase = "offseason"
            state.phase_day = 1
            reset_season_progress(state)
            state.current_date = _season_epoch(state.season) + timedelta(days=state.phase_day - 1)
            state.paused_for_review = not bulk
            _prepare_next_season(db, state)
            if not bulk:
                _store_result(db, state.season - 1, "season_end", "Season complete.", payload)
            from backend.world_io import request_year_end_quicksave

            request_year_end_quicksave()
            payload["year_end_quicksave"] = True
            return payload
        return _advance_phase(db, state, _next_phase(state.current_phase), f"{state.current_phase} complete.", bulk=bulk)

    stage = db.scalar(
        select(TournamentStage)
        .where(and_(TournamentStage.tournament_id == tournament.id, TournamentStage.status != "complete"))
        .order_by(TournamentStage.stage_number)
    )
    if stage is None:
        tournament.status = "complete"
        return _finish_tournament_in_phase(
            db,
            state,
            tournament,
            f"{tournament.name} complete.",
            bulk=bulk,
        )

    write_logs = _bulk_writes_full_logs(db, bulk=bulk)
    payload = _simulate_stage_round(db, stage, write_logs=write_logs)
    db.refresh(stage)
    games = int(payload.get("games") or 0)
    if (
        games == 0
        and not payload.get("waiting_for_entries")
        and _collapse_depth < _EMPTY_TICK_COLLAPSE_LIMIT
    ):
        db.refresh(tournament)
        if tournament.status == "complete":
            return _finish_tournament_in_phase(
                db,
                state,
                tournament,
                f"{tournament.name} complete.",
                bulk=bulk,
            )
        return _run_bracket_phase_event(
            db, state, bulk=bulk, _collapse_depth=_collapse_depth + 1
        )
    headline, highlights = build_tournament_round_headline(db, tournament, stage, payload)
    _bump_event_clock_if_progressed(
        state,
        games=games,
        round_complete=bool(payload.get("round_complete")),
    )
    state.paused_for_review = not bulk
    result_type = "tournament_pool"
    if stage.format not in {"pool_play", "round_robin"}:
        result_type = "tournament_swiss" if "swiss" in (stage.format or "") else "tournament_round"
    wrapped_payload = merge_highlights_into_payload(
        {
            "phase": state.current_phase,
            "phase_day": state.phase_day,
            **_result_clock(state),
            "details": payload,
            "tournament_id": tournament.id,
            "tournament_name": tournament.name,
            "message": headline,
        },
        headline,
        highlights,
    )
    if not bulk:
        _store_result(db, state.season, result_type, headline, wrapped_payload)
    from backend.storylines import update_tournament_run_storylines

    update_tournament_run_storylines(db, tournament=tournament, phase_day=state.phase_day)
    return wrapped_payload


def repair_tournament_phase_day(db: Session) -> bool:
    """
    Reset runaway ``phase_day`` counters left by per-event tournament sim increments.

    If the active phase is tournament-related and ``phase_day`` exceeds 365,
    resets to day 1 and realigns ``current_date`` to the season epoch. Returns
    True when a repair was applied.
    """
    state = db.get(CurrentSeasonState, 1)
    if state is None:
        return False
    if state.current_phase not in TOURNAMENT_CALENDAR_PHASES and state.current_phase not in {"gac", "playoffs", "event"}:
        return False
    if state.phase_day <= 365:
        return False
    last_tournament_date = db.scalar(
        select(func.max(Game.date)).where(
            and_(
                Game.season == state.season,
                Game.game_type == "tournament",
                Game.status == "final",
                Game.date.is_not(None),
            )
        )
    )
    state.phase_day = 1
    state.current_date = last_tournament_date or _season_epoch(state.season)
    db.flush()
    return True


def _next_incomplete_tournament(db: Session, season: int, phase: str) -> Tournament | None:
    """Return the first incomplete tournament for the given season and phase."""
    return db.scalar(
        select(Tournament)
        .where(
            and_(
                Tournament.season == season,
                Tournament.phase == phase,
                Tournament.status != "complete",
            )
        )
        .order_by(Tournament.id)
    )


def _phase_tournaments_complete(db: Session, season: int, phase: str) -> bool:
    """True when every tournament in this season phase has status complete."""
    remaining = db.scalar(
        select(func.count(Tournament.id)).where(
            and_(
                Tournament.season == season,
                Tournament.phase == phase,
                Tournament.status != "complete",
            )
        )
    )
    return not remaining


def _finish_tournament_in_phase(
    db: Session,
    state: CurrentSeasonState,
    tournament: Tournament,
    message: str,
    *,
    bulk: bool = False,
    _collapse_depth: int = 0,
) -> dict:
    """
    Mark a tournament finished within the current phase.

    If that was the last tournament in the phase, advance phase or complete season;
    otherwise SIM-528 collapses the empty completion tick into the next event.
    """
    if _phase_tournaments_complete(db, state.season, state.current_phase):
        if state.current_phase == "postseason_ii":
            return _complete_season(db, state, bulk=bulk)
        return _advance_phase(db, state, _next_phase(state.current_phase), message, bulk=bulk)

    # More tournaments remain — skip the empty "X complete" day and play the next one.
    if _collapse_depth >= _EMPTY_TICK_COLLAPSE_LIMIT:
        return _advance_phase(db, state, _next_phase(state.current_phase), message, bulk=bulk)
    return _run_tournament_phase_event(
        db, state, bulk=bulk, _collapse_depth=_collapse_depth + 1
    )


def _complete_season(db: Session, state: CurrentSeasonState, *, bulk: bool = False) -> dict:
    """
    End the current season year after postseason: bump season, set offseason,
    and call ``prepare_new_season`` for the new year.
    """
    completed_season = state.season
    payload = {
        "season": completed_season,
        "phase": state.current_phase,
        "phase_day": state.phase_day,
        "message": "Season complete. Beginning next offseason.",
        "yearly_report_path": f"/yearly-report/{completed_season}",
        "yearly_report_season": completed_season,
    }
    try:
        from backend.yearly_report import archive_standings_for_report

        archive = archive_standings_for_report(db, completed_season)
        payload["yearly_report"] = bool(archive.get("yearly_report"))
    except Exception:
        payload["yearly_report"] = False
    _mark_phase_complete(db, state.season, state.current_phase)
    state.season += 1
    state.current_phase = "offseason"
    state.phase_day = 1
    reset_season_progress(state)
    state.current_date = _season_epoch(state.season) + timedelta(days=state.phase_day - 1)
    state.paused_for_review = not bulk
    _prepare_next_season(db, state)
    if not bulk:
        _store_result(db, state.season - 1, "season_end", "Season complete.", payload)
    from backend.world_io import request_year_end_quicksave

    request_year_end_quicksave()
    payload["year_end_quicksave"] = True
    return payload


def _leave_league_row(db: Session, state: CurrentSeasonState, *, bulk: bool = False) -> dict:
    """League games are finished. Start the next schedule row (often playoffs)."""
    from backend.sim.season_schedule import current_schedule_row, prepare_advance

    row = current_schedule_row(db, state) or prepare_advance(db, state)
    if row is not None and row.kind == "league":
        return _finish_schedule_row(db, state, "Regular season complete.", bulk=bulk)
    return _advance_phase(db, state, "postseason_i", "Regular season complete.", bulk=bulk)


def _finish_schedule_row(db: Session, state: CurrentSeasonState, message: str, *, bulk: bool = False) -> dict:
    """Mark the current event complete and start the next row, or roll the year."""
    from backend.sim.season_schedule import mark_complete_and_activate_next, row_label

    nxt = mark_complete_and_activate_next(db, state)
    if nxt is None:
        return _complete_season(db, state, bulk=bulk)
    # SIM-528: handoff is one necessary transition click — bump Day, but do not
    # insert an empty calendar day between the last cup game and the next row.
    bump_season_progress(state)
    # SIM-511: entering league after cups — attach the packed slate to the clock now.
    if nxt.kind == "league":
        _align_league_schedule_to_clock(db, state)
    state.paused_for_review = not bulk
    label = row_label(db, nxt)
    headline = message if label in message else f"{message} Next: {label}."
    payload = {
        "season": state.season,
        "phase": state.current_phase,
        "phase_day": state.phase_day,
        "schedule_kind": nxt.kind,
        "event_name": label,
        "current_schedule_id": nxt.id,
        **_result_clock(state),
        "message": headline,
    }
    if not bulk:
        _store_result(db, state.season, "league_day", headline, payload)
    return payload


def _run_schedule_row_event(
    db: Session,
    state: CurrentSeasonState,
    row,
    *,
    bulk: bool = False,
    _collapse_depth: int = 0,
) -> dict:
    """Sim the current cup, family, or playoffs row. A finished row starts the next one."""
    from backend.sim.season_schedule import engine_phase_for_kind, row_label, tournaments_for_row
    from backend.wbl import FAMILY_KEY

    if row is None:
        return _run_tournament_phase_event(db, state, bulk=bulk, _collapse_depth=_collapse_depth)
    state.current_phase = engine_phase_for_kind(row.kind)
    if row.kind == "family":
        siblings = _incomplete_family_tournaments(db, state.season, "event", row.family_key or FAMILY_KEY)
        if not siblings:
            return _finish_schedule_row(db, state, f"{row_label(db, row)} complete.", bulk=bulk)
        from backend.sim.undo import capture_tournament_start_checkpoint
        capture_tournament_start_checkpoint(siblings[0].id)
        wrapped = _run_family_tournament_round(db, state, row.family_key or FAMILY_KEY, bulk=bulk)
        if (
            _should_collapse_empty_tournament_tick(wrapped)
            and _collapse_depth < _EMPTY_TICK_COLLAPSE_LIMIT
        ):
            siblings = _incomplete_family_tournaments(db, state.season, "event", row.family_key or FAMILY_KEY)
            if not siblings:
                return _finish_schedule_row(db, state, f"{row_label(db, row)} complete.", bulk=bulk)
            return _run_schedule_row_event(
                db, state, row, bulk=bulk, _collapse_depth=_collapse_depth + 1
            )
        return wrapped

    pending = [item for item in tournaments_for_row(db, row) if item.status != "complete"]
    if not pending:
        return _finish_schedule_row(db, state, f"{row_label(db, row)} complete.", bulk=bulk)
    tournament = pending[0]
    from backend.sim.undo import capture_tournament_start_checkpoint
    capture_tournament_start_checkpoint(tournament.id)
    payload, finished, stage = _run_one_tournament_round(db, state, tournament, bulk=bulk)
    games = int(payload.get("games") or 0)
    if finished and games == 0:
        still = [item for item in tournaments_for_row(db, row) if item.status != "complete"]
        if not still:
            return _finish_schedule_row(db, state, f"{tournament.name} complete.", bulk=bulk)
        return _run_schedule_row_event(db, state, row, bulk=bulk, _collapse_depth=_collapse_depth + 1)

    # SIM-528: empty setup / bye ticks — keep clicking internally until real games.
    if (
        games == 0
        and not payload.get("waiting_for_entries")
        and not finished
        and _collapse_depth < _EMPTY_TICK_COLLAPSE_LIMIT
    ):
        return _run_schedule_row_event(db, state, row, bulk=bulk, _collapse_depth=_collapse_depth + 1)

    result_type = "tournament_pool"
    if stage is not None and stage.format not in {"pool_play", "round_robin"}:
        result_type = "tournament_swiss" if "swiss" in (stage.format or "") else "tournament_round"
    if stage is None:
        headline, highlights = f"{tournament.name} complete.", []
    else:
        headline, highlights = build_tournament_round_headline(db, tournament, stage, payload)
    _bump_event_clock_if_progressed(
        state,
        games=games,
        round_complete=bool(payload.get("round_complete")),
        finished=bool(finished),
    )
    state.paused_for_review = not bulk
    wrapped_payload = merge_highlights_into_payload(
        {
            "phase": state.current_phase,
            "phase_day": state.phase_day,
            **_result_clock(state),
            "details": payload,
            "tournament_id": tournament.id,
            "tournament_name": tournament.name,
            "event_name": tournament.name,
            "message": headline,
        },
        headline,
        highlights,
    )
    if not bulk:
        _store_result(db, state.season, result_type, headline, wrapped_payload)
    return wrapped_payload


def _run_gac_schedule_event(
    db: Session,
    state: CurrentSeasonState,
    *,
    bulk: bool = False,
    _collapse_depth: int = 0,
) -> dict:
    """One GAC round. When that row is done, start the next event or the next year."""
    from backend.sim.season_schedule import current_schedule_row, tournaments_for_row

    state.current_phase = "gac"
    row = current_schedule_row(db, state)
    if row is not None and row.kind == "gac":
        pending = [item for item in tournaments_for_row(db, row) if item.status != "complete"]
        if not pending:
            return _finish_schedule_row(db, state, "GAC complete.", bulk=bulk)
        tournament = pending[0]
        from backend.sim.undo import capture_tournament_start_checkpoint
        capture_tournament_start_checkpoint(tournament.id)
    else:
        return _run_bracket_phase_event(db, state, bulk=bulk)

    assemble_tournament_entries(db, tournament)
    stage = db.scalar(
        select(TournamentStage)
        .where(and_(TournamentStage.tournament_id == tournament.id, TournamentStage.status != "complete"))
        .order_by(TournamentStage.stage_number)
    )
    if stage is None:
        tournament.status = "complete"
        return _finish_schedule_row(db, state, f"{tournament.name} complete.", bulk=bulk)
    write_logs = _bulk_writes_full_logs(db, bulk=bulk)
    payload = _simulate_stage_round(db, stage, write_logs=write_logs)
    db.refresh(stage)
    games = int(payload.get("games") or 0)
    if (
        games == 0
        and not payload.get("waiting_for_entries")
        and _collapse_depth < _EMPTY_TICK_COLLAPSE_LIMIT
    ):
        db.refresh(tournament)
        if tournament.status == "complete":
            return _finish_schedule_row(db, state, f"{tournament.name} complete.", bulk=bulk)
        return _run_gac_schedule_event(db, state, bulk=bulk, _collapse_depth=_collapse_depth + 1)
    headline, highlights = build_tournament_round_headline(db, tournament, stage, payload)
    _bump_event_clock_if_progressed(
        state,
        games=games,
        round_complete=bool(payload.get("round_complete")),
    )
    state.paused_for_review = not bulk
    result_type = "tournament_pool"
    if stage.format not in {"pool_play", "round_robin"}:
        result_type = "tournament_swiss" if "swiss" in (stage.format or "") else "tournament_round"
    wrapped_payload = merge_highlights_into_payload(
        {
            "phase": state.current_phase,
            "phase_day": state.phase_day,
            **_result_clock(state),
            "details": payload,
            "tournament_id": tournament.id,
            "tournament_name": tournament.name,
            "event_name": tournament.name,
            "message": headline,
        },
        headline,
        highlights,
    )
    if not bulk:
        _store_result(db, state.season, result_type, headline, wrapped_payload)
    from backend.storylines import update_tournament_run_storylines

    update_tournament_run_storylines(db, tournament=tournament, phase_day=state.phase_day)
    return wrapped_payload


def _advance_phase(db: Session, state: CurrentSeasonState, phase: str, message: str, *, bulk: bool = False) -> dict:
    """
    Close the current phase in SeasonCalendar, open the next phase at day 1,
    and return a phase-advance payload with headline.
    """
    _mark_phase_complete(db, state.season, state.current_phase)
    state.current_phase = phase
    state.phase_day = 1
    # SIM-339: offseason parks the header Day at 0; other phases keep counting.
    if _normalize_phase(phase) == "offseason":
        reset_season_progress(state)
        state.current_date = _season_epoch(state.season)
    else:
        _continue_calendar_date(state)
        bump_season_progress(state)
    _mark_phase_in_progress(db, state.season, phase)
    state.paused_for_review = not bulk
    headline, highlights = build_phase_advance_headline(message, phase=phase)
    payload = merge_highlights_into_payload(
        {"season": state.season, "phase": phase, "phase_day": state.phase_day, **_result_clock(state), "message": headline},
        headline,
        highlights,
    )
    if not bulk:
        _store_result(db, state.season, "season_end" if phase == "offseason" else "league_day", headline, payload)
    return payload


def _mark_phase_complete(db: Session, season: int, phase: str) -> None:
    """Set a SeasonCalendar row's status to complete for the given season phase."""
    calendar_row = db.scalar(select(SeasonCalendar).where(and_(SeasonCalendar.season == season, SeasonCalendar.phase == phase)))
    if calendar_row is not None:
        calendar_row.status = "complete"


def _mark_phase_in_progress(db: Session, season: int, phase: str) -> None:
    """Mark a season phase as in_progress unless it is already complete."""
    calendar_row = db.scalar(select(SeasonCalendar).where(and_(SeasonCalendar.season == season, SeasonCalendar.phase == phase)))
    if calendar_row is not None and calendar_row.status != "complete":
        calendar_row.status = "in_progress"


def _normalize_phase(phase: str) -> str:
    """Map legacy phase names (e.g. playoffs) to their canonical equivalents."""
    return LEGACY_PHASE_ALIASES.get(phase, phase)


def _next_phase(current_phase: str) -> str:
    """Return the phase that follows ``current_phase`` in PHASE_SEQUENCE (wraps to offseason after gac)."""
    current_phase = _normalize_phase(current_phase)
    if current_phase not in PHASE_SEQUENCE:
        raise ValueError(f"Unsupported phase {current_phase!r}.")
    current_index = PHASE_SEQUENCE.index(current_phase)
    if current_index == len(PHASE_SEQUENCE) - 1:
        return "offseason"
    return PHASE_SEQUENCE[current_index + 1]


def _get_state(db: Session) -> CurrentSeasonState:
    """Load the singleton CurrentSeasonState row (id=1); raise if missing."""
    state = db.get(CurrentSeasonState, 1)
    if state is None:
        raise ValueError("Current season state is not initialized.")
    return state


def _next_scheduled_game_date(db: Session, season: int, from_date: date | None) -> date | None:
    """Earliest scheduled regular-game date for the season, optionally on or after from_date."""
    stmt = select(Game.date).where(and_(Game.season == season, Game.status == "scheduled", Game.game_type == "regular"))
    if from_date is not None:
        stmt = stmt.where(Game.date >= from_date)
    return db.scalar(stmt.order_by(Game.date))


def _league_phase_end_day(db: Session, season: int) -> int:
    """Delegate to league_calendar for the last day index of the league phase."""
    return compute_league_phase_end_day(db, season)


def _is_at_current_phase_end(db: Session, state: CurrentSeasonState) -> bool:
    """
    True when the current phase has no more work (league schedule done, or all
    phase tournaments complete). Used by milestone and end_phase logic.
    """
    phase = _normalize_phase(state.current_phase)
    # Plain: League ends when no scheduled games left; if games exist, all must be played.
    if phase == "league":
        if _count_scheduled_regular_games(db, state.season) > 0:
            return False
        if _count_regular_games(db, state.season) > 0:
            return True
        return state.phase_day >= _league_phase_end_day(db, state.season)
    if phase == "event" or phase in TOURNAMENT_CALENDAR_PHASES or phase == "gac":
        from backend.sim.season_schedule import current_schedule_row, row_work_remaining

        row = current_schedule_row(db, state)
        if row is not None and row.kind in {"tournament", "family", "playoffs", "gac"}:
            return not row_work_remaining(db, row)
        return _phase_tournaments_complete(db, state.season, phase)
    return False


def _store_result(db: Session, season: int, result_type: str, headline: str, payload: dict) -> None:
    """Persist one SimulationResult row for the UI/history feed."""
    db.add(SimulationResult(season=season, result_type=result_type, headline=headline, payload=payload))


def _prepare_next_season(db: Session, state: CurrentSeasonState) -> None:
    """Seed schedules and calendar rows for state.season; mark offseason in progress."""
    db.info.pop("sim298_current_season", None)
    db.info.pop("sim298_roster_memo", None)
    db.info.pop("sim298_verbose_pbp", None)
    from backend.sim.play_archive import compact_historic_play_logs

    # SIM-298 C: seasons older than last year become gzip play logs.
    compact_historic_play_logs(db, current_season=int(state.season))
    prepare_new_season(db, state.season)
    from backend.roster_utils import release_nt_year_locks

    # SIM-297: last season's national-team commitment does not carry into the new year.
    release_nt_year_locks(db, int(state.season))
    for row in db.scalars(select(SeasonCalendar).where(SeasonCalendar.season == state.season)).all():
        if row.phase == "offseason" and row.status != "complete":
            row.status = "in_progress"
    from backend.sim.season_schedule import focus_new_season

    focus_new_season(db, state)


MAX_ADVANCE_STEPS = 5000
# Tournament bulk sim commits every round so huge pools (e.g. 256-team RR) stay alive.
MILESTONE_CHECKPOINT_EVERY_TOURNAMENT = 1
MILESTONE_CHECKPOINT_EVERY_DEFAULT = 8
BULK_SIM_WARN_MIN_EVENTS = 20
BULK_SIM_WARN_MIN_GAMES = 2000


def _finalize_bulk_advance(
    db: Session,
    state: CurrentSeasonState,
    steps_advanced: int,
    *,
    bulk_response: dict | None = None,
) -> None:
    """
    After a bulk run: flush, pause for review, and optionally store one summary
    SimulationResult for the whole bulk operation.

    Player season stats are updated incrementally during each game, so a full
    history rollup is reserved for explicit repair/migration tooling.
    """
    if steps_advanced <= 0:
        return
    refresh_deferred_bulk_storylines(db)
    db.flush()
    state.paused_for_review = True
    # Plain: Build one stored result from the bulk response — headline from highlights if present.
    if bulk_response is not None:
        last_event = bulk_response.get("last_event") or {}
        games_simulated = _count_games_in_event(last_event)
        highlights = last_event.get("highlights") if isinstance(last_event, dict) else None
        if not highlights and isinstance(last_event.get("details"), dict):
            highlights = last_event["details"].get("highlights")
        highlights = highlights or []
        headline = bulk_response.get("headline") or bulk_response.get("message") or "Bulk simulation complete."
        if highlights:
            headline = highlights[0].get("headline") or headline
        payload = {
            "event_type": "bulk_advance",
            "steps_advanced": bulk_response.get("steps_advanced", steps_advanced),
            "steps_requested": bulk_response.get("steps_requested"),
            "milestone": bulk_response.get("milestone"),
            "phase": state.current_phase,
            "phase_day": state.phase_day,
            **_result_clock(state),
            "message": bulk_response.get("message"),
            "headline": headline,
            "highlights": highlights,
            "last_event": last_event,
            "games_simulated": games_simulated,
        }
        _store_result(db, state.season, "bulk_advance", headline, payload)
    db.flush()


def _count_games_in_event(event: dict) -> int:
    """Best-effort count of games simulated inside an event payload (league or tournament)."""
    if not event:
        return 0
    if isinstance(event.get("games_simulated"), int):
        return event["games_simulated"]
    games = event.get("games")
    if isinstance(games, list):
        return len(games)
    details = event.get("details")
    if isinstance(details, dict):
        if isinstance(details.get("games"), int):
            return details["games"]
        if isinstance(details.get("games"), list):
            return len(details["games"])
    return 0


def advance_days(db: Session, days: int, rng: random.Random | None = None) -> dict:
    """
    Bulk-advance up to ``days`` calendar events (capped at MAX_ADVANCE_STEPS).

    Each step calls ``advance_next_event`` with bulk=True, then finalizes with
    one summary result and stat rollup.
    """
    if days < 1:
        raise ValueError("days must be at least 1.")

    state = _get_state(db)
    steps_advanced = 0
    last_payload: dict | None = None
    # Plain: Each iteration is one offseason/tournament/league event, not necessarily one calendar date.
    for _ in range(min(days, MAX_ADVANCE_STEPS)):
        last_payload = advance_next_event(db, rng=rng, bulk=True)
        steps_advanced += 1
        if is_offseason_confirm_checkpoint(last_payload):
            break

    state = _get_state(db)
    response = _batch_advance_response(
        state,
        steps_advanced=steps_advanced,
        steps_requested=days,
        message=f"Advanced {steps_advanced} calendar day{'s' if steps_advanced != 1 else ''}.",
        last_event=last_payload,
    )
    _finalize_bulk_advance(db, state, steps_advanced, bulk_response=response)
    return response


# =============================================================================
# MILESTONES
# =============================================================================


def _active_tournament_and_stage(db: Session, state: CurrentSeasonState) -> tuple[Tournament | None, TournamentStage | None]:
    """Return the current incomplete tournament and its active stage for milestone checks."""
    from backend.sim.season_schedule import current_schedule_row, tournaments_for_row

    row = current_schedule_row(db, state)
    if row is not None and row.kind in {"tournament", "family", "playoffs", "gac"}:
        pending = [item for item in tournaments_for_row(db, row) if item.status != "complete"]
        tournament = pending[0] if pending else None
    else:
        phase = _normalize_phase(state.current_phase)
        if phase == "gac":
            tournament = db.scalar(
                select(Tournament).where(
                    and_(
                        Tournament.season == state.season,
                        Tournament.phase == state.current_phase,
                        Tournament.status != "complete",
                    )
                )
            )
        else:
            tournament = _next_incomplete_tournament(db, state.season, state.current_phase)
    if tournament is None:
        return None, None
    stage = db.scalar(
        select(TournamentStage)
        .where(and_(TournamentStage.tournament_id == tournament.id, TournamentStage.status != "complete"))
        .order_by(TournamentStage.stage_number)
    )
    return tournament, stage


def _is_stage_complete(db: Session, stage_id: int) -> bool:
    """True if the tournament stage is missing or marked complete."""
    stage = db.get(TournamentStage, stage_id)
    return stage is None or stage.status == "complete"


def _is_tournament_complete(db: Session, tournament_id: int) -> bool:
    """True if the tournament is missing or marked complete."""
    tournament = db.get(Tournament, tournament_id)
    return tournament is None or tournament.status == "complete"


def _league_regular_game_counts(db: Session, season: int) -> tuple[int, int]:
    """Return (final_count, total_count) for regular-season games in a season."""
    total = int(
        db.scalar(
            select(func.count(Game.id)).where(and_(Game.season == season, Game.game_type == "regular"))
        )
        or 0
    )
    final = int(
        db.scalar(
            select(func.count(Game.id)).where(
                and_(Game.season == season, Game.game_type == "regular", Game.status == "final")
            )
        )
        or 0
    )
    return final, total


def _is_at_league_midseason(db: Session, state: CurrentSeasonState) -> bool:
    """
    Milestone predicate: at or past league midseason (half of games or half of phase days).
    """
    if _normalize_phase(state.current_phase) != "league":
        return False
    final, total = _league_regular_game_counts(db, state.season)
    if total == 0:
        mid_day = max(1, _league_phase_end_day(db, state.season) // 2)
        return state.phase_day >= mid_day
    return final >= max(1, total // 2)


def _is_at_league_season_end(db: Session, state: CurrentSeasonState) -> bool:
    """Milestone predicate: at or past the end of the league phase."""
    if _normalize_phase(state.current_phase) != "league":
        return False
    return _is_at_current_phase_end(db, state)


def _milestone_already_message(milestone: str, state: CurrentSeasonState) -> str:
    """User-facing message when a milestone advance was requested but already satisfied."""
    labels = {
        "midseason": "Already at or past league midseason.",
        "end_season": "Already at end of league season.",
        "next_round": "Current tournament round is already complete.",
        "end_stage": "Already at end of the current tournament stage.",
        "end_tournament": "Already at end of the current tournament.",
        "end_phase": f"Already at end of {state.current_phase.replace('_', ' ')} phase.",
        "end": f"Already at end of {state.current_phase.replace('_', ' ')} phase.",
    }
    return labels.get(milestone, f"Already at milestone ({milestone.replace('_', ' ')}).")


def _milestone_complete_message(milestone: str, state: CurrentSeasonState) -> str:
    """User-facing message after successfully advancing to a milestone."""
    labels = {
        "midseason": "Advanced to league midseason.",
        "end_season": "Advanced to end of league season.",
        "next_round": "Advanced to next tournament round.",
        "end_stage": "Advanced to end of current tournament stage.",
        "end_tournament": "Advanced to end of current tournament.",
        "end_phase": f"Advanced to end of {state.current_phase.replace('_', ' ')} phase.",
        "end": f"Advanced to end of {state.current_phase.replace('_', ' ')} phase.",
    }
    return labels.get(milestone, f"Advanced to {milestone.replace('_', ' ')}.")


def _is_at_next_round_complete(
    db: Session,
    state: CurrentSeasonState,
    stage_id: int,
    *,
    start_bracket_round: int | None = None,
    start_wave_index: int | None = None,
) -> bool:
    """
    Milestone predicate: the tournament round that was active at milestone start
    has finished (handles multi-elim waves vs single bracket round counters).
    """
    stage = db.get(TournamentStage, stage_id)
    if stage is None or stage.status == "complete":
        return True
    _, active_stage = _active_tournament_and_stage(db, state)
    if active_stage is None or active_stage.id != stage_id:
        return True
    # Wave/round counters can jump before remaining series games finish. The
    # starting round is done only when that wave/round has no playable games left.
    if not starting_tournament_round_complete(
        db,
        stage,
        start_bracket_round=start_bracket_round,
        start_wave_index=start_wave_index,
    ):
        return False
    if _is_multi_elim_format(stage.format, stage.config):
        current_wave = int((stage.config or {}).get("me_state", {}).get("current_wave_index", 0))
        if start_wave_index is not None and current_wave > start_wave_index:
            return True
        return is_stage_round_complete(db, stage)
    if start_bracket_round is not None and (stage.current_bracket_round or 1) > start_bracket_round:
        return True
    return is_stage_round_complete(db, stage)


def _estimate_pool_stage_remaining_work(db: Session, stage: TournamentStage) -> tuple[int, int]:
    """Return (remaining calendar events, estimated games) for an in-progress pool stage."""
    if stage.status == "complete":
        return 0, 0
    max_rounds = _pool_max_rounds(db, stage)
    current_round = stage.current_bracket_round or 1
    remaining_events = max(0, max_rounds - current_round + 1)
    games_per_round = 0
    for group in db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all():
        entry_count = int(
            db.scalar(
                select(func.count(TournamentEntry.id)).where(
                    and_(TournamentEntry.stage_id == stage.id, TournamentEntry.group_id == group.id, TournamentEntry.status == "active")
                )
            )
            or 0
        )
        games_per_round = max(games_per_round, max(0, entry_count // 2))
    return remaining_events, remaining_events * games_per_round


def _race_max_rounds(config: dict | None) -> int:
    """Worst-case Swiss Pool Race rounds: each team plays at most W+L-1 games."""
    config = config or {}
    wins = max(1, int(config.get("wins_to_advance", 4)))
    losses = max(1, int(config.get("losses_to_eliminate", 4)))
    return max(1, wins + losses - 1)


def _estimate_stage_remaining_work(db: Session, stage: TournamentStage) -> tuple[int, int]:
    """Best-effort remaining bulk work for the active tournament stage."""
    if stage.status == "complete":
        return 0, 0
    if stage.format in {"pool_play", "round_robin"}:
        return _estimate_pool_stage_remaining_work(db, stage)
    if stage.format == "swiss_pool_race":
        # Plain: race has no fixed config.rounds — estimate from W/L thresholds.
        max_rounds = _race_max_rounds(stage.config)
        current_round = stage.current_bracket_round or 1
        remaining_events = max(1, max_rounds - current_round + 1)
        active_count = int(
            db.scalar(
                select(func.count(TournamentEntry.id)).where(
                    and_(TournamentEntry.stage_id == stage.id, TournamentEntry.status == "active")
                )
            )
            or 0
        )
        entry_count = int(
            db.scalar(select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == stage.id))
            or 0
        )
        games_per_round = max(0, (active_count or entry_count) // 2)
        return remaining_events, remaining_events * games_per_round
    if stage.format == "swiss":
        config = stage.config or {}
        max_rounds = max(1, int(config.get("rounds", 1)))
        current_round = stage.current_bracket_round or 1
        remaining_events = max(0, max_rounds - current_round + 1)
        entry_count = int(
            db.scalar(select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == stage.id))
            or 0
        )
        games_per_round = max(0, entry_count // 2)
        return remaining_events, remaining_events * games_per_round
    # Bracket / series stages: one event per active round/wave until stage completes.
    return max(1, MAX_ADVANCE_STEPS // 10), 0


def _resolve_schedule_milestone_target(db: Session, milestone: str) -> SeasonSchedule:
    """Resolve a schedule:<id> or end_year milestone to a SeasonSchedule row."""
    from backend.sim.season_schedule import ensure_season_schedule

    state = _get_state(db)
    rows = ensure_season_schedule(db, int(state.season), bind=True)
    target: SeasonSchedule | None = None
    if milestone == "end_year":
        target = next(
            (row for row in reversed(rows) if row.kind != "offseason"),
            None,
        )
    elif milestone.startswith("schedule:"):
        try:
            target_id = int(milestone.split(":", 1)[1])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid calendar event milestone {milestone!r}.") from exc
        target = db.get(SeasonSchedule, target_id)
        if target is None or int(target.season) != int(state.season):
            raise ValueError("The selected calendar event is not in the current year.")

    if target is None:
        raise ValueError("The year has no scheduled event target.")

    current = db.get(SeasonSchedule, int(state.current_schedule_id)) if state.current_schedule_id is not None else None
    if (
        milestone.startswith("schedule:")
        and current is not None
        and int(target.schedule_index) <= int(current.schedule_index)
    ):
        raise ValueError("The selected calendar event is not a future event.")
    if target.status == "complete":
        raise ValueError("The selected calendar event is already complete.")
    return target


def _schedule_milestone_stop(db: Session, target_id: int) -> Callable[[Session], bool]:
    def target_reached(session: Session) -> bool:
        target = session.get(SeasonSchedule, target_id)
        if target is None:
            return True
        if target.status == "complete":
            return True
        state = session.get(CurrentSeasonState, 1)
        if state is None:
            return True
        if int(state.season) != int(target.season):
            return True
        if state.current_schedule_id == target.id:
            if target.kind == "league":
                return _is_at_league_season_end(session, state)
            return _is_at_current_phase_end(session, state)
        return False

    return target_reached


def estimate_milestone_bulk_work(db: Session, milestone: str) -> dict[str, Any]:
    """Estimate remaining bulk work and optional UI warning for a milestone advance."""
    milestone = milestone.strip().lower()
    state = _get_state(db)
    estimated_events = 0
    estimated_games = 0
    warning: str | None = None

    if milestone in {"end_stage", "end_tournament"}:
        from backend.wbl import FAMILY_KEY

        tournament, stage = _active_tournament_and_stage(db, state)
        if tournament is not None and (tournament.family_key or "") == FAMILY_KEY:
            estimated_events, estimated_games = _family_remaining_work(
                db, tournament.season, tournament.phase, FAMILY_KEY
            )
        elif milestone == "end_stage":
            if stage is not None and stage.status != "complete":
                estimated_events, estimated_games = _estimate_stage_remaining_work(db, stage)
        elif stage is not None:
            estimated_events, estimated_games = _estimate_stage_remaining_work(db, stage)
            estimated_events = max(estimated_events, MAX_ADVANCE_STEPS // 20)
    elif milestone == "next_round":
        # Best-of-N waves need one Next Event slate per remaining series game.
        estimated_events, estimated_games = 8, 0
    elif milestone in {"midseason", "end_season", "end_phase", "end"}:
        estimated_events = MAX_ADVANCE_STEPS // 4
    elif milestone == "end_year" or milestone.startswith("schedule:"):
        try:
            target = _resolve_schedule_milestone_target(db, milestone)
            state = _get_state(db)
            current = (
                db.get(SeasonSchedule, int(state.current_schedule_id))
                if state.current_schedule_id is not None
                else None
            )
            current_index = int(current.schedule_index) if current is not None else -1
            estimated_events = max(1, int(target.schedule_index) - current_index)
        except ValueError:
            estimated_events = 0

    if estimated_events >= BULK_SIM_WARN_MIN_EVENTS or estimated_games >= BULK_SIM_WARN_MIN_GAMES:
        games_label = f"~{estimated_games:,} games" if estimated_games else "many games"
        warning = (
            f"This bulk sim still has about {estimated_events} round(s) ({games_label}). "
            "It may run for a long time, but progress will be saved as it goes. Continue?"
        )

    return {
        "milestone": milestone,
        "estimated_events": estimated_events,
        "estimated_games": estimated_games,
        "warning": warning,
    }


def build_milestone_checkpoint_plan(db: Session, milestone: str) -> dict[str, Any]:
    """Build should_stop / limits for checkpointed background milestone jobs."""
    milestone = milestone.strip().lower()
    state = _get_state(db)
    start_season = state.season
    tournament_milestones = {"next_round", "end_stage", "end_tournament"}
    work = estimate_milestone_bulk_work(db, milestone)
    estimated_events = int(work.get("estimated_events") or 0)
    max_steps = min(MAX_ADVANCE_STEPS, max(estimated_events + 32, 64)) if estimated_events else MAX_ADVANCE_STEPS

    plan: dict[str, Any] = {
        "max_steps": max_steps,
        "should_stop": None,
        "repair_brackets": milestone in tournament_milestones,
        "checkpoint_every": (
            MILESTONE_CHECKPOINT_EVERY_TOURNAMENT
            if milestone in tournament_milestones | {"end_phase", "end"}
            else MILESTONE_CHECKPOINT_EVERY_DEFAULT
        ),
        "progress_total": estimated_events or max_steps,
        "warning": work.get("warning"),
    }

    if milestone == "end_year" or milestone.startswith("schedule:"):
        target = _resolve_schedule_milestone_target(db, milestone)
        plan["target_schedule_id"] = target.id
        plan["should_stop"] = _schedule_milestone_stop(db, target.id)
        plan["repair_brackets"] = target.kind in {"tournament", "family", "playoffs", "gac"}
        return plan

    if milestone == "midseason":

        def _stop_midseason(session: Session) -> bool:
            current = session.get(CurrentSeasonState, 1)
            if current is None or current.current_phase != "league":
                return True
            return _is_at_league_midseason(session, current)

        plan["should_stop"] = _stop_midseason
        return plan

    if milestone == "end_season":

        def _stop_end_season(session: Session) -> bool:
            current = session.get(CurrentSeasonState, 1)
            return current is None or current.current_phase != "league"

        plan["should_stop"] = _stop_end_season
        return plan

    if milestone == "next_round":
        phase = _normalize_phase(state.current_phase)
        if phase not in TOURNAMENT_CALENDAR_PHASES and phase not in {"gac", "event"}:
            raise ValueError("next_round milestone is only available during tournament calendar phases.")
        _, start_stage = _active_tournament_and_stage(db, state)
        if start_stage is None:
            plan["max_steps"] = 0
            plan["progress_total"] = 0

            def _already_done(session: Session) -> bool:  # noqa: ARG001
                return True

            plan["should_stop"] = _already_done
            return plan
        start_stage_id = start_stage.id
        start_bracket_round = start_stage.current_bracket_round or 1
        start_wave_index = int((start_stage.config or {}).get("me_state", {}).get("current_wave_index", 0))
        plan["bound_stage_id"] = start_stage_id
        plan["bound_bracket_round"] = start_bracket_round
        plan["bound_wave_index"] = start_wave_index

        def _round_done(session: Session) -> bool:
            current = session.get(CurrentSeasonState, 1)
            if current is None:
                return True
            return _is_at_next_round_complete(
                session,
                current,
                start_stage_id,
                start_bracket_round=start_bracket_round,
                start_wave_index=start_wave_index,
            )

        plan["should_stop"] = _round_done
        plan["progress_total"] = 1
        plan["max_steps"] = min(max_steps, 256)
        return plan

    if milestone == "end_stage":
        from backend.wbl import FAMILY_KEY

        start_tournament, start_stage = _active_tournament_and_stage(db, state)
        if start_stage is None:
            plan["max_steps"] = 0
            plan["progress_total"] = 0

            def _stage_already_done(session: Session) -> bool:  # noqa: ARG001
                return True

            plan["should_stop"] = _stage_already_done
            return plan
        if start_tournament is not None and (start_tournament.family_key or "") == FAMILY_KEY:
            family_key = start_tournament.family_key
            season = start_tournament.season
            phase = start_tournament.phase
            plan["bound_family_key"] = family_key
            plan["bound_tournament_id"] = start_tournament.id

            def _family_stage_done(session: Session) -> bool:
                return _family_tournaments_complete(session, season, phase, family_key)

            plan["should_stop"] = _family_stage_done
            return plan
        start_stage_id = start_stage.id
        plan["bound_stage_id"] = start_stage_id

        def _stage_done(session: Session) -> bool:
            return _is_stage_complete(session, start_stage_id)

        plan["should_stop"] = _stage_done
        return plan

    if milestone == "end_tournament":
        from backend.wbl import FAMILY_KEY

        start_tournament, _ = _active_tournament_and_stage(db, state)
        if start_tournament is None:
            plan["max_steps"] = 0
            plan["progress_total"] = 0

            def _tournament_already_done(session: Session) -> bool:  # noqa: ARG001
                return True

            plan["should_stop"] = _tournament_already_done
            return plan
        start_tournament_id = start_tournament.id
        plan["bound_tournament_id"] = start_tournament_id
        if (start_tournament.family_key or "") == FAMILY_KEY:
            family_key = start_tournament.family_key
            season = start_tournament.season
            phase = start_tournament.phase
            plan["bound_family_key"] = family_key

            def _family_tournament_done(session: Session) -> bool:
                return _family_tournaments_complete(session, season, phase, family_key)

            plan["should_stop"] = _family_tournament_done
            return plan

        def _tournament_done(session: Session) -> bool:
            return _is_tournament_complete(session, start_tournament_id)

        plan["should_stop"] = _tournament_done
        return plan

    if milestone == "end_phase":
        start_phase = state.current_phase
        plan["bound_phase"] = start_phase

        def _phase_done(session: Session) -> bool:
            current = session.get(CurrentSeasonState, 1)
            if current is None:
                return True
            return current.current_phase != start_phase or _is_at_current_phase_end(session, current)

        plan["should_stop"] = _phase_done
        plan["repair_brackets"] = _normalize_phase(start_phase) in TOURNAMENT_CALENDAR_PHASES or start_phase == "gac"
        return plan

    if milestone == "end":
        start_phase = state.current_phase
        plan["bound_phase"] = start_phase

        def _generic_end_done(session: Session) -> bool:
            current = session.get(CurrentSeasonState, 1)
            if current is None:
                return True
            return (
                current.season != start_season
                or current.current_phase != start_phase
                or _is_at_current_phase_end(session, current)
            )

        plan["should_stop"] = _generic_end_done
        plan["repair_brackets"] = _normalize_phase(start_phase) in TOURNAMENT_CALENDAR_PHASES or start_phase == "gac"
        return plan

    if milestone in {"halfway", "day_before_end"}:
        spans, total_days = _build_season_calendar_spans(db, start_season)
        target_global = _milestone_target_global(milestone, total_days)

        def _calendar_milestone_done(session: Session) -> bool:
            current = session.get(CurrentSeasonState, 1)
            if current is None or current.season != start_season:
                return True
            return _state_global_day(current, spans) >= target_global

        plan["should_stop"] = _calendar_milestone_done
        plan["repair_brackets"] = False
        return plan

    raise ValueError(f"Unsupported milestone {milestone!r}.")


def finish_checkpointed_milestone(
    db: Session,
    milestone: str,
    events: list[dict],
) -> dict:
    """
    Build the bulk milestone payload after checkpointed events already reached the target.

    Background jobs advance event-by-event until ``should_stop``. Calling
    ``advance_to_season_milestone`` afterward would recapture the *next*
    incomplete stage/round/tournament and keep simulating.
    """
    state = _get_state(db)
    message = (
        _milestone_already_message(milestone, state)
        if not events
        else _milestone_complete_message(milestone, state)
    )
    # Job callers only finish next_round after should_stop. The current wave is
    # the *next* round once the starting wave is done, so do not require the
    # new wave to be complete before using the success headline.
    if milestone == "next_round" and events:
        last_details = ((events[-1] or {}).get("details") or {})
        if last_details.get("stuck"):
            message = "Bracket could not advance further; entries or bracket state may need repair."
    response = _batch_advance_response(
        state,
        steps_advanced=len(events),
        milestone=milestone,
        message=message,
        last_event=events[-1] if events else None,
    )
    _finalize_bulk_advance(db, state, len(events), bulk_response=response)
    return response


def _advance_until_milestone(
    db: Session,
    milestone: str,
    *,
    is_complete: Callable[[Session, CurrentSeasonState], bool],
    rng: random.Random | None = None,
    start_season: int | None = None,
    start_phase: str | None = None,
    checkpoint_every: int | None = None,
    repair_brackets_on_checkpoint: bool = False,
) -> dict:
    """
    Generic bulk loop: call ``advance_next_event`` until ``is_complete(db, state)``
    or phase/season changes, step cap hit, or bracket reports stuck.

    ``is_complete`` is a callable ``(db, state) -> bool``.
    """
    state = _get_state(db)
    from backend.sim.season_schedule import prepare_advance

    prepare_advance(db, state)
    start_season = start_season if start_season is not None else state.season
    start_phase = start_phase if start_phase is not None else state.current_phase
    start_schedule_id = state.current_schedule_id

    if is_complete(db, state):
        return _batch_advance_response(
            state,
            steps_advanced=0,
            milestone=milestone,
            message=_milestone_already_message(milestone, state),
        )

    kwargs = large_slate_batch_kwargs(milestone)
    with large_slate_batch(db, **kwargs):
        steps_advanced = 0
        last_payload: dict | None = None
        # Plain: Stop if we leave the starting phase/season, hit the milestone, or bracket is stuck.
        while steps_advanced < MAX_ADVANCE_STEPS:
            state = _get_state(db)
            if state.season != start_season:
                break
            # next_round stays on the starting schedule row. Cup phase tokens can
            # normalize from intl_phase_i to event without the round being done.
            if milestone != "next_round" and state.current_phase != start_phase:
                break
            if state.current_schedule_id != start_schedule_id:
                break
            if is_complete(db, state):
                break
            last_payload = advance_next_event(db, rng=rng, bulk=True)
            steps_advanced += 1
            details = (last_payload or {}).get("details") or {}
            if details.get("stuck"):
                break
            if is_offseason_confirm_checkpoint(last_payload):
                break
            if checkpoint_every and steps_advanced % max(1, checkpoint_every) == 0:
                from backend.sim.commit import commit_simulation

                commit_simulation(db, repair_brackets=repair_brackets_on_checkpoint)

        state = _get_state(db)
        stuck = bool(((last_payload or {}).get("details") or {}).get("stuck"))
        reached = bool(is_complete(db, state))
        message = _milestone_complete_message(milestone, state)
        if stuck:
            message = "Bracket could not advance further; entries or bracket state may need repair."
        elif milestone == "next_round" and not reached:
            message = "Tournament round is still in progress."
        response = _batch_advance_response(
            state,
            steps_advanced=steps_advanced,
            milestone=milestone,
            message=message,
            last_event=last_payload,
        )
        _finalize_bulk_advance(db, state, steps_advanced, bulk_response=response)
        return response


def advance_to_season_milestone(
    db: Session,
    milestone: str,
    rng: random.Random | None = None,
    *,
    bound_stage_id: int | None = None,
    bound_tournament_id: int | None = None,
    bound_bracket_round: int | None = None,
    bound_wave_index: int | None = None,
    bound_phase: str | None = None,
) -> dict:
    """
    Bulk-advance until a named milestone is reached.

    Supported milestones include league midseason/end, tournament next_round/end_stage/
    end_tournament, phase end, calendar halfway/day_before_end, and generic ``end``.

    Optional ``bound_*`` ids keep a leftover job finish on the stage/round/tournament
    that was active when the checkpoint plan was built, instead of the next incomplete one.
    """
    milestone = milestone.strip().lower()
    supported = {
        "halfway",
        "day_before_end",
        "end",
        "midseason",
        "end_season",
        "next_round",
        "end_stage",
        "end_tournament",
        "end_phase",
    }
    if milestone == "end_year" or milestone.startswith("schedule:"):
        target = _resolve_schedule_milestone_target(db, milestone)
        return _advance_until_milestone(
            db,
            milestone,
            is_complete=_schedule_milestone_stop(db, target.id),
            rng=rng,
            start_season=start_season,
            start_phase=state.current_phase,
            checkpoint_every=(
                MILESTONE_CHECKPOINT_EVERY_TOURNAMENT
                if target.kind in {"tournament", "family", "playoffs", "gac"}
                else MILESTONE_CHECKPOINT_EVERY_DEFAULT
            ),
            repair_brackets_on_checkpoint=target.kind in {"tournament", "family", "playoffs", "gac"},
        )
    if milestone not in supported:
        raise ValueError(f"Unsupported milestone {milestone!r}.")

    state = _get_state(db)
    start_season = state.season

    # Plain: Each milestone branch picks a completion predicate or global-day target.
    if milestone == "midseason":
        if _normalize_phase(state.current_phase) != "league":
            raise ValueError("midseason milestone is only available during the league phase.")
        return _advance_until_milestone(
            db,
            milestone,
            is_complete=_is_at_league_midseason,
            rng=rng,
        )

    if milestone == "end_season":
        if _normalize_phase(state.current_phase) != "league":
            raise ValueError("end_season milestone is only available during the league phase.")
        return _advance_until_milestone(
            db,
            milestone,
            is_complete=_is_at_league_season_end,
            rng=rng,
        )

    if milestone == "next_round":
        phase = _normalize_phase(state.current_phase)
        if phase not in TOURNAMENT_CALENDAR_PHASES and phase not in {"gac", "event"}:
            raise ValueError("next_round milestone is only available during tournament calendar phases.")
        if bound_stage_id is not None:
            start_stage = db.get(TournamentStage, bound_stage_id)
        else:
            _, start_stage = _active_tournament_and_stage(db, state)
        if start_stage is None:
            return _batch_advance_response(
                state,
                steps_advanced=0,
                milestone=milestone,
                message=_milestone_already_message(milestone, state),
            )
        start_stage_id = start_stage.id
        start_bracket_round = (
            bound_bracket_round
            if bound_bracket_round is not None
            else (start_stage.current_bracket_round or 1)
        )
        start_wave_index = (
            bound_wave_index
            if bound_wave_index is not None
            else int((start_stage.config or {}).get("me_state", {}).get("current_wave_index", 0))
        )

        def _round_done(db: Session, current_state: CurrentSeasonState) -> bool:
            return _is_at_next_round_complete(
                db,
                current_state,
                start_stage_id,
                start_bracket_round=start_bracket_round,
                start_wave_index=start_wave_index,
            )

        return _advance_until_milestone(
            db,
            milestone,
            is_complete=_round_done,
            rng=rng,
            start_season=start_season,
            start_phase=state.current_phase,
            checkpoint_every=MILESTONE_CHECKPOINT_EVERY_TOURNAMENT,
            repair_brackets_on_checkpoint=True,
        )

    if milestone == "end_stage":
        from backend.wbl import FAMILY_KEY

        phase = _normalize_phase(state.current_phase)
        if phase not in TOURNAMENT_CALENDAR_PHASES and phase not in {"gac", "event"}:
            raise ValueError("end_stage milestone is only available during tournament calendar phases.")
        if bound_stage_id is not None:
            start_stage_id = bound_stage_id
            start_stage = db.get(TournamentStage, bound_stage_id)
        else:
            _, start_stage = _active_tournament_and_stage(db, state)
            start_stage_id = start_stage.id if start_stage is not None else None
        if start_stage is None or start_stage_id is None:
            return _batch_advance_response(
                state,
                steps_advanced=0,
                milestone=milestone,
                message=_milestone_already_message(milestone, state),
            )
        start_tournament = db.get(Tournament, start_stage.tournament_id)
        if start_tournament is not None and (start_tournament.family_key or "") == FAMILY_KEY:
            family_key = start_tournament.family_key
            season = start_tournament.season
            family_phase = start_tournament.phase

            def _family_stage_done(db: Session, current_state: CurrentSeasonState) -> bool:  # noqa: ARG001
                return _family_tournaments_complete(db, season, family_phase, family_key)

            return _advance_until_milestone(
                db,
                milestone,
                is_complete=_family_stage_done,
                rng=rng,
                checkpoint_every=MILESTONE_CHECKPOINT_EVERY_TOURNAMENT,
                repair_brackets_on_checkpoint=True,
            )

        def _stage_done(db: Session, current_state: CurrentSeasonState) -> bool:
            return _is_stage_complete(db, start_stage_id)

        return _advance_until_milestone(
            db,
            milestone,
            is_complete=_stage_done,
            rng=rng,
            checkpoint_every=MILESTONE_CHECKPOINT_EVERY_TOURNAMENT,
            repair_brackets_on_checkpoint=True,
        )

    if milestone == "end_tournament":
        from backend.wbl import FAMILY_KEY

        phase = _normalize_phase(state.current_phase)
        if phase not in TOURNAMENT_CALENDAR_PHASES and phase not in {"gac", "event"}:
            raise ValueError("end_tournament milestone is only available during tournament calendar phases.")
        if bound_tournament_id is not None:
            start_tournament = db.get(Tournament, bound_tournament_id)
        else:
            start_tournament, _ = _active_tournament_and_stage(db, state)
        if start_tournament is None:
            return _batch_advance_response(
                state,
                steps_advanced=0,
                milestone=milestone,
                message=_milestone_already_message(milestone, state),
            )
        start_tournament_id = start_tournament.id
        if (start_tournament.family_key or "") == FAMILY_KEY:
            family_key = start_tournament.family_key
            season = start_tournament.season
            family_phase = start_tournament.phase

            def _family_tournament_done(db: Session, current_state: CurrentSeasonState) -> bool:  # noqa: ARG001
                return _family_tournaments_complete(db, season, family_phase, family_key)

            return _advance_until_milestone(
                db,
                milestone,
                is_complete=_family_tournament_done,
                rng=rng,
                checkpoint_every=MILESTONE_CHECKPOINT_EVERY_TOURNAMENT,
                repair_brackets_on_checkpoint=True,
            )

        def _tournament_done(db: Session, current_state: CurrentSeasonState) -> bool:
            return _is_tournament_complete(db, start_tournament_id)

        return _advance_until_milestone(
            db,
            milestone,
            is_complete=_tournament_done,
            rng=rng,
            checkpoint_every=MILESTONE_CHECKPOINT_EVERY_TOURNAMENT,
            repair_brackets_on_checkpoint=True,
        )

    if milestone == "end_phase":
        start_phase = bound_phase or state.current_phase
        if state.current_phase != start_phase or _is_at_current_phase_end(db, state):
            return _batch_advance_response(
                state,
                steps_advanced=0,
                milestone=milestone,
                message=f"Already at end of {start_phase.replace('_', ' ')} phase.",
            )

        def _phase_done(db: Session, current_state: CurrentSeasonState) -> bool:
            return current_state.current_phase != start_phase or _is_at_current_phase_end(db, current_state)

        return _advance_until_milestone(
            db,
            milestone,
            is_complete=_phase_done,
            rng=rng,
            start_season=start_season,
            start_phase=start_phase,
            checkpoint_every=MILESTONE_CHECKPOINT_EVERY_TOURNAMENT,
            repair_brackets_on_checkpoint=(
                _normalize_phase(start_phase) in TOURNAMENT_CALENDAR_PHASES or start_phase == "gac"
            ),
        )

    if milestone == "end":
        start_phase = bound_phase or state.current_phase
        if state.current_phase != start_phase or _is_at_current_phase_end(db, state):
            return _batch_advance_response(
                state,
                steps_advanced=0,
                milestone=milestone,
                message=f"Already at end of {start_phase.replace('_', ' ')} phase.",
            )

        kwargs = large_slate_batch_kwargs("end")
        with large_slate_batch(db, **kwargs):
            steps_advanced = 0
            last_payload: dict | None = None
            while steps_advanced < MAX_ADVANCE_STEPS:
                state = _get_state(db)
                if state.season != start_season or state.current_phase != start_phase:
                    break
                if _is_at_current_phase_end(db, state):
                    break
                last_payload = advance_next_event(db, rng=rng, bulk=True)
                steps_advanced += 1
                if is_offseason_confirm_checkpoint(last_payload):
                    break

            state = _get_state(db)
            phase_label = start_phase.replace("_", " ")
            response = _batch_advance_response(
                state,
                steps_advanced=steps_advanced,
                milestone=milestone,
                message=f"Advanced to end of {phase_label} phase.",
                last_event=last_payload,
            )
            _finalize_bulk_advance(db, state, steps_advanced, bulk_response=response)
            return response

    spans, total_days = _build_season_calendar_spans(db, start_season)
    target_global = _milestone_target_global(milestone, total_days)
    current_global = _state_global_day(state, spans)
    if current_global >= target_global:
        return _batch_advance_response(
            state,
            steps_advanced=0,
            milestone=milestone,
            target_global_day=target_global,
            message=f"Already at or past milestone ({milestone.replace('_', ' ')}).",
        )

    steps_advanced = 0
    last_payload = None
    # Plain: Calendar milestones (halfway, day_before_end) compare global day index across all phases.
    while steps_advanced < MAX_ADVANCE_STEPS:
        state = _get_state(db)
        if state.season != start_season:
            break
        current_global = _state_global_day(state, spans)
        if current_global >= target_global:
            break
        last_payload = advance_next_event(db, rng=rng, bulk=True)
        steps_advanced += 1
        if is_offseason_confirm_checkpoint(last_payload):
            break

    milestone_label = {
        "halfway": "halfway through the season calendar",
        "day_before_end": "the day before the calendar ends",
    }[milestone]
    state = _get_state(db)
    response = _batch_advance_response(
        state,
        steps_advanced=steps_advanced,
        milestone=milestone,
        target_global_day=target_global,
        message=f"Advanced to {milestone_label}.",
        last_event=last_payload,
    )
    _finalize_bulk_advance(db, state, steps_advanced, bulk_response=response)
    return response


# =============================================================================
# HELPERS — batch responses, calendar spans, progress metrics
# =============================================================================


def _batch_advance_response(
    state: CurrentSeasonState,
    *,
    steps_advanced: int,
    message: str,
    steps_requested: int | None = None,
    milestone: str | None = None,
    target_global_day: int | None = None,
    last_event: dict | None = None,
) -> dict:
    """Build the standard JSON-shaped dict returned by bulk advance and milestone APIs."""
    payload = {
        "success": True,
        "steps_advanced": steps_advanced,
        "season": state.season,
        "phase": state.current_phase,
        "phase_day": state.phase_day,
        **_result_clock(state),
        "message": message,
        "headline": message,
    }
    if steps_requested is not None:
        payload["steps_requested"] = steps_requested
    if milestone is not None:
        payload["milestone"] = milestone
    if target_global_day is not None:
        payload["target_global_day"] = target_global_day
    if last_event is not None:
        summarized = _summarize_last_event(last_event)
        payload["last_event"] = summarized
        highlights = summarized.get("highlights") if isinstance(summarized, dict) else None
        if not highlights and isinstance(summarized.get("details"), dict):
            highlights = summarized["details"].get("highlights")
        if highlights:
            payload["highlights"] = highlights
            payload["headline"] = highlights[0].get("headline") or payload["headline"]
    return payload


def _summarize_last_event(event: dict) -> dict:
    """Strip full game lists from league day payloads; replace with games_simulated count."""
    if "games" not in event or not isinstance(event["games"], list):
        return event
    return {
        key: value
        for key, value in event.items()
        if key != "games"
    } | {"games_simulated": len(event["games"])}


def _build_season_calendar_spans(db: Session, season: int) -> tuple[list[dict], int]:
    """
    Compute per-phase day ranges and a contiguous global day index for the season.

    Returns (spans, total_global_days). League end day comes from the schedule;
    some postseason phases default to 31 days if calendar rows lack end_day.
    """
    rows = {
        row.phase: row
        for row in db.scalars(select(SeasonCalendar).where(SeasonCalendar.season == season)).all()
    }
    spans: list[dict] = []
    global_day = 0
    for phase in PHASE_SEQUENCE:
        row = rows.get(phase)
        start_day = row.start_day if row and row.start_day is not None else 1
        if phase == "league":
            end_day = compute_league_phase_end_day(db, season)
        elif row and row.end_day is not None:
            end_day = row.end_day
        elif phase in {"postseason_i", "postseason_ii", "gac"}:
            end_day = 31
        else:
            end_day = start_day
        phase_length = max(1, end_day - start_day + 1)
        spans.append(
            {
                "phase": phase,
                "start_day": start_day,
                "end_day": end_day,
                "global_start": global_day + 1,
                "global_end": global_day + phase_length,
            }
        )
        global_day += phase_length
    return spans, global_day


def _state_global_day(state: CurrentSeasonState, spans: list[dict]) -> int:
    """Map current phase + phase_day to a single 1-based index across the whole season calendar."""
    for span in spans:
        if span["phase"] == state.current_phase:
            return span["global_start"] + max(0, state.phase_day - span["start_day"])
    return spans[-1]["global_end"] + 1


def _phase_final_game_count(db: Session, season: int, phase: str) -> int:
    """Count finalized games attributable to a phase (league regular games or tournament games)."""
    if phase == "offseason":
        return 0
    if phase == "league":
        final, _total = _league_regular_game_counts(db, season)
        return final
    return int(
        db.scalar(
            select(func.count(Game.id))
            .select_from(Game)
            .join(TournamentGame, TournamentGame.game_id == Game.id)
            .join(TournamentStage, TournamentStage.id == TournamentGame.stage_id)
            .join(Tournament, Tournament.id == TournamentStage.tournament_id)
            .where(
                Game.season == season,
                Game.status == "final",
                Tournament.phase == phase,
            )
        )
        or 0
    )


def _season_final_game_count(db: Session, season: int) -> int:
    """SIM-339: cumulative finalized games for the season (header Game N live feed)."""
    return int(
        db.scalar(
            select(func.count(Game.id)).where(
                Game.season == season,
                Game.status == "final",
            )
        )
        or 0
    )


def _ensure_season_progress_day(state: CurrentSeasonState, *, global_day: int) -> int:
    """
    Resolve the user-facing Day counter.

    New seasons start at 0 in offseason. Mid-season saves that predate the column
    get a floor from calendar / global / phase day so the header is not Day 0.
    """
    phase = _normalize_phase(state.current_phase)
    if phase == "offseason":
        if int(getattr(state, "season_progress_day", 0) or 0) != 0:
            reset_season_progress(state)
        return 0

    progress = int(getattr(state, "season_progress_day", 0) or 0)
    if progress > 0:
        return progress

    calendar_day = day_of_year(state.current_date, state.season) or 0
    progress = max(int(calendar_day), int(global_day), int(state.phase_day or 1), 1)
    state.season_progress_day = progress
    return progress


def get_season_progress_metrics(db: Session, state: CurrentSeasonState) -> dict:
    """
    User-facing season progress for the header (SIM-339).

    ``day`` / ``display_day`` come from ``season_progress_day`` (monotonic across
    phases; resets in offseason; may exceed 365). ``game_number`` is season-wide
    finalized games so playoffs continue the live feed instead of Game 0.
    ``global_day`` stays phase-span based for milestone math.
    """
    spans, _total = _build_season_calendar_spans(db, state.season)
    phase = _normalize_phase(state.current_phase)
    global_day = _state_global_day(state, spans)
    day = _ensure_season_progress_day(state, global_day=global_day)
    game_number = 0 if phase == "offseason" else _season_final_game_count(db, state.season)
    return {
        "global_day": global_day,
        "day": day,
        "display_day": format_sim_clock(day, state.season),
        "game_number": game_number,
        "season_progress_day": day,
    }


def _milestone_target_global(milestone: str, total_days: int) -> int:
    """Convert calendar milestones (halfway, day_before_end, end) to a global day target."""
    if milestone == "halfway":
        return max(1, (total_days + 1) // 2)
    if milestone == "day_before_end":
        return max(1, total_days - 1)
    if milestone == "end":
        return total_days
    raise ValueError(f"Unsupported milestone {milestone!r}.")
