"""
================================================================================
FILE GUIDE — tournament_engine.py
================================================================================

This module is the main driver for simulating one *stage* of a tournament.
A tournament can have several stages (e.g. pool play, then knockout bracket).
Each stage has a format (pool_play, swiss, single_elim, double_elim, etc.)
and its own config in TournamentStage.config.

HOW STAGE SIMULATION WORKS (high level)
---------------------------------------
1. initialize_stage(stage)
   Sets up groups, entries, and/or the first bracket round without playing games.

2. simulate_* functions (pool / swiss / bracket)
   Each call simulates *one round* (or one multi-elim "wave") of games, then
   either advances to the next round or marks the stage complete.

3. When a stage completes
   - Champion is recorded on TournamentEntry rows.
   - _advance_stage_entries copies qualifying teams into the next stage
     according to TournamentAdvancementRule rows (top N per pool, rank N,
     series winner, etc.).
   - _finalize_tournament_if_needed marks the whole tournament complete when
     every stage is done and syncs QualifierSpot rows for downstream events.

POOL / ROUND-ROBIN STAGES
-------------------------
Teams are split into groups (pools). Each pool plays a round-robin schedule
using the circle method (_pool_round_pairings). Standings use resolve_group_standings.
When all rounds finish, advancement rules pick who moves on.

SWISS STAGES
------------
Similar grouping, but pairings each round are based on current standings and
avoid rematches when possible (_swiss_pair_entries). Fixed number of rounds
from config; then advancement like pools.

BRACKET STAGES (single / double / triple elim, best-of-series)
--------------------------------------------------------------
- single_elim: one loss and you're out; may include play-in games for non-power-of-2
  field sizes (play_in_byes).
- double_elim / triple_elim: delegated to multi_elim_sim; losers bracket waves.
- Games are keyed by bracket_slot (e.g. R1-M3) with optional multi-game series
  tracked in stage.config["series_wins"].
- simulate_bracket_round plays pending games, updates wins/eliminations, then
  schedules the next round or declares a champion.

QUALIFIERS & ASSEMBLY
---------------------
assemble_tournament_from_qualifiers and resolve_qualifier_spots fill tournament
entries from QualifierSpot rows (league champions, prior tournament winners,
WBC/World Cup special cases, etc.) before any stage sim runs. SIM-51 awards
berths in source-event order, skipping clubs that already hold a berth to the
same target edition; leftover ties become Stage 0 qualifying games only if
the destination field is still short at start.

REPAIR UTILITIES
----------------
repair_stuck_bracket_stages, repair_pending_tournament_pool_games, and related
helpers fix bad DB state from legacy bugs without changing normal sim logic.

PUBLIC ENTRY POINTS (typical call order)
----------------------------------------
initialize_stage → simulate_pool_stage | simulate_swiss_round | simulate_bracket_round
(repeated until stage.status == "complete")
================================================================================
"""

from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from datetime import date, timedelta

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.creation import purge_games
from backend.game_venue import stamp_game_venue
from backend.models import (
    QualifierSpot,
    Game,
    Team,
    TeamSeasonHistory,
    Tournament,
    TournamentAdvancementRule,
    TournamentEntry,
    TournamentGame,
    TournamentGroup,
    TournamentStage,
)
from backend.team_records import apply_team_records, build_team_record_lookup
from backend.nation_ratings import (
    apply_official_elo_snapshot,
    copy_official_elo_snapshot,
    rating_for_team,
    rating_lookup_at_event_start,
)
from backend.sim.multi_elim_sim import initialize_multi_elim_stage, simulate_multi_elim_wave
from backend.sim.multi_elim_bracket import bracket_size_for
from backend.sim.tournament_entries import assemble_tournament_entries
from backend.sim.engine import simulate_game, simulate_games_batch
from backend.sim.group_tiebreakers import resolve_group_standings
from backend.sim.bracket_seeding import (
    apply_initial_seeds_to_stage_entries,
    assign_bracket_seeds_from_advances,
    order_teams_for_reseed,
    parse_bracket_seeding_config,
    record_pool_groups_in_config,
    record_pool_ranks_in_config,
)
from backend.sim.playoff_bracket import (
    bracket_slot_sort_key,
    cross_group_play_in_pairings,
    play_in_first_round_pairings,
    play_in_quarterfinal_pairings,
    division_aware_bracket_pairings,
    divisional_pairing_mode,
    fixed_tree_bracket_pairings,
    locked_bracket_pairings,
    standard_bracket_pairings,
)
from backend.sim.series_home import home_team_id_for_series_game
from backend.sim.tiebreakers import select_teams_with_tiebreakers, sort_teams_by_record


# =============================================================================
# FORMAT CONSTANTS & SMALL HELPERS
# =============================================================================

_POOL_STAGE_FORMATS = frozenset({"pool_play", "round_robin"})
_SWISS_STAGE_FORMATS = frozenset({"swiss"})
_SWISS_POOL_RACE_FORMATS = frozenset({"swiss_pool_race"})
_GROUP_STAGE_FORMATS = _POOL_STAGE_FORMATS | _SWISS_STAGE_FORMATS | _SWISS_POOL_RACE_FORMATS
_BRACKET_FORMATS = frozenset({"single_elim", "double_elim", "triple_elim"})
_ALL_ELIM_FORMATS = _BRACKET_FORMATS
# Targets that need unique advancing seeds (incl. parallel best-of series playoffs).
_SEEDABLE_ADVANCE_FORMATS = _BRACKET_FORMATS | _GROUP_STAGE_FORMATS | frozenset(
    {"best_of_series"}
)

_WBC_TOURNAMENT_NAME = "World Baseball Classic"
_WORLD_CUP_TOURNAMENT_NAMES = frozenset({"World National Cup", "World Cup"})


def _elimination_loss_limit(stage_format: str) -> int | None:
    """Return how many losses eliminate a team in multi-elim formats, or None."""
    if stage_format == "single_elim":
        return 1
    if stage_format == "double_elim":
        return 2
    if stage_format == "triple_elim":
        return 3
    return None


def _is_multi_elim_format(stage_format: str, config: dict | None = None) -> bool:
    """True when the stage uses multi-elim wave/slot bracket logic.

    Independent single-elim (``independent_bracket_count`` > 1) rides the same
    fixed-tree / ``me_slots`` path as DE/TE. Classic SE (count ≤ 1) does not.
    """
    if stage_format in {"double_elim", "triple_elim"}:
        return True
    if stage_format == "single_elim":
        return int((config or {}).get("independent_bracket_count") or 0) > 1
    return False


def _ensure_play_in_byes(config: dict, entry_count: int) -> int:
    """Infer and store play-in bye count when bracket size exceeds team count."""
    authored_count = int(config.get("team_count") or 0)
    # Prefer live entries when authoring team_count is stale (e.g. Create Tournament
    # left team_count=1 while two standings qualifiers assembled).
    effective = entry_count if entry_count > 0 else authored_count
    if effective <= 0:
        return 0
    if authored_count > 0 and entry_count > authored_count:
        config["team_count"] = entry_count

    play_in_byes = int(config.get("play_in_byes") or 0)
    # Plain: bracket_size_for rounds up to next power of 2; extra slots become byes.
    inferred = max(0, bracket_size_for(effective) - effective)
    if play_in_byes > 0:
        non_bye = effective - play_in_byes
        # Impossible / empty play-in fields (bye >= field, or fewer than 2 play-in teams).
        if play_in_byes >= effective or non_bye < 2 or bracket_size_for(effective) == effective:
            config.pop("play_in_byes", None)
            play_in_byes = 0
        elif inferred > 0 and play_in_byes != inferred:
            # Authored bye counts that disagree with power-of-2 padding overcount
            # rounds (WWF 82 with byes≥48 → phantom round 8 / Semifinals-as-final).
            config["play_in_byes"] = inferred
            return inferred
        else:
            return play_in_byes

    if inferred > 0:
        config["play_in_byes"] = inferred
    return inferred


def _single_elim_total_rounds(config: dict | None, *, entry_count: int | None = None) -> int:
    """Count elimination rounds needed for this single-elim field (including play-in)."""
    config = config or {}
    play_in_byes = int(config.get("play_in_byes") or 0)
    resolved_count = entry_count if entry_count is not None else int(config.get("team_count") or 0)
    if play_in_byes > 0 and resolved_count > play_in_byes:
        # Plain: play-in halves the non-bye teams; then log2 gives remaining rounds.
        teams_after_play_in = play_in_byes + max(0, (resolved_count - play_in_byes) // 2)
        return 1 + math.ceil(math.log2(max(2, teams_after_play_in)))
    return math.ceil(math.log2(max(2, resolved_count)))


def _repair_single_elim_play_in_round_one(db: Session, stage: TournamentStage) -> bool:
    """Rebuild round 1 when play-in created too many R1-M slots; returns True if fixed."""
    if stage.format != "single_elim" or stage.status == "complete":
        return False
    if (stage.current_bracket_round or 1) != 1:
        return False
    config = stage.config or {}
    # Plain: byes derive from the full round-1 field. Counting only *active*
    # entries misfires mid-round (a decided series eliminates its loser, the
    # shrunken count infers phantom byes, and a healthy bracket gets deleted).
    entry_count = db.scalar(
        select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == stage.id)
    ) or 0
    play_in_byes = _ensure_play_in_byes(config, entry_count)
    if play_in_byes <= 0:
        return False
    # Plain: only (total - byes) / 2 teams play in round 1; extra slots mean bad state.
    expected_matchups = max(1, (entry_count - play_in_byes) // 2)
    series_wins = config.get("series_wins") or {}
    round_one_slots = [slot for slot in series_wins if slot.startswith("R1-M")]
    if len(round_one_slots) <= expected_matchups:
        return False

    tournament_games = db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()
    purge_games(db, {tournament_game.game_id for tournament_game in tournament_games})
    for key in ("series_wins", "slot_meta"):
        config.pop(key, None)
    stage.current_bracket_round = 1
    _save_stage_config(stage, config)
    _initialize_bracket_round(db, stage, 1)
    db.flush()
    return True


# =============================================================================
# PUBLIC STAGE INITIALIZATION & SIMULATION
# =============================================================================

def initialize_stage(db: Session, stage_id: int) -> TournamentStage:
    """Prepare a tournament stage for simulation (groups, entries, or bracket R1)."""
    stage = db.get(TournamentStage, stage_id)
    if stage is None:
        raise ValueError(f"Stage {stage_id} not found.")
    tournament = db.get(Tournament, stage.tournament_id)
    if tournament is not None:
        assemble_tournament_entries(db, tournament)
    if stage.format in _POOL_STAGE_FORMATS:
        _initialize_pool_stage(db, stage)
    elif stage.format in _SWISS_STAGE_FORMATS | _SWISS_POOL_RACE_FORMATS:
        _ensure_swiss_groups(db, stage)
    elif stage.format in _BRACKET_FORMATS:
        _clear_unbacked_runtime_series_state(db, stage)
        if _is_multi_elim_format(stage.format, stage.config):
            initialize_multi_elim_stage(db, stage)
        else:
            _initialize_bracket_round(db, stage, 1)
    elif stage.format == "best_of_series":
        _clear_unbacked_runtime_series_state(db, stage)
        _initialize_series_round(db, stage, 1)
    stage.status = "in_progress"
    db.flush()
    return stage


def simulate_pool_stage(db: Session, stage_id: int, *, write_logs: bool = True) -> dict:
    """Simulate one pool-play round; complete stage and advance teams when done."""
    stage = db.get(TournamentStage, stage_id)
    if stage is None:
        raise ValueError(f"Stage {stage_id} not found.")
    if stage.status == "pending":
        initialize_stage(db, stage_id)
        stage = db.get(TournamentStage, stage_id)
        if stage is None:
            raise ValueError(f"Stage {stage_id} not found.")

    # SIM-349: reclaim pool games wrongly stored as bracket (group_id null).
    repair_orphaned_pool_games(db, stage)

    entry_count = db.scalar(
        select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == stage.id)
    ) or 0
    # Plain: upstream stages may not have advanced yet — never ghost-complete an empty pool.
    if entry_count == 0:
        return {
            "stage_id": stage.id,
            "format": stage.format,
            "round": stage.current_bracket_round or 1,
            "games": 0,
            "status": stage.status,
            "round_complete": False,
            "waiting_for_entries": True,
        }

    # SIM-314: a large unplayed round-robin (a 6-game round inside a conference
    # table, or the whole 132-game Big XII slate) is one simulate_games_batch.
    # One snapshot, then the existing worker pool. The 8-game floor stays put;
    # small rounds still play one at a time.
    if db.info.get("batch_pool_slate") and _unplayed_pool_game_count(db, stage) >= _parallel_slate_floor():
        return _simulate_remaining_pool_slate(db, stage, write_logs=write_logs)

    max_rounds = _pool_max_rounds(db, stage)
    current_round = stage.current_bracket_round or 1
    # If the round pointer jumped ahead while earlier rounds are still scheduled
    # (seen on Big XII XIII: current_bracket_round=27 with rounds 1–27 unplayed),
    # rewind so Next Event plays one round instead of dumping the whole slate via
    # _play_all_pending_pool_games when current_round >= max_rounds.
    earliest_incomplete = _earliest_incomplete_pool_round(db, stage)
    if earliest_incomplete is not None and earliest_incomplete < current_round:
        current_round = earliest_incomplete
        stage.current_bracket_round = current_round
    current_games = db.scalars(
        select(TournamentGame).where(
            and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == current_round)
        )
    ).all()
    if not current_games:
        _initialize_pool_round(db, stage, current_round)
        current_games = db.scalars(
            select(TournamentGame).where(
                and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == current_round)
            )
        ).all()

    games_to_play = _pending_round_games(db, current_games)
    from backend.sim.engine import build_sim_cache_for_games

    pending_game_ids = [tg.game_id for tg in games_to_play]
    pending_games = list(db.scalars(select(Game).where(Game.id.in_(pending_game_ids))).all()) if pending_game_ids else []
    day_cache = build_sim_cache_for_games(db, pending_games)
    if pending_games:
        simulate_games_batch(db, pending_games, write_logs=write_logs, flush=False, cache=day_cache)
    if games_to_play:
        db.flush()

    remaining = _pending_round_games(db, current_games)
    if remaining:
        return {
            "stage_id": stage.id,
            "format": stage.format,
            "round": current_round,
            "games": len(games_to_play),
            "status": stage.status,
            "round_complete": False,
        }

    if current_round >= max_rounds:
        # Only sweep same-stage leftovers after every round has been walked.
        # Never collapse unplayed earlier rounds into one interactive advance.
        leftover_earliest = _earliest_incomplete_pool_round(db, stage)
        if leftover_earliest is not None and leftover_earliest < current_round:
            stage.current_bracket_round = leftover_earliest
        else:
            _play_all_pending_pool_games(db, stage, write_logs=write_logs)
            stage.status = "complete"
            _advance_stage_entries(db, stage)
            _finalize_tournament_if_needed(db, stage)
    else:
        stage.current_bracket_round = current_round + 1

    db.flush()
    return {
        "stage_id": stage.id,
        "format": stage.format,
        "round": current_round,
        "games": len(games_to_play),
        "status": stage.status,
        "round_complete": current_round >= max_rounds and stage.status == "complete",
    }


def _parallel_slate_floor() -> int:
    """Existing auto-parallel threshold. SIM-314 does not lower this."""
    from backend.sim.parallel_day import _MIN_GAMES_FOR_PARALLEL

    return _MIN_GAMES_FOR_PARALLEL


def _unplayed_pool_game_count(db: Session, stage: TournamentStage) -> int:
    """Count games still to play if every remaining round-robin round is scheduled.

    Circle-method pairings do not need earlier scores, so future rounds can be
    counted before their rows exist.
    """
    games_per_pair = max(1, int((stage.config or {}).get("games_per_pair", 1)))
    max_rounds = _pool_max_rounds(db, stage)
    scheduled_rounds = set(
        db.scalars(
            select(TournamentGame.round_number)
            .join(Game, Game.id == TournamentGame.game_id)
            .where(
                TournamentGame.stage_id == stage.id,
                Game.game_type == "tournament",
            )
            .distinct()
        ).all()
    )
    pending_rows = list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all())
    pending = len(_pending_round_games(db, pending_rows))
    groups = list(db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all())
    entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
    per_round = 0
    for group in groups:
        active = sum(1 for entry in entries if entry.group_id == group.id and entry.status == "active")
        per_round += max(0, active // 2) * games_per_pair
    future_rounds = [round_number for round_number in range(1, max_rounds + 1) if round_number not in scheduled_rounds]
    return pending + len(future_rounds) * per_round


def _simulate_remaining_pool_slate(db: Session, stage: TournamentStage, *, write_logs: bool) -> dict:
    """Play every remaining pool/round-robin game in one simulate_games_batch.

    Workers share one database snapshot, so games in the slate do not see each
    other's scores or pitcher usage. Round-robin pairings are fixed first;
    standings and advancement run after the slate. RNG streams differ from
    simming one 6-game round at a time because each game draws a worker seed
    from the slate instead of a fresh per-round sequence.
    """
    max_rounds = _pool_max_rounds(db, stage)
    current_round = stage.current_bracket_round or 1
    for round_number in range(1, max_rounds + 1):
        _initialize_pool_round(db, stage, round_number)

    all_rows = list(
        db.scalars(
            select(TournamentGame)
            .where(TournamentGame.stage_id == stage.id)
            .order_by(TournamentGame.round_number, TournamentGame.id)
        ).all()
    )
    games_to_play = _pending_round_games(db, all_rows)
    from backend.sim.engine import build_sim_cache_for_games

    pending_ids = [row.game_id for row in games_to_play]
    pending_games = (
        list(db.scalars(select(Game).where(Game.id.in_(pending_ids))).all()) if pending_ids else []
    )
    by_id = {game.id: game for game in pending_games}
    ordered = [by_id[game_id] for game_id in pending_ids if game_id in by_id]
    day_cache = build_sim_cache_for_games(db, ordered)
    if ordered:
        simulate_games_batch(db, ordered, write_logs=write_logs, flush=False, cache=day_cache)
        db.flush()

    still_pending = _pending_round_games(
        db,
        list(db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()),
    )
    if still_pending:
        return {
            "stage_id": stage.id,
            "format": stage.format,
            "round": current_round,
            "games": len(ordered),
            "status": stage.status,
            "round_complete": False,
            "batched_slate": True,
        }

    regulation_count = db.scalar(
        select(func.count(TournamentGame.id))
        .join(Game, Game.id == TournamentGame.game_id)
        .where(
            TournamentGame.stage_id == stage.id,
            Game.game_type == "tournament",
        )
    ) or 0
    if regulation_count == 0:
        return {
            "stage_id": stage.id,
            "format": stage.format,
            "round": current_round,
            "games": 0,
            "status": stage.status,
            "round_complete": False,
            "batched_slate": True,
            "waiting_for_schedule": True,
        }

    stage.current_bracket_round = max_rounds
    stage.status = "complete"
    _advance_stage_entries(db, stage)
    _finalize_tournament_if_needed(db, stage)
    db.flush()
    return {
        "stage_id": stage.id,
        "format": stage.format,
        "round": max_rounds,
        "games": len(ordered),
        "status": stage.status,
        "round_complete": True,
        "batched_slate": True,
    }


def simulate_swiss_round(db: Session, stage_id: int, *, write_logs: bool = True) -> dict:
    """Simulate one Swiss round; complete stage and advance teams when rounds exhausted."""
    stage = db.get(TournamentStage, stage_id)
    if stage is None:
        raise ValueError(f"Stage {stage_id} not found.")
    if stage.status == "pending":
        initialize_stage(db, stage_id)
        stage = db.get(TournamentStage, stage_id)
        if stage is None:
            raise ValueError(f"Stage {stage_id} not found.")

    config = stage.config or {}
    max_rounds = max(1, int(config.get("rounds", 1)))
    current_round = stage.current_bracket_round or 1
    current_games = db.scalars(
        select(TournamentGame).where(
            and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == current_round)
        )
    ).all()
    if not current_games:
        _initialize_swiss_round(db, stage, current_round)
        current_games = db.scalars(
            select(TournamentGame).where(
                and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == current_round)
            )
        ).all()

    games_to_play = _pending_round_games(db, current_games)
    from backend.sim.engine import build_sim_cache_for_games

    pending_game_ids = [tg.game_id for tg in games_to_play]
    pending_games = list(db.scalars(select(Game).where(Game.id.in_(pending_game_ids))).all()) if pending_game_ids else []
    day_cache = build_sim_cache_for_games(db, pending_games)
    if pending_games:
        simulate_games_batch(db, pending_games, write_logs=write_logs, flush=False, cache=day_cache)
    if games_to_play:
        db.flush()

    remaining = _pending_round_games(db, current_games)
    if remaining:
        return {
            "stage_id": stage.id,
            "format": stage.format,
            "round": current_round,
            "games": len(games_to_play),
            "status": stage.status,
            "round_complete": False,
        }

    if current_round >= max_rounds:
        stage.status = "complete"
        _advance_stage_entries(db, stage)
        _finalize_tournament_if_needed(db, stage)
    else:
        stage.current_bracket_round = current_round + 1

    db.flush()
    return {
        "stage_id": stage.id,
        "format": stage.format,
        "round": current_round,
        "games": len(games_to_play),
        "status": stage.status,
        "round_complete": current_round >= max_rounds,
    }


def simulate_swiss_pool_race_round(db: Session, stage_id: int, *, write_logs: bool = True) -> dict:
    """Simulate one Swiss Pool Race round; complete when every team hits W wins or L losses."""
    stage = db.get(TournamentStage, stage_id)
    if stage is None:
        raise ValueError(f"Stage {stage_id} not found.")
    if stage.status == "pending":
        initialize_stage(db, stage_id)
        stage = db.get(TournamentStage, stage_id)
        if stage is None:
            raise ValueError(f"Stage {stage_id} not found.")
    _assign_ungrouped_entries_to_groups(db, stage)

    config = stage.config or {}
    wins_to_advance = max(1, int(config.get("wins_to_advance", 4)))
    losses_to_eliminate = max(1, int(config.get("losses_to_eliminate", 4)))

    entry_count = db.scalar(
        select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == stage.id)
    ) or 0
    if entry_count == 0:
        return {
            "stage_id": stage.id,
            "format": stage.format,
            "round": stage.current_bracket_round or 1,
            "games": 0,
            "status": stage.status,
            "round_complete": False,
            "waiting_for_entries": True,
        }

    stage_entries = list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    )
    records = _update_race_entry_statuses(
        db, stage, stage_entries, wins_to_advance, losses_to_eliminate
    )
    db.flush()

    if _race_stage_complete(stage_entries, records, wins_to_advance, losses_to_eliminate):
        if stage.status != "complete":
            stage.status = "complete"
            _advance_stage_entries(db, stage)
            _finalize_tournament_if_needed(db, stage)
        qualified = sum(1 for entry in stage_entries if entry.status == "advanced")
        eliminated = sum(1 for entry in stage_entries if entry.status == "eliminated")
        db.flush()
        return {
            "stage_id": stage.id,
            "format": stage.format,
            "round": stage.current_bracket_round or 1,
            "games": 0,
            "status": stage.status,
            "round_complete": True,
            "qualified": qualified,
            "eliminated": eliminated,
        }

    current_round = stage.current_bracket_round or 1
    _purge_stale_race_round_games(db, stage, current_round)
    current_games = _active_race_round_games(
        db,
        stage,
        db.scalars(
            select(TournamentGame).where(
                and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == current_round)
            )
        ).all(),
    )
    if not current_games:
        _initialize_swiss_pool_race_round(db, stage, current_round)
        current_games = _active_race_round_games(
            db,
            stage,
            db.scalars(
                select(TournamentGame).where(
                    and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == current_round)
                )
            ).all(),
        )
        if not current_games:
            stage_entries = list(
                db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
            )
            active_entries = [entry for entry in stage_entries if entry.status == "active"]
            round_has_games = bool(
                db.scalar(
                    select(TournamentGame.id).where(
                        and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == current_round)
                    )
                )
            )
            if not round_has_games and len(active_entries) >= 2:
                _force_race_pair_for_actives(db, stage, current_round, active_entries)
                current_games = _active_race_round_games(
                    db,
                    stage,
                    db.scalars(
                        select(TournamentGame).where(
                            and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == current_round)
                        )
                    ).all(),
                )
            records = _race_records_for_entries(db, stage.id, stage_entries)
            if not current_games and _resolve_stuck_race_actives(
                stage_entries,
                records,
                wins_to_advance,
                losses_to_eliminate,
            ):
                db.flush()
                stage_entries = list(
                    db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
                )
                records = _race_records_for_entries(db, stage.id, stage_entries)
                if _race_stage_complete(stage_entries, records, wins_to_advance, losses_to_eliminate):
                    stage.status = "complete"
                    _advance_stage_entries(db, stage)
                    _finalize_tournament_if_needed(db, stage)
                    qualified = sum(1 for entry in stage_entries if entry.status == "advanced")
                    eliminated = sum(1 for entry in stage_entries if entry.status == "eliminated")
                    db.flush()
                    return {
                        "stage_id": stage.id,
                        "format": stage.format,
                        "round": current_round,
                        "games": 0,
                        "status": stage.status,
                        "round_complete": True,
                        "qualified": qualified,
                        "eliminated": eliminated,
                    }
                # Plain: statuses healed (e.g. premature advanced cleared) — retry same round.
                db.flush()
                return {
                    "stage_id": stage.id,
                    "format": stage.format,
                    "round": current_round,
                    "games": 0,
                    "status": stage.status,
                    "round_complete": False,
                    "qualified": sum(1 for entry in stage_entries if entry.status == "advanced"),
                    "eliminated": sum(1 for entry in stage_entries if entry.status == "eliminated"),
                }
            if not current_games and len(active_entries) >= 2:
                # Plain: still have a field to play but pairing produced nothing — surface stuck.
                db.flush()
                return {
                    "stage_id": stage.id,
                    "format": stage.format,
                    "round": current_round,
                    "games": 0,
                    "status": stage.status,
                    "round_complete": False,
                    "stuck": True,
                    "qualified": sum(1 for entry in stage_entries if entry.status == "advanced"),
                    "eliminated": sum(1 for entry in stage_entries if entry.status == "eliminated"),
                }

    games_to_play = _pending_round_games(db, current_games)
    from backend.sim.engine import build_sim_cache_for_games

    pending_game_ids = [tg.game_id for tg in games_to_play]
    pending_games = list(db.scalars(select(Game).where(Game.id.in_(pending_game_ids))).all()) if pending_game_ids else []
    day_cache = build_sim_cache_for_games(db, pending_games)
    if pending_games:
        simulate_games_batch(db, pending_games, write_logs=write_logs, flush=False, cache=day_cache)
    if games_to_play:
        db.flush()

    remaining = _pending_round_games(db, current_games)
    if not remaining:
        # Plain: re-check the full round in case a just-flushed game was missing from current_games.
        round_games = db.scalars(
            select(TournamentGame).where(
                and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == current_round)
            )
        ).all()
        remaining = _pending_round_games(db, _active_race_round_games(db, stage, round_games))
    if remaining:
        return {
            "stage_id": stage.id,
            "format": stage.format,
            "round": current_round,
            "games": len(games_to_play),
            "status": stage.status,
            "round_complete": False,
        }

    stage_entries = list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    )
    records = _update_race_entry_statuses(
        db, stage, stage_entries, wins_to_advance, losses_to_eliminate
    )
    _resolve_stuck_race_actives(stage_entries, records, wins_to_advance, losses_to_eliminate)
    records = _race_records_for_entries(db, stage.id, stage_entries)
    db.flush()

    qualified = sum(1 for entry in stage_entries if entry.status == "advanced")
    eliminated = sum(1 for entry in stage_entries if entry.status == "eliminated")
    if _race_stage_complete(stage_entries, records, wins_to_advance, losses_to_eliminate):
        stage.status = "complete"
        _advance_stage_entries(db, stage)
        _finalize_tournament_if_needed(db, stage)
        round_complete = True
    else:
        stage.current_bracket_round = current_round + 1
        round_complete = True

    db.flush()
    return {
        "stage_id": stage.id,
        "format": stage.format,
        "round": current_round,
        "games": len(games_to_play),
        "status": stage.status,
        "round_complete": round_complete,
        "qualified": qualified,
        "eliminated": eliminated,
    }


def simulate_bracket_round(db: Session, stage_id: int, *, write_logs: bool = True) -> dict:
    """Simulate one bracket round (or multi-elim wave); advance or crown champion."""
    stage = db.get(TournamentStage, stage_id)
    if stage is None:
        raise ValueError(f"Stage {stage_id} not found.")
    # SIM-349: never schedule pool/swiss stages as bracket (group_id null orphans).
    if stage.format in _POOL_STAGE_FORMATS:
        return simulate_pool_stage(db, stage_id, write_logs=write_logs)
    if stage.format in _SWISS_POOL_RACE_FORMATS:
        return simulate_swiss_pool_race_round(db, stage_id, write_logs=write_logs)
    if stage.format in _SWISS_STAGE_FORMATS:
        return simulate_swiss_round(db, stage_id, write_logs=write_logs)
    if stage.status == "pending":
        initialize_stage(db, stage_id)
        stage = db.get(TournamentStage, stage_id)
        if stage is None:
            raise ValueError(f"Stage {stage_id} not found.")
    elif stage.format == "single_elim" and not _is_multi_elim_format(stage.format, stage.config):
        _repair_single_elim_play_in_round_one(db, stage)

    # SIM-408: never ghost-complete an empty bracket (e.g. Final Four before
    # Group Stage advancement lands). Pool stages already wait for entries.
    # Mid-session saves may still be empty until we heal from a complete prior stage.
    entry_count = db.scalar(
        select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == stage.id)
    ) or 0
    if entry_count < 2 and stage.format in (_BRACKET_FORMATS | frozenset({"best_of_series"})):
        if heal_waiting_bracket_stage(db, stage):
            db.refresh(stage)
            entry_count = db.scalar(
                select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == stage.id)
            ) or 0
        if entry_count < 2:
            return {
                "stage_id": stage.id,
                "format": stage.format,
                "round": stage.current_bracket_round or 1,
                "games": 0,
                "status": stage.status,
                "round_complete": False,
                "waiting_for_entries": True,
            }

    if _is_multi_elim_format(stage.format, stage.config):
        payload = simulate_multi_elim_wave(db, stage, write_logs=write_logs)
        db.refresh(stage)
        if stage.status == "complete":
            state = (stage.config or {}).get("me_state", {}) or {}
            champion_ids = {
                int(value)
                for value in (state.get("champion_team_ids") or [])
                if value is not None
            }
            single = state.get("champion_team_id")
            if single is not None:
                champion_ids.add(int(single))
            for champion_id in champion_ids:
                _mark_stage_champion(db, stage, db.get(Team, champion_id))
            _finalize_bracket_stage_entries(db, stage)
            _advance_stage_entries(db, stage)
            _finalize_tournament_if_needed(db, stage)
        db.flush()
        return payload

    current_round = stage.current_bracket_round or 1
    current_games = db.scalars(
        select(TournamentGame).where(and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == current_round))
    ).all()
    if not current_games:
        if stage.format == "best_of_series":
            _initialize_series_round(db, stage, current_round)
        else:
            _initialize_bracket_round(db, stage, current_round)
        current_games = db.scalars(
            select(TournamentGame).where(and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == current_round))
        ).all()

    games_to_play = _pending_round_games(db, current_games)
    if not games_to_play and current_games and stage.format in _BRACKET_FORMATS:
        if not _bracket_round_complete(db, stage, current_round):
            # Plain: all games final but series not decided — schedule the next game in each slot.
            _initialize_bracket_round(db, stage, current_round)
            current_games = db.scalars(
                select(TournamentGame).where(and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == current_round))
            ).all()
            games_to_play = _pending_round_games(db, current_games)
    if not games_to_play and current_games and stage.format == "best_of_series":
        if not _best_of_series_complete(stage.config or {}):
            # Plain: series still open after finals — schedule the next game in each S{n} slot.
            _initialize_series_round(db, stage, current_round)
            current_games = db.scalars(
                select(TournamentGame).where(and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == current_round))
            ).all()
            games_to_play = _pending_round_games(db, current_games)

    from backend.sim.engine import build_sim_cache_for_games

    pending_game_ids = [tg.game_id for tg in games_to_play]
    pending_games = list(db.scalars(select(Game).where(Game.id.in_(pending_game_ids))).all()) if pending_game_ids else []
    day_cache = build_sim_cache_for_games(db, pending_games)
    if pending_games:
        simulate_games_batch(db, pending_games, write_logs=write_logs, flush=False, cache=day_cache)
    if games_to_play:
        db.flush()

    if stage.format == "best_of_series":
        winners = _process_round_results(db, stage, games_to_play)
        if not winners and _best_of_series_complete(stage.config or {}):
            # Plain: clinched via prior games / repair with no new game this call.
            winners = _collect_best_of_series_winners(db, stage)
        if not _best_of_series_complete(stage.config or {}):
            _initialize_series_round(db, stage, current_round)
            db.flush()
            return {
                "stage_id": stage.id,
                "round": current_round,
                "games": len(games_to_play),
                "status": stage.status,
                "round_complete": False,
            }
    else:
        _process_round_results(db, stage, games_to_play)
        if stage.format in _BRACKET_FORMATS and not _bracket_round_complete(db, stage, current_round):
            # Plain: mid-round exit — some matchups still need another game in the same round number.
            _initialize_bracket_round(db, stage, current_round)
            db.flush()
            return {
                "stage_id": stage.id,
                "round": current_round,
                "games": len(games_to_play),
                "status": stage.status,
                "round_complete": False,
            }
        winners = _teams_advancing_from_round(db, stage, current_round) if stage.format in _BRACKET_FORMATS else []

    config = stage.config or {}
    advance_after_round = int(config.get("advance_after_round") or 0)
    if (
        stage.format == "single_elim"
        and advance_after_round > 0
        and current_round >= advance_after_round
        and len(winners) > 1
    ):
        winner_ids = {team.id for team in winners}
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        for entry in entries:
            if entry.team_id in winner_ids:
                # Plain: play-in winners move on to a later stage — not eliminated.
                entry.status = "advanced"
            elif entry.status == "active":
                entry.status = "eliminated"
        stage.status = "complete"
        _advance_stage_entries(db, stage)
        _finalize_tournament_if_needed(db, stage)
    elif stage.format == "single_elim" and len(winners) == 1:
        entry_count = db.scalar(
            select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == stage.id)
        ) or int((stage.config or {}).get("team_count") or 0)
        total_rounds = _single_elim_total_rounds(stage.config or {}, entry_count=entry_count)
        if current_round < total_rounds:
            stage.current_bracket_round = current_round + 1
            _initialize_bracket_round(db, stage, stage.current_bracket_round, winners)
        else:
            # Plain: one winner left and we've played all expected rounds — stage over.
            stage.status = "complete"
            _mark_stage_champion(db, stage, winners[0])
            _finalize_bracket_stage_entries(db, stage)
            _advance_stage_entries(db, stage)
            _finalize_tournament_if_needed(db, stage)
    elif stage.format == "best_of_series" and _best_of_series_complete(stage.config or {}):
        # Parallel series playoffs (e.g. WC 3rd-place groups): complete once every
        # S-slot is decided — do not require a single overall winner, and do not
        # start a bogus "next round" with the series winners.
        _ensure_best_of_series_groups(db, stage)
        series_winners = _collect_best_of_series_winners(db, stage)
        stage.status = "complete"
        if len(series_winners) == 1:
            _mark_stage_champion(db, stage, series_winners[0])
            _finalize_bracket_stage_entries(db, stage)
        else:
            # Keep entries selectable by group standings for top_n / rank_n rules.
            for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)):
                if entry.status == "champion":
                    continue
                entry.status = "active"
        _advance_stage_entries(db, stage)
        _finalize_tournament_if_needed(db, stage)
    elif stage.format == "best_of_series":
        # Series still open — schedule the next game(s) in the same round.
        _initialize_series_round(db, stage, current_round)
    elif len(winners) <= 1:
        stage.status = "complete"
        _mark_stage_champion(db, stage, winners[0] if winners else None)
        _finalize_bracket_stage_entries(db, stage)
        _advance_stage_entries(db, stage)
        _finalize_tournament_if_needed(db, stage)
    else:
        stage.current_bracket_round = current_round + 1
        if stage.format == "best_of_series":
            _initialize_series_round(db, stage, stage.current_bracket_round, winners)
        else:
            _initialize_bracket_round(db, stage, stage.current_bracket_round, winners)
    db.flush()
    return {
        "stage_id": stage.id,
        "round": current_round,
        "games": len(games_to_play),
        "status": stage.status,
        "round_complete": True,
    }


# =============================================================================
# TOURNAMENT ASSEMBLY & QUALIFIER SPOTS
# =============================================================================

def assemble_tournament_from_qualifiers(db: Session, tournament: Tournament) -> Tournament:
    """Populate tournament entries from downstream qualifier spots. Does not create the tournament."""
    stages = list(
        db.scalars(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament.id)
            .order_by(TournamentStage.stage_number)
        ).all()
    )
    from backend.sim.berth_backfill import is_qualifying_tiebreaker_stage

    main_stage = next((stage for stage in stages if not is_qualifying_tiebreaker_stage(stage)), None)
    if main_stage is None:
        return tournament

    entries = db.scalars(select(TournamentEntry).where(TournamentEntry.tournament_id == tournament.id)).all()
    if entries:
        return tournament

    from backend.qualifier_targets import spots_targeting_tournament
    from backend.sim.berth_backfill import assemble_qualifying_field

    spots = spots_targeting_tournament(db, tournament)
    if not spots:
        return tournament

    return assemble_qualifying_field(db, tournament, spots, main_stage)


def assemble_gac_tournament(db: Session, season: int) -> Tournament | None:
    """Legacy entry point: only assembles when a club GAC tournament already exists in the DB."""
    tournament = db.scalar(
        select(Tournament).where(and_(Tournament.season == season, Tournament.type == "gac"))
    )
    if tournament is None:
        return None
    return assemble_tournament_from_qualifiers(db, tournament)


def resolve_qualifier_spots(db: Session, spots: list[QualifierSpot]) -> list[Team]:
    """Resolve inbound berths in chronological order, skipping already-berthed teams."""
    from backend.sim.berth_backfill import resolve_berths_chronologically

    return resolve_berths_chronologically(db, spots, persist=True).teams


_AUTO_SYNC_QUALIFIER_TYPES = frozenset(
    {
        "tournament_winner",
        "tournament_runner_up",
        "tournament_top_n",
        "defending_champion",
        "league_at_large",
        "league_runner_up",
        "league_champion",
        "league_top_n",
        "league_playoff",
    }
)


def sync_qualifier_spots_for_source_tournament(db: Session, tournament_id: int) -> bool:
    """Persist auto-resolved teams onto berth rows when a source tournament finishes.

    Walks the whole destination field in chronological order so a club that
    already clinched an earlier berth is skipped and the next finisher is used.
    """
    spots = list(
        db.scalars(select(QualifierSpot).where(QualifierSpot.source_tournament_id == tournament_id)).all()
    )
    if not spots:
        return False
    from backend.sim.berth_backfill import resolve_berths_chronologically, sibling_spots_for

    changed = False
    seen_keys: set[frozenset[int]] = set()
    for spot in spots:
        siblings = sibling_spots_for(db, spot)
        key = frozenset(row.id for row in siblings if row.id is not None)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        before = [(row.id, row.assigned_team_id, row.fill_state, row.status) for row in siblings]
        resolve_berths_chronologically(db, siblings, persist=True)
        after = [(row.id, row.assigned_team_id, row.fill_state, row.status) for row in siblings]
        if before != after:
            changed = True
    if changed:
        db.flush()
    return changed


def display_team_for_qualifier_spot(db: Session, spot: QualifierSpot) -> Team | None:
    """Return the team to show in UI for a berth (assigned or auto-resolved preview)."""
    if (spot.qualifier_type or "") == "user_assigned" and spot.assigned_team_id:
        return db.get(Team, spot.assigned_team_id)
    from backend.sim.berth_backfill import preview_team_for_spot

    preview = preview_team_for_spot(db, spot)
    if preview is not None:
        return preview
    if spot.assigned_team_id:
        return db.get(Team, spot.assigned_team_id)
    if spot.qualifier_type not in _AUTO_SYNC_QUALIFIER_TYPES:
        return None
    return _compute_qualifier_spot_team(db, spot, rng=random.Random(spot.id or 0))


def _league_table_teams_for_season(db: Session, *, league_id: int, season: int) -> list[Team]:
    """Load a league's full table for a season (not a single division).

    Prefers archived TeamSeasonHistory when present so completed seasons keep the
    final league-wide standings even after Team.wins was reset for a new year.
    Falls back to games / current roster membership for in-progress seasons.
    """
    history_rows = list(
        db.scalars(
            select(TeamSeasonHistory).where(
                and_(
                    TeamSeasonHistory.league_id == league_id,
                    TeamSeasonHistory.season == season,
                )
            )
        ).all()
    )
    if history_rows and any(row.wins or row.losses for row in history_rows):
        team_ids = [row.team_id for row in history_rows]
        teams = list(db.scalars(select(Team).where(Team.id.in_(team_ids))).all())
        apply_team_records(teams, {row.team_id: (row.wins, row.losses) for row in history_rows})
        return teams

    teams = list(db.scalars(select(Team).where(Team.league_id == league_id)).all())
    if not teams:
        return []
    apply_team_records(
        teams,
        build_team_record_lookup(
            db,
            season=season,
            league_id=league_id,
            team_ids={team.id for team in teams},
        ),
    )
    return teams


def _resolve_league_table_berth(
    db: Session,
    *,
    league_id: int,
    season: int,
    exclude_team_id: int | None,
    rng: random.Random,
) -> Team | None:
    """Pick the top team from the full league table, optionally skipping one club."""
    league_teams = _league_table_teams_for_season(db, league_id=league_id, season=season)
    if exclude_team_id is not None:
        league_teams = [team for team in league_teams if team.id != exclude_team_id]
    if not league_teams:
        return None
    # Plain: wait until the league table has real results before previewing a berth.
    if not any(team.wins or team.losses for team in league_teams):
        return None
    # Plain: no new tiebreaker games here — GAC berths follow the settled league table.
    selected = select_teams_with_tiebreakers(
        db,
        league_teams,
        1,
        season=season,
        prefer_team_ids=set(),
        rng=rng,
        mode="table_champion",
        league_id=league_id,
        use_tiebreaker_games=False,
    )
    return selected[0] if selected else None


def _compute_qualifier_spot_team(db: Session, spot: QualifierSpot, *, rng: random.Random) -> Team | None:
    """Resolve who should occupy a berth from its rule, ignoring any saved assignment."""
    from backend.qualifier_targets import inferred_source_league_id

    qualifier_type = spot.qualifier_type or ""
    if qualifier_type == "defending_champion":
        return _resolve_defending_champion_spot(db, spot)

    stage_number = getattr(spot, "source_stage_number", None)
    if qualifier_type == "tournament_winner" and spot.source_tournament_id:
        if stage_number:
            from backend.tournament_champions import stage_champion_team

            return stage_champion_team(db, spot.source_tournament_id, int(stage_number))
        return _tournament_champion_team(db, spot.source_tournament_id)

    if qualifier_type == "league_playoff":
        from backend.sim.berth_backfill import _league_playoff_finisher_bands

        bands = _league_playoff_finisher_bands(db, spot)
        if not bands or not bands[0][1]:
            return None
        return bands[0][1][0]

    league_id = inferred_source_league_id(db, spot)

    if qualifier_type in {"league_at_large", "league_runner_up"}:
        # Missing league id must not fall through to the playoff champion.
        if not league_id:
            return None
        champion_id = None
        if spot.source_tournament_id:
            champion_entry = db.scalar(
                select(TournamentEntry).where(
                    and_(
                        TournamentEntry.tournament_id == spot.source_tournament_id,
                        TournamentEntry.status == "champion",
                    )
                )
            )
            if champion_entry is not None:
                champion_id = champion_entry.team_id

        # Plain: league at-large uses the entire league table, never a single division.
        table_champion = _resolve_league_table_berth(
            db,
            league_id=league_id,
            season=spot.target_season,
            exclude_team_id=None,
            rng=rng,
        )
        if table_champion is None:
            return None
        if table_champion.id == champion_id:
            return _resolve_league_table_berth(
                db,
                league_id=league_id,
                season=spot.target_season,
                exclude_team_id=champion_id,
                rng=rng,
            )
        return table_champion

    if league_id and qualifier_type == "league_champion":
        return _resolve_league_table_berth(
            db,
            league_id=league_id,
            season=spot.target_season,
            exclude_team_id=None,
            rng=rng,
        )

    if spot.source_tournament_id and qualifier_type in {"tournament_runner_up", "tournament_top_n"}:
        if stage_number and qualifier_type == "tournament_runner_up":
            from backend.tournament_champions import stage_runner_up_team

            return stage_runner_up_team(db, spot.source_tournament_id, int(stage_number))
        if stage_number and qualifier_type == "tournament_top_n":
            from backend.tournament_champions import stage_champion_team

            return stage_champion_team(db, spot.source_tournament_id, int(stage_number))
        return _tournament_runner_up_team(db, spot.source_tournament_id)

    if league_id:
        return _resolve_league_table_berth(
            db,
            league_id=league_id,
            season=spot.target_season,
            exclude_team_id=None,
            rng=rng,
        )

    if spot.source_tournament_id:
        return _tournament_champion_team(db, spot.source_tournament_id)

    return None


def _resolve_single_qualifier_spot(db: Session, spot: QualifierSpot, *, rng: random.Random) -> Team | None:
    """Pick one team for a single QualifierSpot based on its qualifier_type and sources."""
    if spot.assigned_team_id:
        return db.get(Team, spot.assigned_team_id)
    return _compute_qualifier_spot_team(db, spot, rng=rng)


def repair_league_at_large_qualifier_spots(db: Session) -> bool:
    """Recompute league at-large / runner-up berths from the full league table.

    Older saves could lock in the wrong club when Team.wins still reflected a
    partial season or a single division's ordering. Recurrence clones also
    dropped source_league_id; fill it from the source playoff before resolving.
    """
    from backend.qualifier_targets import inferred_source_league_id

    spots = list(
        db.scalars(
            select(QualifierSpot).where(
                QualifierSpot.qualifier_type.in_(("league_at_large", "league_runner_up"))
            )
        ).all()
    )
    changed = False
    for spot in spots:
        if spot.source_league_id is None:
            inferred = inferred_source_league_id(db, spot)
            if inferred is not None:
                spot.source_league_id = inferred
                changed = True
        if spot.source_league_id is None:
            continue
        if spot.source_tournament_id is not None:
            if _tournament_champion_team(db, spot.source_tournament_id) is None:
                continue
        team = _compute_qualifier_spot_team(db, spot, rng=random.Random(spot.id or 0))
        if team is None:
            continue
        if spot.assigned_team_id != team.id or spot.status != "confirmed":
            spot.assigned_team_id = team.id
            spot.status = "confirmed"
            spot.fill_state = "in"
            changed = True
    if changed:
        db.flush()
    return changed


# =============================================================================
# QUALIFIER RESOLUTION HELPERS (WBC / WORLD CUP / TOURNAMENT RESULTS)
# =============================================================================

def _tournament_champion_team(db: Session, tournament_id: int | None) -> Team | None:
    """Load the team marked champion in a finished tournament, if any."""
    from backend.tournament_champions import tournament_champion_team

    return tournament_champion_team(db, tournament_id)


def _tournament_runner_up_team(db: Session, tournament_id: int | None) -> Team | None:
    """Find runner-up from the final-stage championship game / pool table (SIM-446).

    Prefer the tournament's last real stage (highest stage_number), then the
    champion entry's stage. Pool finals use standings #2. Never fall back to the
    global lowest-seed eliminated entry — that mislabels early-stage exits
    (e.g. Euro stage-2 Poland) as 2nd when a later final-four stage exists.
    """
    if tournament_id is None:
        return None

    from backend.tournament_champions import (
        is_pool_like_stage,
        ordered_pool_stage_entries,
        tournament_champion_entry,
        tournament_final_stage,
    )

    champion_entry = tournament_champion_entry(db, tournament_id)
    if champion_entry is None or champion_entry.team_id is None:
        return None
    champion_id = int(champion_entry.team_id)

    final = tournament_final_stage(db, tournament_id)
    # SIM-446: pool/swiss finals always use table #2 — also when the tournament is
    # complete but the stage status was left stale (Big XII / Euro Final Pool).
    pool_ready = False
    if final is not None and is_pool_like_stage(final):
        if final.status == "complete":
            pool_ready = True
        else:
            tournament = db.get(Tournament, tournament_id)
            pool_ready = tournament is not None and tournament.status in {"complete", "final"}
    if pool_ready and final is not None:
        for entry in ordered_pool_stage_entries(db, final):
            if entry.team_id is not None and int(entry.team_id) != champion_id:
                return db.get(Team, entry.team_id)
        return None

    stages = [
        stage
        for stage in db.scalars(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament_id)
            .order_by(TournamentStage.stage_number.desc())
        ).all()
        if stage.stage_number != 0
    ]
    stage_ids: list[int] = []
    if stages:
        stage_ids.append(int(stages[0].id))
    if champion_entry.stage_id is not None and int(champion_entry.stage_id) not in stage_ids:
        stage_ids.append(int(champion_entry.stage_id))

    for stage_id in stage_ids:
        max_round = db.scalar(
            select(func.max(TournamentGame.round_number)).where(TournamentGame.stage_id == stage_id)
        )
        if max_round is None:
            continue
        final_games = db.scalars(
            select(TournamentGame).where(
                and_(
                    TournamentGame.stage_id == stage_id,
                    TournamentGame.round_number == max_round,
                )
            )
        ).all()
        for tournament_game in final_games:
            game = db.get(Game, tournament_game.game_id)
            if game is None or game.status != "final":
                continue
            if game.home_team_id == champion_id:
                return db.get(Team, game.away_team_id)
            if game.away_team_id == champion_id:
                return db.get(Team, game.home_team_id)

    # Fallback: eliminated entry on the final stage only (not whole tournament).
    if stages:
        runner_up_entry = db.scalar(
            select(TournamentEntry)
            .where(
                and_(
                    TournamentEntry.stage_id == stages[0].id,
                    TournamentEntry.status == "eliminated",
                    TournamentEntry.team_id.is_not(None),
                    TournamentEntry.team_id != champion_id,
                )
            )
            .order_by(TournamentEntry.seed.asc())
        )
        if runner_up_entry is not None:
            return db.get(Team, runner_up_entry.team_id)
    return None


def _is_wbc_qualifier_spot(db: Session, spot: QualifierSpot) -> bool:
    """True when this berth targets the World Baseball Classic tournament."""
    if spot.target_tournament_id is None:
        return False
    target = db.get(Tournament, spot.target_tournament_id)
    return target is not None and target.name == _WBC_TOURNAMENT_NAME


def _is_world_cup_source_tournament(db: Session, tournament_id: int | None) -> bool:
    """True when the source tournament is World Cup / World National Cup."""
    if tournament_id is None:
        return False
    source = db.get(Tournament, tournament_id)
    return source is not None and source.name in _WORLD_CUP_TOURNAMENT_NAMES


def _find_world_cup_tournament(db: Session, season: int) -> Tournament | None:
    """Look up the World Cup tournament row for a season (either naming variant)."""
    for name in _WORLD_CUP_TOURNAMENT_NAMES:
        tournament = db.scalar(
            select(Tournament).where(and_(Tournament.season == season, Tournament.name == name))
        )
        if tournament is not None:
            return tournament
    return None


def _find_prior_wbc_champion_team(db: Session, season: int) -> Team | None:
    """Return last season's WBC winner for defending-champion qualifier logic."""
    prior_wbc = db.scalar(
        select(Tournament)
        .where(and_(Tournament.name == _WBC_TOURNAMENT_NAME, Tournament.season == season - 1))
        .order_by(Tournament.id.desc())
    )
    if prior_wbc is None:
        return None
    return _tournament_champion_team(db, prior_wbc.id)


def _resolve_defending_champion_spot(db: Session, spot: QualifierSpot) -> Team | None:
    """Resolve defending champion: prior WBC winner, else World Cup runner-up."""
    defending_team = _find_prior_wbc_champion_team(db, spot.target_season)
    if defending_team is not None:
        return defending_team

    candidates: list[Tournament] = []
    if spot.source_tournament_id is not None:
        source = db.get(Tournament, spot.source_tournament_id)
        if source is not None and source.name in _WORLD_CUP_TOURNAMENT_NAMES:
            candidates.append(source)
    found = _find_world_cup_tournament(db, spot.target_season)
    if found is not None and all(found.id != candidate.id for candidate in candidates):
        candidates.append(found)
    for tournament in candidates:
        runner_up = _tournament_runner_up_team(db, tournament.id)
        if runner_up is not None:
            return runner_up
    return None


def resolve_gac_qualifiers(db: Session, season: int) -> list[Team]:
    """Resolve all spots targeting the club championship in postseason_ii (or legacy gac phase)."""
    tournament = db.scalar(
        select(Tournament).where(
            and_(
                Tournament.season == season,
                Tournament.type == "gac",
            )
        )
    )
    if tournament is None:
        return []
    from backend.qualifier_targets import spots_targeting_tournament

    spots = spots_targeting_tournament(db, tournament)
    return resolve_qualifier_spots(db, spots)


# =============================================================================
# POOL & SWISS GROUP SETUP
# =============================================================================

def _keep_groups_enabled(config: dict | None) -> bool:
    """True when the commissioner opted into sticky pool/Swiss pots."""
    return bool((config or {}).get("keep_groups"))


def _pinned_team_ids_from_groups_config(groups_config: list[dict]) -> dict[int, str]:
    """Map authored team_id → group name from config.groups[].team_ids."""
    pinned: dict[int, str] = {}
    for group_spec in groups_config:
        name = group_spec.get("name")
        if not name:
            continue
        for raw_id in group_spec.get("team_ids") or []:
            try:
                pinned[int(raw_id)] = name
            except (TypeError, ValueError):
                continue
    return pinned


def _stage_has_completed_group_game(db: Session, stage: TournamentStage) -> bool:
    """True once any group game in this stage has a final result — freeze pots."""
    tournament_games = db.scalars(
        select(TournamentGame).where(
            and_(TournamentGame.stage_id == stage.id, TournamentGame.group_id.is_not(None))
        )
    ).all()
    for tournament_game in tournament_games:
        game = db.get(Game, tournament_game.game_id)
        if game is not None and game.status == "final":
            return True
    return False


def _deal_entries_into_groups(
    entries: list[TournamentEntry],
    ordered_groups: list[TournamentGroup],
    *,
    shuffle: bool,
    rng: random.Random | None = None,
) -> None:
    """Assign entries round-robin across named groups; shuffle first when rerandomizing."""
    if not entries or not ordered_groups:
        return
    if len(ordered_groups) == 1:
        for entry in entries:
            entry.group_id = ordered_groups[0].id
        return
    ordered = list(entries)
    if shuffle:
        (rng or random.Random()).shuffle(ordered)
    else:
        ordered.sort(key=lambda row: (row.seed or 999, row.id))
    for index, entry in enumerate(ordered):
        entry.group_id = ordered_groups[index % len(ordered_groups)].id


def _assign_ungrouped_entries_to_groups(db: Session, stage: TournamentStage) -> bool:
    """Put group_id=None race/pool entries onto the stage's group(s) so pairing can run."""
    entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
    ungrouped = [entry for entry in entries if entry.group_id is None]
    if not ungrouped:
        return False
    groups = list(
        db.scalars(
            select(TournamentGroup).where(TournamentGroup.stage_id == stage.id).order_by(TournamentGroup.id)
        ).all()
    )
    if not groups:
        specs = (stage.config or {}).get("groups") or []
        name = (specs[0].get("name") if specs else None) or "Group A"
        group = TournamentGroup(stage_id=stage.id, name=str(name))
        db.add(group)
        db.flush()
        groups = [group]
    _deal_entries_into_groups(ungrouped, groups, shuffle=False)
    db.flush()
    return True


def repair_orphaned_pool_games(db: Session, stage: TournamentStage) -> int:
    """Attach pool-stage TournamentGames that were scheduled as bracket (group_id null).

    GAC calendar used to always call simulate_bracket_round, which creates
    group_id=None rows even on pool_play / Stage 0 qualifying. Standings only
    count games with the matching group_id, so pool tables looked empty (SIM-349).
    Returns how many games were reassigned. Does not simulate games (safe on GET).
    """
    if stage.format not in _GROUP_STAGE_FORMATS:
        return 0
    entries = list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    )
    team_to_group = {
        entry.team_id: entry.group_id
        for entry in entries
        if entry.team_id is not None and entry.group_id is not None
    }
    if not team_to_group:
        return 0
    orphans = list(
        db.scalars(
            select(TournamentGame).where(
                and_(TournamentGame.stage_id == stage.id, TournamentGame.group_id.is_(None))
            )
        ).all()
    )
    repaired = 0
    for tournament_game in orphans:
        home_group = team_to_group.get(tournament_game.home_team_id)
        away_group = team_to_group.get(tournament_game.away_team_id)
        if home_group is None or home_group != away_group:
            continue
        tournament_game.group_id = home_group
        tournament_game.bracket_slot = None
        repaired += 1
    if repaired:
        db.flush()
    return repaired


def repair_unfinished_swiss_pool_race(db: Session, tournament: Tournament) -> bool:
    """Reopen a Swiss Pool Race marked complete while teams are still active.

    National fields often land with group_id=None; leftover bracket series_wins
    from a format change can also ghost-complete the race. Downstream empty
    in-progress brackets go back to pending so Next Event resumes the race.
    """
    changed = False
    stages = sorted(
        db.scalars(select(TournamentStage).where(TournamentStage.tournament_id == tournament.id)).all(),
        key=lambda row: row.stage_number,
    )
    reopened_numbers: list[int] = []
    leftover_keys = ("series_wins", "slot_meta", "me_slots", "me_state", "me_waves", "me_format")
    for stage in stages:
        if stage.format not in _SWISS_POOL_RACE_FORMATS:
            continue
        if _assign_ungrouped_entries_to_groups(db, stage):
            changed = True
        config = dict(stage.config or {})
        stripped = False
        for key in leftover_keys:
            if key in config:
                config.pop(key, None)
                stripped = True
        if stripped:
            stage.config = config
            flag_modified(stage, "config")
            changed = True
        entries = list(db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all())
        if not entries:
            continue
        wins_to_advance = max(1, int((stage.config or {}).get("wins_to_advance", 4)))
        losses_to_eliminate = max(1, int((stage.config or {}).get("losses_to_eliminate", 4)))
        records = _race_records_for_entries(db, stage.id, entries)
        if stage.status == "complete" and not _race_stage_complete(
            entries, records, wins_to_advance, losses_to_eliminate
        ):
            stage.status = "in_progress"
            if not stage.current_bracket_round:
                stage.current_bracket_round = 1
            reopened_numbers.append(stage.stage_number)
            changed = True
    if reopened_numbers:
        min_reopened = min(reopened_numbers)
        for stage in stages:
            if stage.stage_number <= min_reopened:
                continue
            entry_count = (
                db.scalar(select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == stage.id)) or 0
            )
            game_count = (
                db.scalar(select(func.count(TournamentGame.id)).where(TournamentGame.stage_id == stage.id)) or 0
            )
            if entry_count or game_count or stage.status != "in_progress":
                continue
            stage.status = "pending"
            config = dict(stage.config or {})
            state = dict(config.get("me_state") or {})
            if state.get("seeded"):
                state["seeded"] = False
                state["slot_teams"] = {}
                config["me_state"] = state
                stage.config = config
                flag_modified(stage, "config")
            changed = True
    if changed:
        db.flush()
    return changed


def _ensure_pool_groups_config(db: Session, stage: TournamentStage) -> list[dict]:
    """Normalize pool config and deal teams into authored groups.

    Default: shuffle unpinned entries into existing named groups. Keep groups
    (or any completed group game) freezes membership; config.groups[].team_ids
    are commissioner pins and never move.
    """
    config = stage.config or {}
    groups_config = list(config.get("groups") or [])
    if not groups_config:
        group_name = config.get("group_name", "Pool A")
        groups_config = [{"name": group_name}]
        merged = {**config, "groups": groups_config}
        stage.config = merged
        flag_modified(stage, "config")
        config = merged

    existing_groups = db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()
    group_lookup = {group.name: group for group in existing_groups}

    entries = list(
        db.scalars(
            select(TournamentEntry).where(
                and_(
                    TournamentEntry.stage_id == stage.id,
                    TournamentEntry.tournament_id == stage.tournament_id,
                )
            )
        ).all()
    )
    ordered_groups: list[TournamentGroup] = []
    for group_spec in groups_config:
        group = group_lookup.get(group_spec["name"])
        if group is None:
            group = TournamentGroup(stage_id=stage.id, name=group_spec["name"])
            db.add(group)
            db.flush()
            group_lookup[group.name] = group
        ordered_groups.append(group)

    if not ordered_groups:
        return groups_config

    pinned_by_team = _pinned_team_ids_from_groups_config(groups_config)
    for entry in entries:
        group_name = pinned_by_team.get(entry.team_id)
        if group_name and group_name in group_lookup:
            entry.group_id = group_lookup[group_name].id

    freeze = _keep_groups_enabled(config) or _stage_has_completed_group_game(db, stage)
    movable = [entry for entry in entries if entry.team_id not in pinned_by_team]
    # SIM-306: yearly random groups. Not pots and not keep-groups. Once a
    # group game is final, membership stays so a second init cannot reshuffle
    # a tournament that has already started.
    if str(config.get("group_draw") or "").strip().lower() == "random":
        if _stage_has_completed_group_game(db, stage):
            ungrouped = [entry for entry in movable if entry.group_id is None]
            _deal_entries_into_groups(ungrouped, ordered_groups, shuffle=False)
        else:
            for entry in movable:
                entry.group_id = None
            tournament = db.get(Tournament, stage.tournament_id)
            season = int(tournament.season) if tournament is not None else 0
            tier = int(getattr(tournament, "family_tier", 0) or 0)
            rng = random.Random(f"group-draw:{season}:{tier}:{stage.tournament_id}:{stage.id}")
            _deal_entries_into_groups(movable, ordered_groups, shuffle=True, rng=rng)
        db.flush()
        return groups_config
    if freeze:
        ungrouped = [entry for entry in movable if entry.group_id is None]
        _deal_entries_into_groups(ungrouped, ordered_groups, shuffle=False)
    else:
        for entry in movable:
            entry.group_id = None
        rng = random.Random((stage.tournament_id or 0) ^ (stage.id or 0) ^ 0x9E3779B9)
        _deal_entries_into_groups(movable, ordered_groups, shuffle=True, rng=rng)
    db.flush()

    return groups_config


def _prior_official_elo_entry(db: Session, tournament_id: int, team_id: int, *, exclude_stage_id: int) -> TournamentEntry | None:
    """Find an earlier entry for the same team that already has locked Elo."""
    return db.scalar(
        select(TournamentEntry)
        .where(
            and_(
                TournamentEntry.tournament_id == tournament_id,
                TournamentEntry.team_id == team_id,
                TournamentEntry.stage_id != exclude_stage_id,
                TournamentEntry.elo_rank.is_not(None),
                TournamentEntry.elo_rating.is_not(None),
            )
        )
        .order_by(TournamentEntry.id)
    )


def _stamp_official_elo_on_new_entry(db: Session, stage: TournamentStage, entry: TournamentEntry) -> None:
    """Copy or compute phase-start Elo when creating a national tournament entry."""
    prior = _prior_official_elo_entry(
        db, stage.tournament_id, entry.team_id, exclude_stage_id=stage.id
    )
    if copy_official_elo_snapshot(prior, entry):
        return
    tournament = db.get(Tournament, stage.tournament_id)
    if tournament is None or tournament.team_source != "national":
        return
    official = rating_lookup_at_event_start(db, tournament)
    apply_official_elo_snapshot(
        entry,
        rating_for_team(db, db.get(Team, entry.team_id), lookup=official),
    )


def _ensure_swiss_groups(db: Session, stage: TournamentStage) -> None:
    """Create Swiss groups and entries without scheduling games (rounds sim incrementally)."""
    config = stage.config or {}
    groups_config = _ensure_pool_groups_config(db, stage)
    group_lookup = {group.name: group for group in db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()}

    for group_spec in groups_config:
        group = group_lookup.get(group_spec["name"])
        if group is None:
            group = TournamentGroup(stage_id=stage.id, name=group_spec["name"])
            db.add(group)
            db.flush()
        team_ids = group_spec.get("team_ids", [])
        for seed, team_id in enumerate(team_ids, start=1):
            entry = db.scalar(
                select(TournamentEntry).where(
                    and_(
                        TournamentEntry.tournament_id == stage.tournament_id,
                        TournamentEntry.stage_id == stage.id,
                        TournamentEntry.team_id == team_id,
                    )
                )
            )
            if entry is None:
                entry = TournamentEntry(
                    tournament_id=stage.tournament_id,
                    stage_id=stage.id,
                    group_id=group.id,
                    team_id=team_id,
                    seed=seed,
                    status="active",
                )
                _stamp_official_elo_on_new_entry(db, stage, entry)
                db.add(entry)
    db.flush()
    _assign_ungrouped_entries_to_groups(db, stage)
    if stage.status == "pending":
        stage.current_bracket_round = None


# =============================================================================
# SWISS ROUND SCHEDULING
# =============================================================================

def _played_pairs_for_group(db: Session, stage_id: int, group_id: int) -> set[tuple[int, int]]:
    """Collect normalized (team_a, team_b) pairs already played in this pool."""
    pairs: set[tuple[int, int]] = set()
    tournament_games = db.scalars(
        select(TournamentGame).where(
            and_(TournamentGame.stage_id == stage_id, TournamentGame.group_id == group_id)
        )
    ).all()
    for tournament_game in tournament_games:
        game = db.get(Game, tournament_game.game_id)
        if game is None or game.status != "final":
            continue
        pair = tuple(sorted((game.home_team_id, game.away_team_id)))
        pairs.add(pair)
    return pairs


def _swiss_pair_entries(
    ordered_entries: list[TournamentEntry],
    played_pairs: set[tuple[int, int]],
) -> list[tuple[TournamentEntry, TournamentEntry]]:
    """Pair Swiss entrants by current order; avoid rematches when possible."""
    unpaired = ordered_entries[:]
    pairs: list[tuple[TournamentEntry, TournamentEntry]] = []
    used: set[int] = set()

    for index, entry in enumerate(unpaired):
        if entry.team_id in used:
            continue
        partner: TournamentEntry | None = None
        for candidate in unpaired[index + 1 :]:
            if candidate.team_id in used:
                continue
            pair_key = tuple(sorted((entry.team_id, candidate.team_id)))
            if pair_key not in played_pairs:
                partner = candidate
                break
        if partner is None:
            # Plain: if every opponent was already played, take the next available team.
            for candidate in unpaired[index + 1 :]:
                if candidate.team_id not in used:
                    partner = candidate
                    break
        if partner is None:
            continue
        used.add(entry.team_id)
        used.add(partner.team_id)
        pairs.append((entry, partner))
        played_pairs.add(tuple(sorted((entry.team_id, partner.team_id))))
    return pairs


def _initialize_swiss_round(db: Session, stage: TournamentStage, round_number: int) -> None:
    """Schedule Swiss matchups for one round in each group (standings-based after R1)."""
    config = stage.config or {}
    groups_config = config.get("groups") or []
    existing_groups = {group.name: group for group in db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()}
    stage_entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()

    for group_spec in groups_config:
        group = existing_groups.get(group_spec["name"])
        if group is None:
            continue
        if db.scalar(select(TournamentGame).where(and_(TournamentGame.group_id == group.id, TournamentGame.round_number == round_number))):
            continue

        group_entries = [entry for entry in stage_entries if entry.group_id == group.id and entry.status == "active"]
        if round_number == 1:
            ordered = sorted(group_entries, key=lambda entry: entry.seed or 999)
        else:
            ordered = resolve_group_standings(db, stage, stage_entries, group_id=group.id)

        played_pairs = _played_pairs_for_group(db, stage.id, group.id)
        pairs = _swiss_pair_entries(ordered, played_pairs)
        for entry_a, entry_b in pairs:
            game = Game(
                league_id=None,
                tournament_id=stage.tournament_id,
                home_team_id=entry_a.team_id,
                away_team_id=entry_b.team_id,
                date=_stage_date(stage, round_number),
                season=db.get(Tournament, stage.tournament_id).season,
                home_score=0,
                away_score=0,
                status="scheduled",
                inning_scores=None,
                game_type="tournament",
            )
            stamp_game_venue(db, game, stage=stage)
            db.add(game)
            db.flush()
            db.add(
                TournamentGame(
                    stage_id=stage.id,
                    group_id=group.id,
                    bracket_slot=None,
                    game_id=game.id,
                    series_game_number=None,
                    round_number=round_number,
                    home_team_id=entry_a.team_id,
                    away_team_id=entry_b.team_id,
                )
            )
    stage.current_bracket_round = round_number


# =============================================================================
# SWISS POOL RACE ROUND SCHEDULING
# =============================================================================

def _pool_stage_losses(db: Session, stage_id: int) -> dict[int, int]:
    """Count regulation tournament losses per team in a pool stage (excludes tiebreakers)."""
    losses: Counter[int] = Counter()
    tournament_games = db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage_id)).all()
    for tournament_game in tournament_games:
        game = db.get(Game, tournament_game.game_id)
        if game is None or game.status != "final":
            continue
        if game.game_type == "tiebreaker":
            continue
        winner = game.home_team_id if game.home_score > game.away_score else game.away_team_id
        loser = game.away_team_id if winner == game.home_team_id else game.home_team_id
        losses[loser] += 1
    return losses


def _race_records_for_entries(
    db: Session,
    stage_id: int,
    entries: list[TournamentEntry],
) -> dict[int, tuple[int, int]]:
    """Return each team's (wins, losses) from finalized group games."""
    wins = _pool_stage_wins(db, stage_id)
    losses = _pool_stage_losses(db, stage_id)
    return {
        entry.team_id: (wins.get(entry.team_id, 0), losses.get(entry.team_id, 0))
        for entry in entries
    }


def _update_race_entry_statuses(
    db: Session,
    stage: TournamentStage,
    entries: list[TournamentEntry],
    wins_to_advance: int,
    losses_to_eliminate: int,
) -> dict[int, tuple[int, int]]:
    """Sync race entry statuses from W/L records; return the records map used."""
    records = _race_records_for_entries(db, stage.id, entries)
    for entry in entries:
        wins, losses = records.get(entry.team_id, (0, 0))
        if wins >= wins_to_advance:
            entry.status = "advanced"
        elif losses >= losses_to_eliminate:
            entry.status = "eliminated"
        elif entry.status == "advanced" and wins < wins_to_advance:
            # Plain: heal false advances (never leave a sub-W team marked qualified).
            entry.status = "active"
        elif entry.status not in {"advanced", "eliminated", "active"}:
            entry.status = "active"
        # Plain: keep stuck-forced eliminations (losses < L) so the stage can finish.
    return records


def _race_stage_complete(
    entries: list[TournamentEntry],
    records: dict[int, tuple[int, int]] | None = None,
    wins_to_advance: int | None = None,
    losses_to_eliminate: int | None = None,
) -> bool:
    """True when every entry is finished (advanced or eliminated)."""
    if not entries:
        return False
    for entry in entries:
        if entry.status not in {"advanced", "eliminated"}:
            return False
        # Plain: never treat a sub-threshold "advanced" as done (heal path should clear these).
        if (
            records is not None
            and wins_to_advance is not None
            and entry.status == "advanced"
            and records.get(entry.team_id, (0, 0))[0] < wins_to_advance
        ):
            return False
    return True


def _record_distance(left: tuple[int, int], right: tuple[int, int]) -> int:
    return abs(left[0] - right[0]) + abs(left[1] - right[1])


def _swiss_pool_race_pair_entries(
    active_entries: list[TournamentEntry],
    records: dict[int, tuple[int, int]],
    played_pairs: set[tuple[int, int]],
    *,
    round_number: int,
) -> tuple[list[tuple[TournamentEntry, TournamentEntry]], list[TournamentEntry]]:
    """Pair active race entrants by same record; odd leftovers sit (no bye-win).

    Cross-record floats only when two or more leftovers remain after same-record
    pairing (keeps W=L power-of-two races on the exact-half path whenever buckets
    stay even).
    """
    if not active_entries:
        return [], []

    if round_number == 1:
        ordered = sorted(active_entries, key=lambda entry: entry.seed or 999)
    else:
        ordered = sorted(
            active_entries,
            key=lambda entry: (
                -records[entry.team_id][0],
                records[entry.team_id][1],
                entry.seed or 999,
            ),
        )

    buckets: dict[tuple[int, int], list[TournamentEntry]] = defaultdict(list)
    for entry in ordered:
        buckets[records[entry.team_id]].append(entry)

    shared_played = set(played_pairs)
    pairs: list[tuple[TournamentEntry, TournamentEntry]] = []
    paired_ids: set[int] = set()

    for record in sorted(buckets.keys()):
        bucket = [entry for entry in buckets[record] if entry.team_id not in paired_ids]
        bucket_pairs = _swiss_pair_entries(bucket, shared_played)
        for entry_a, entry_b in bucket_pairs:
            pairs.append((entry_a, entry_b))
            paired_ids.add(entry_a.team_id)
            paired_ids.add(entry_b.team_id)

    leftovers = [entry for entry in active_entries if entry.team_id not in paired_ids]
    # Plain: float only when multiple leftovers exist (otherwise a single odd sits).
    while len(leftovers) >= 2:
        floater = leftovers.pop(0)
        if floater.team_id in paired_ids:
            continue
        floater_record = records[floater.team_id]
        candidates = [entry for entry in leftovers if entry.team_id not in paired_ids]

        def candidate_score(entry: TournamentEntry) -> tuple[int, int, int]:
            candidate_record = records[entry.team_id]
            distance = _record_distance(floater_record, candidate_record)
            rematch = int(tuple(sorted((floater.team_id, entry.team_id))) in played_pairs)
            return (distance, rematch, entry.seed or 999)

        non_rematch = [
            entry
            for entry in sorted(candidates, key=candidate_score)
            if tuple(sorted((floater.team_id, entry.team_id))) not in played_pairs
        ]
        partner = non_rematch[0] if non_rematch else sorted(candidates, key=candidate_score)[0]
        pairs.append((floater, partner))
        paired_ids.add(floater.team_id)
        paired_ids.add(partner.team_id)
        shared_played.add(tuple(sorted((floater.team_id, partner.team_id))))
        leftovers = [entry for entry in leftovers if entry.team_id not in paired_ids]

    sitting = [entry for entry in active_entries if entry.team_id not in paired_ids]
    return pairs, sitting


def _purge_stale_race_round_games(db: Session, stage: TournamentStage, round_number: int) -> None:
    """Drop scheduled race games that involve a finished (non-active) team."""
    active_ids = {
        entry.team_id
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        if entry.status == "active"
    }
    tournament_games = db.scalars(
        select(TournamentGame).where(
            and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == round_number)
        )
    ).all()
    stale_game_ids: set[int] = set()
    for tournament_game in tournament_games:
        game = db.get(Game, tournament_game.game_id)
        if game is None:
            continue
        if game.status != "scheduled":
            continue
        if game.home_team_id not in active_ids or game.away_team_id not in active_ids:
            stale_game_ids.add(game.id)
            db.delete(tournament_game)
    if stale_game_ids:
        for game_id in stale_game_ids:
            game = db.get(Game, game_id)
            if game is not None:
                db.delete(game)
        db.flush()


def _active_race_round_games(
    db: Session,
    stage: TournamentStage,
    tournament_games: list[TournamentGame],
) -> list[TournamentGame]:
    """Keep only round games between teams still active in the race."""
    active_ids = {
        entry.team_id
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        if entry.status == "active"
    }
    live: list[TournamentGame] = []
    for tournament_game in tournament_games:
        game = db.get(Game, tournament_game.game_id)
        if game is None:
            continue
        if game.home_team_id in active_ids and game.away_team_id in active_ids:
            live.append(tournament_game)
    return live


def _create_race_pair_game(
    db: Session,
    stage: TournamentStage,
    *,
    group_id: int,
    round_number: int,
    entry_a: TournamentEntry,
    entry_b: TournamentEntry,
) -> None:
    game = Game(
        league_id=None,
        tournament_id=stage.tournament_id,
        home_team_id=entry_a.team_id,
        away_team_id=entry_b.team_id,
        date=_stage_date(stage, round_number),
        season=db.get(Tournament, stage.tournament_id).season,
        home_score=0,
        away_score=0,
        status="scheduled",
        inning_scores=None,
        game_type="tournament",
    )
    stamp_game_venue(db, game, stage=stage)
    db.add(game)
    db.flush()
    db.add(
        TournamentGame(
            stage_id=stage.id,
            group_id=group_id,
            bracket_slot=None,
            game_id=game.id,
            series_game_number=None,
            round_number=round_number,
            home_team_id=entry_a.team_id,
            away_team_id=entry_b.team_id,
        )
    )
    db.flush()


def _force_race_pair_for_actives(
    db: Session,
    stage: TournamentStage,
    round_number: int,
    active_entries: list[TournamentEntry],
) -> None:
    """Schedule at least one active-active pairing when normal init produced no games."""
    if len(active_entries) < 2:
        return
    _assign_ungrouped_entries_to_groups(db, stage)
    group_id = next((entry.group_id for entry in active_entries if entry.group_id is not None), None)
    if group_id is None:
        group = db.scalar(
            select(TournamentGroup).where(TournamentGroup.stage_id == stage.id).order_by(TournamentGroup.id)
        )
        if group is None:
            return
        group_id = group.id
        for entry in active_entries:
            if entry.group_id is None:
                entry.group_id = group_id
    records = _race_records_for_entries(db, stage.id, active_entries)
    played_pairs = _played_pairs_for_group(db, stage.id, group_id)
    pairs, _sitting = _swiss_pool_race_pair_entries(
        active_entries,
        records,
        played_pairs,
        round_number=round_number,
    )
    if not pairs:
        pairs = _swiss_pair_entries(active_entries, set(played_pairs))
    for entry_a, entry_b in pairs:
        _create_race_pair_game(
            db,
            stage,
            group_id=group_id,
            round_number=round_number,
            entry_a=entry_a,
            entry_b=entry_b,
        )
    stage.current_bracket_round = round_number
    db.flush()


def _resolve_stuck_race_actives(
    entries: list[TournamentEntry],
    records: dict[int, tuple[int, int]],
    wins_to_advance: int,
    losses_to_eliminate: int,
) -> bool:
    """Force-finish race entrants when thresholds were reached but status lagged, or one active remains."""
    changed = False
    for entry in entries:
        wins, losses = records.get(entry.team_id, (0, 0))
        if wins >= wins_to_advance:
            if entry.status != "advanced":
                entry.status = "advanced"
                changed = True
        elif losses >= losses_to_eliminate:
            if entry.status != "eliminated":
                entry.status = "eliminated"
                changed = True
        elif entry.status in {"advanced", "eliminated"}:
            # Plain: never leave a sub-threshold team parked as finished.
            entry.status = "active"
            changed = True
    if changed:
        return True

    active = [entry for entry in entries if entry.status == "active"]
    if len(active) != 1:
        return False
    entry = active[0]
    wins, losses = records.get(entry.team_id, (0, 0))
    others_done = all(
        (
            records.get(other.team_id, (0, 0))[0] >= wins_to_advance
            or records.get(other.team_id, (0, 0))[1] >= losses_to_eliminate
        )
        for other in entries
        if other.team_id != entry.team_id
    )
    if not others_done:
        return False
    if wins >= wins_to_advance or losses >= losses_to_eliminate:
        return False
    # Plain: lone leftover with nobody left to play — never invent a W-win advance.
    # Eliminate so the stage can complete; power-of-two W=L races should not hit this.
    entry.status = "eliminated"
    return True


def _initialize_swiss_pool_race_round(db: Session, stage: TournamentStage, round_number: int) -> None:
    """Schedule one Swiss Pool Race round in each group (same-record pairing)."""
    _assign_ungrouped_entries_to_groups(db, stage)
    config = stage.config or {}
    groups_config = config.get("groups") or []
    existing_groups = {
        group.name: group
        for group in db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()
    }
    stage_entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    if not groups_config and existing_groups:
        groups_config = [{"name": name} for name in sorted(existing_groups.keys())]

    for group_spec in groups_config:
        group = existing_groups.get(group_spec["name"])
        if group is None:
            continue

        active_entries = [
            entry
            for entry in stage_entries
            if entry.group_id == group.id and entry.status == "active"
        ]
        if not active_entries:
            continue

        existing_round_games = db.scalars(
            select(TournamentGame).where(
                and_(TournamentGame.group_id == group.id, TournamentGame.round_number == round_number)
            )
        ).all()
        if existing_round_games:
            active_ids = {entry.team_id for entry in active_entries}
            has_live = False
            for tournament_game in existing_round_games:
                game = db.get(Game, tournament_game.game_id)
                if (
                    game is not None
                    and game.status == "scheduled"
                    and game.home_team_id in active_ids
                    and game.away_team_id in active_ids
                ):
                    has_live = True
                    break
            if has_live:
                continue
            for tournament_game in existing_round_games:
                game = db.get(Game, tournament_game.game_id)
                if game is not None and game.status == "scheduled":
                    db.delete(tournament_game)
                    db.delete(game)
            db.flush()

        records = _race_records_for_entries(db, stage.id, active_entries)
        played_pairs = _played_pairs_for_group(db, stage.id, group.id)
        pairs, _sitting = _swiss_pool_race_pair_entries(
            active_entries,
            records,
            played_pairs,
            round_number=round_number,
        )
        if not pairs and len(active_entries) >= 2:
            pairs = _swiss_pair_entries(active_entries, set(played_pairs))
            paired_ids = {team_id for pair in pairs for team_id in (pair[0].team_id, pair[1].team_id)}
            _sitting = [entry for entry in active_entries if entry.team_id not in paired_ids]
        for entry_a, entry_b in pairs:
            _create_race_pair_game(
                db,
                stage,
                group_id=group.id,
                round_number=round_number,
                entry_a=entry_a,
                entry_b=entry_b,
            )
    stage.current_bracket_round = round_number
    db.flush()


def _race_qualified_entries(
    db: Session,
    stage: TournamentStage,
    stage_entries: list[TournamentEntry],
    *,
    group_id: int | None = None,
) -> list[TournamentEntry]:
    """All teams that reached wins_to_advance, ordered by race record."""
    pool_wins = _pool_stage_wins(db, stage.id)
    pool_losses = _pool_stage_losses(db, stage.id)
    qualified = [
        entry
        for entry in stage_entries
        if entry.status == "advanced" and (group_id is None or entry.group_id == group_id)
    ]
    return sorted(
        qualified,
        key=lambda entry: (
            -pool_wins.get(entry.team_id, 0),
            pool_losses.get(entry.team_id, 0),
            entry.seed or 999,
        ),
    )


# =============================================================================
# POOL PLAY ROUND-ROBIN SCHEDULING
# =============================================================================

def _pool_round_count(n_teams: int) -> int:
    """Number of round-robin rounds needed for n teams (circle method)."""
    if n_teams < 2:
        return 0
    return n_teams if n_teams % 2 else n_teams - 1


def _pool_round_pairings(
    entries: list[TournamentEntry],
    round_number: int,
) -> list[tuple[TournamentEntry, TournamentEntry]]:
    """Circle-method round-robin pairings for one round (1-based round_number)."""
    ordered = sorted(entries, key=lambda entry: entry.seed or 999)
    if len(ordered) < 2:
        return []

    slots: list[TournamentEntry | None] = ordered[:]
    if len(slots) % 2 == 1:
        slots.append(None)

    count = len(slots)
    rotation = round_number - 1
    rest = slots[1:]
    # Plain: rotate all teams except the fixed anchor (index 0) to get each round's pairings.
    rotated_rest = rest[rotation:] + rest[:rotation]
    arrangement = [slots[0], *rotated_rest]

    pairs: list[tuple[TournamentEntry, TournamentEntry]] = []
    for index in range(count // 2):
        entry_a = arrangement[index]
        entry_b = arrangement[count - 1 - index]
        if entry_a is not None and entry_b is not None:
            pairs.append((entry_a, entry_b))
    return pairs


def _pool_max_rounds(db: Session, stage: TournamentStage) -> int:
    """Maximum round-robin rounds across all pools in this stage."""
    config = stage.config or {}
    groups_config = config.get("groups") or []
    existing_groups = {group.name: group for group in db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()}
    stage_entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()

    max_rounds = 0
    for group_spec in groups_config:
        group = existing_groups.get(group_spec["name"])
        if group is None:
            continue
        group_entries = [entry for entry in stage_entries if entry.group_id == group.id]
        max_rounds = max(max_rounds, _pool_round_count(len(group_entries)))
    return max(1, max_rounds)


def _initialize_pool_round(db: Session, stage: TournamentStage, round_number: int) -> None:
    """Create scheduled games for one pool-play round across all groups."""
    config = stage.config or {}
    games_per_pair = max(1, int(config.get("games_per_pair", 1)))
    groups_config = config.get("groups") or []
    existing_groups = {group.name: group for group in db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()}
    stage_entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    tournament = db.get(Tournament, stage.tournament_id)

    for group_spec in groups_config:
        group = existing_groups.get(group_spec["name"])
        if group is None:
            continue
        if db.scalar(
            select(TournamentGame.id)
            .join(Game, Game.id == TournamentGame.game_id)
            .where(
                and_(
                    TournamentGame.group_id == group.id,
                    TournamentGame.round_number == round_number,
                    Game.game_type == "tournament",
                )
            )
            .limit(1)
        ):
            continue

        group_entries = [entry for entry in stage_entries if entry.group_id == group.id and entry.status == "active"]
        pairs = _pool_round_pairings(group_entries, round_number)
        for entry_a, entry_b in pairs:
            for series_game_number in range(1, games_per_pair + 1):
                # Plain: alternate home/away when teams play each other more than once.
                home_id = entry_a.team_id if series_game_number % 2 == 1 else entry_b.team_id
                away_id = entry_b.team_id if series_game_number % 2 == 1 else entry_a.team_id
                game = Game(
                    league_id=None,
                    tournament_id=stage.tournament_id,
                    home_team_id=home_id,
                    away_team_id=away_id,
                    date=_stage_date(stage, round_number),
                    season=tournament.season if tournament is not None else date.today().year,
                    home_score=0,
                    away_score=0,
                    status="scheduled",
                    inning_scores=None,
                    game_type="tournament",
                )
                stamp_game_venue(db, game, stage=stage)
                db.add(game)
                db.flush()
                db.add(
                    TournamentGame(
                        stage_id=stage.id,
                        group_id=group.id,
                        bracket_slot=None,
                        game_id=game.id,
                        series_game_number=series_game_number if games_per_pair > 1 else None,
                        round_number=round_number,
                        home_team_id=home_id,
                        away_team_id=away_id,
                    )
                )
    db.flush()
    stage.current_bracket_round = round_number


def _initialize_pool_stage(db: Session, stage: TournamentStage) -> None:
    """Create pool groups and entries without scheduling games (rounds sim incrementally)."""
    groups_config = _ensure_pool_groups_config(db, stage)
    existing_groups = {group.name: group for group in db.scalars(select(TournamentGroup).where(TournamentGroup.stage_id == stage.id)).all()}

    for group_spec in groups_config:
        group = existing_groups.get(group_spec["name"])
        if group is None:
            group = TournamentGroup(stage_id=stage.id, name=group_spec["name"])
            db.add(group)
            db.flush()
        team_ids = group_spec.get("team_ids", [])
        for seed, team_id in enumerate(team_ids, start=1):
            entry = db.scalar(
                select(TournamentEntry).where(
                    and_(
                        TournamentEntry.tournament_id == stage.tournament_id,
                        TournamentEntry.stage_id == stage.id,
                        TournamentEntry.team_id == team_id,
                    )
                )
            )
            if entry is None:
                entry = TournamentEntry(
                    tournament_id=stage.tournament_id,
                    stage_id=stage.id,
                    group_id=group.id,
                    team_id=team_id,
                    seed=seed,
                    status="active",
                )
                _stamp_official_elo_on_new_entry(db, stage, entry)
                db.add(entry)
    db.flush()
    stage.current_bracket_round = None


# =============================================================================
# BRACKET ROUND INITIALIZATION & SCHEDULING
# =============================================================================

def _initialize_bracket_round(db: Session, stage: TournamentStage, round_number: int, teams: list[Team] | None = None) -> None:
    """Schedule bracket matchups for a round (new pairings or next game in ongoing series)."""
    config = stage.config or {}
    series_length = _round_series_length(config, round_number)
    series_wins = config.setdefault("series_wins", {})
    prefix = _round_slot_prefix(round_number)
    slots_to_schedule: list[tuple[int, Team, Team]] = []

    if teams is not None:
        if len(teams) <= 1:
            return
        play_in_byes = int(config.get("play_in_byes") or 0)
        seeding = parse_bracket_seeding_config(config)
        if seeding.reseed_each_round:
            teams = order_teams_for_reseed(db, stage, teams, config, seeding=seeding)
        if round_number == 1:
            active_count = db.scalar(
                select(func.count(TournamentEntry.id)).where(
                    and_(TournamentEntry.stage_id == stage.id, TournamentEntry.status == "active")
                )
            ) or 0
            _ensure_play_in_byes(config, active_count)
            play_in_byes = int(config.get("play_in_byes") or 0)
        if play_in_byes and round_number == 2:
            # Plain: round 2 merges bye seeds with play-in winners.
            bye_entries = db.scalars(
                select(TournamentEntry).where(
                    and_(
                        TournamentEntry.stage_id == stage.id,
                        TournamentEntry.status == "active",
                        TournamentEntry.seed <= play_in_byes,
                    )
                )
            ).all()
            bye_teams = [
                team
                for team in (
                    db.get(Team, entry.team_id)
                    for entry in sorted(bye_entries, key=lambda item: item.seed or 999)
                )
                if team is not None
            ]
            if seeding.reseed_each_round:
                # Plain: reseed_each_round → true 1vN among all survivors (1 vs lowest, …).
                # Without reseed, keep fixed bye[i] vs play-in-slot[i] quarterfinal merge.
                merged = bye_teams + list(teams)
                merged = order_teams_for_reseed(db, stage, merged, config, seeding=seeding)
                pairings = division_aware_bracket_pairings(merged, mode=divisional_pairing_mode(config))
            else:
                pairings = play_in_quarterfinal_pairings(bye_teams, teams)
        else:
            pairing_teams = _teams_for_bracket_pairing(db, stage, teams, round_number, config)
            if seeding.reseed_each_round:
                pairings = division_aware_bracket_pairings(
                    pairing_teams, mode=divisional_pairing_mode(config)
                )
            else:
                pairings = fixed_tree_bracket_pairings(pairing_teams)
        slot_meta = config.setdefault("slot_meta", {})
        for slot_index, (higher_team, lower_team) in enumerate(pairings, start=1):
            slot = _bracket_slot(round_number, slot_index)
            series_wins[slot] = _initial_series_wins(config, higher_team.id, lower_team.id)
            slot_meta[slot] = {"higher_seed_id": higher_team.id, "lower_seed_id": lower_team.id}
            slots_to_schedule.append((slot_index, higher_team, lower_team))
    elif any(slot.startswith(prefix) for slot in series_wins):
        # Plain: round already seeded in config — only schedule games for undecided series.
        entry_team_ids = {
            int(team_id)
            for team_id in db.scalars(
                select(TournamentEntry.team_id).where(TournamentEntry.stage_id == stage.id)
            ).all()
            if team_id is not None
        }
        if scrub_classic_single_elim_ghost_state(
            config, entry_team_ids, entry_count=len(entry_team_ids)
        ):
            series_wins = config.setdefault("series_wins", {})
            _save_stage_config(stage, config)
        slot_meta = config.get("slot_meta", {})
        for slot in sorted(series_wins, key=bracket_slot_sort_key):
            if not slot.startswith(prefix):
                continue
            wins = series_wins[slot]
            if _series_decided(wins, series_length):
                continue
            meta = slot_meta.get(slot, {})
            higher_id = meta.get("higher_seed_id")
            lower_id = meta.get("lower_seed_id")
            if higher_id is None or lower_id is None:
                home_id, away_id = _slot_team_ids(wins)
                higher_id, lower_id = home_id, away_id
            # Refuse to schedule teams that are not current stage entrants.
            if entry_team_ids and (
                int(higher_id) not in entry_team_ids or int(lower_id) not in entry_team_ids
            ):
                continue
            home_team = db.get(Team, higher_id)
            away_team = db.get(Team, lower_id)
            if home_team is None or away_team is None:
                continue
            slot_index = int(slot.split("-M")[1])
            slots_to_schedule.append((slot_index, home_team, away_team))
    else:
        # Plain: first bracket round from stage entries — play-in, seeding, or split brackets.
        active_entries = list(
            db.scalars(
                select(TournamentEntry).where(
                    and_(TournamentEntry.stage_id == stage.id, TournamentEntry.status == "active")
                )
            ).all()
        )
        if len(active_entries) <= 1:
            return
        # Plain: honor seeding.initial (e.g. league_standing → best record is seed 1).
        active_entries = apply_initial_seeds_to_stage_entries(db, stage, active_entries, config)
        slots_to_schedule.extend(_split_entry_round_one_pairings(db, stage, active_entries, config, series_wins))

    for slot_index, higher_team, lower_team in slots_to_schedule:
        slot = _bracket_slot(round_number, slot_index)
        wins = series_wins.get(slot) or _initial_series_wins(config, higher_team.id, lower_team.id)
        if _series_decided(wins, series_length):
            continue
        existing_count = db.scalar(
            select(func.count(TournamentGame.id)).where(
                and_(TournamentGame.stage_id == stage.id, TournamentGame.bracket_slot == slot)
            )
        ) or 0
        series_game_number = existing_count + 1
        if series_game_number > series_length:
            rebuilt = _series_wins_from_games(db, stage.id, slot)
            if rebuilt:
                series_wins[slot] = rebuilt
                _save_stage_config(stage, {**config, "series_wins": series_wins})
                wins = rebuilt
            if _series_decided(wins, series_length) or series_game_number > series_length:
                continue
        home_id, away_id = home_team_id_for_series_game(
            higher_seed_team_id=higher_team.id,
            lower_seed_team_id=lower_team.id,
            game_number=series_game_number,
            series_length=series_length,
            pattern=config.get("series_home_pattern"),
        )
        game = Game(
            league_id=None,
            tournament_id=stage.tournament_id,
            home_team_id=home_id,
            away_team_id=away_id,
            date=_stage_date(stage, round_number),
            season=db.get(Tournament, stage.tournament_id).season,
            home_score=0,
            away_score=0,
            status="scheduled",
            inning_scores=None,
            game_type="tournament",
        )
        stamp_game_venue(db, game, stage=stage)
        db.add(game)
        db.flush()
        db.add(
            TournamentGame(
                stage_id=stage.id,
                group_id=None,
                bracket_slot=slot,
                game_id=game.id,
                series_game_number=series_game_number if series_length > 1 else None,
                round_number=round_number,
                home_team_id=home_id,
                away_team_id=away_id,
            )
        )
    _save_stage_config(stage, config)
    stage.current_bracket_round = round_number


# =============================================================================
# STAGE CONFIG PERSISTENCE & BEST-OF-SERIES ROUNDS
# =============================================================================

def _clear_unbacked_runtime_series_state(db: Session, stage: TournamentStage) -> bool:
    """Drop cloned prior-season series_wins when the stage has no TournamentGames yet.

    Recurring playoff clones used to copy series_wins/slot_meta from last year.
    That made every series look decided, so initialize scheduled nothing and the
    stage ghost-completed with an empty bracket.
    """
    from backend.tournament_recurrence import STAGE_RUNTIME_CONFIG_KEYS, strip_stage_runtime_config

    game_count = db.scalar(
        select(func.count(TournamentGame.id)).where(TournamentGame.stage_id == stage.id)
    ) or 0
    if game_count > 0:
        return False
    config = dict(stage.config or {})
    if not any(key in config for key in STAGE_RUNTIME_CONFIG_KEYS):
        return False
    cleaned = strip_stage_runtime_config(config)
    stage.current_bracket_round = None
    _save_stage_config(stage, cleaned)
    return True


def _copy_stage_config(config: dict) -> dict:
    """Deep-copy mutable nested dicts in stage config before saving to ORM JSON."""
    copied = dict(config)
    if "series_wins" in copied:
        copied["series_wins"] = {slot: dict(wins) for slot, wins in copied["series_wins"].items()}
    if "loss_counts" in copied:
        copied["loss_counts"] = dict(copied["loss_counts"])
    if "slot_meta" in copied:
        copied["slot_meta"] = {slot: dict(meta) for slot, meta in copied["slot_meta"].items()}
    return copied


def _save_stage_config(stage: TournamentStage, config: dict) -> None:
    """Write config dict to stage and flag SQLAlchemy JSON column as modified."""
    stage.config = _copy_stage_config(config)
    flag_modified(stage, "config")


def _best_of_series_length(config: dict | None) -> int:
    """Resolve best_of_series length from matchups, default_games, or rounds."""
    config = config or {}
    matchups = config.get("matchups") or []
    if matchups:
        try:
            return max(1, int(matchups[0].get("games") or 1))
        except (TypeError, ValueError, AttributeError):
            pass
    for key in ("default_games", "games_per_round"):
        if config.get(key) is not None:
            try:
                return max(1, int(config.get(key)))
            except (TypeError, ValueError):
                pass
    rounds = config.get("rounds") or []
    if rounds:
        try:
            return max(1, int(rounds[0].get("games") or 1))
        except (TypeError, ValueError, AttributeError):
            pass
    return 3


def _best_of_series_complete(config: dict | None) -> bool:
    """True when every seeded S{n} series has a clinching win total."""
    config = config or {}
    series_wins = config.get("series_wins") or {}
    if not series_wins:
        return False
    series_length = _best_of_series_length(config)
    return all(_series_decided(wins, series_length) for wins in series_wins.values())


def _collect_best_of_series_winners(db: Session, stage: TournamentStage) -> list[Team]:
    """Series winners from config for best_of_series stages."""
    config = stage.config or {}
    series_length = _best_of_series_length(config)
    winners: list[Team] = []
    for slot, wins in sorted((config.get("series_wins") or {}).items()):
        if not str(slot).startswith("S"):
            continue
        if not _series_decided(wins, series_length):
            continue
        winner_id = int(max(wins, key=wins.get))
        team = db.get(Team, winner_id)
        if team is not None:
            winners.append(team)
    return winners


def _initialize_series_round(db: Session, stage: TournamentStage, round_number: int, teams: list[Team] | None = None) -> None:
    """Schedule one game per seeded series matchup (best_of_series format)."""
    _ensure_best_of_series_groups(db, stage)
    active_teams = teams or _active_stage_teams(db, stage)
    if len(active_teams) <= 1:
        return
    config = stage.config or {}
    series_length = _best_of_series_length(config)
    # Keep authoring keys and sim length aligned when UI only set default_games.
    if not (config.get("matchups") or []):
        config["matchups"] = [{"games": series_length}]
    groups = list(
        db.scalars(
            select(TournamentGroup)
            .where(TournamentGroup.stage_id == stage.id)
            .order_by(TournamentGroup.id)
        ).all()
    )
    series_wins = config.setdefault("series_wins", {})
    if groups and teams is None:
        # Prefer intra-group pairings so each group is one parallel series.
        pairings = []
        entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        )
        for group in groups:
            group_teams = [
                db.get(Team, entry.team_id)
                for entry in sorted(
                    (e for e in entries if e.group_id == group.id and e.status == "active"),
                    key=lambda item: item.seed or 999,
                )
            ]
            group_teams = [team for team in group_teams if team is not None]
            if len(group_teams) >= 2:
                pairings.append((group_teams[0], group_teams[1]))
        if not pairings:
            pairings = _seed_pairings(active_teams)
    else:
        pairings = _seed_pairings(active_teams)

    for slot_index, (home_team, away_team) in enumerate(pairings, start=1):
        slot = f"S{slot_index}"
        wins = series_wins.setdefault(slot, {str(home_team.id): 0, str(away_team.id): 0})
        if _series_decided(wins, series_length):
            continue
        existing_count = db.scalar(
            select(func.count(TournamentGame.id)).where(
                and_(TournamentGame.stage_id == stage.id, TournamentGame.bracket_slot == slot)
            )
        ) or 0
        series_game_number = existing_count + 1
        if series_game_number > series_length:
            continue
        home_id, away_id = home_team_id_for_series_game(
            higher_seed_team_id=home_team.id,
            lower_seed_team_id=away_team.id,
            game_number=series_game_number,
            series_length=series_length,
            pattern=config.get("series_home_pattern"),
        )
        group_id = groups[slot_index - 1].id if slot_index - 1 < len(groups) else None
        game = Game(
            league_id=None,
            tournament_id=stage.tournament_id,
            home_team_id=home_id,
            away_team_id=away_id,
            date=_stage_date(stage, round_number),
            season=db.get(Tournament, stage.tournament_id).season,
            home_score=0,
            away_score=0,
            status="scheduled",
            inning_scores=None,
            game_type="tournament",
        )
        stamp_game_venue(db, game, stage=stage)
        db.add(game)
        db.flush()
        db.add(
            TournamentGame(
                stage_id=stage.id,
                group_id=group_id,
                bracket_slot=slot,
                game_id=game.id,
                series_game_number=series_game_number if series_length > 1 else None,
                round_number=round_number,
                home_team_id=home_id,
                away_team_id=away_id,
            )
        )
    _save_stage_config(stage, config)
    stage.current_bracket_round = round_number


def _ensure_best_of_series_groups(db: Session, stage: TournamentStage) -> None:
    """Bind series participants to stage groups for top_n / rank_n advancement.

    Parallel best-of series stages (e.g. WC 3rd-place playoffs) author one group
    per series and advancement rules keyed by ``from_group_id``. Entries that
    arrive without ``group_id`` must be assigned or advancement selects nobody.
    """
    if stage.format != "best_of_series":
        return
    config = stage.config or {}
    groups_config = list(config.get("groups") or [])
    groups = list(
        db.scalars(
            select(TournamentGroup)
            .where(TournamentGroup.stage_id == stage.id)
            .order_by(TournamentGroup.id)
        ).all()
    )
    if not groups and groups_config:
        for group_spec in groups_config:
            name = group_spec.get("name") if isinstance(group_spec, dict) else None
            if not name:
                continue
            group = TournamentGroup(stage_id=stage.id, name=str(name))
            db.add(group)
            groups.append(group)
        db.flush()
    if not groups:
        return
    entries = list(
        db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    )
    if not entries:
        return

    series_wins = config.get("series_wins") or {}
    slots = sorted(
        (str(slot) for slot in series_wins if str(slot).startswith("S")),
        key=lambda slot: int(slot[1:]) if slot[1:].isdigit() else slot,
    )
    assigned = False
    if slots:
        for index, slot in enumerate(slots):
            if index >= len(groups):
                break
            team_ids: set[int] = set()
            for raw_id in series_wins.get(slot) or {}:
                try:
                    team_ids.add(int(raw_id))
                except (TypeError, ValueError):
                    continue
            for entry in entries:
                if entry.team_id in team_ids:
                    entry.group_id = groups[index].id
                    assigned = True
    if assigned:
        db.flush()
        return

    ungrouped = [entry for entry in entries if entry.group_id is None]
    if not ungrouped:
        return
    ordered = sorted(ungrouped, key=lambda entry: (entry.seed or 999, entry.id))
    for index, entry in enumerate(ordered):
        if len(ordered) == 2 * len(groups):
            group_index = index // 2
        else:
            group_index = index % len(groups)
        entry.group_id = groups[group_index].id
    db.flush()


def _series_result_order(
    group_entries: list[TournamentEntry],
    series_wins: dict,
) -> list[TournamentEntry] | None:
    """Order a group's entries winner-first from series_wins, or None if no match."""
    if not group_entries or not series_wins:
        return None
    group_ids = {entry.team_id for entry in group_entries}
    for wins in series_wins.values():
        if not isinstance(wins, dict) or not wins:
            continue
        slot_ids: set[int] = set()
        for raw_id in wins:
            try:
                slot_ids.add(int(raw_id))
            except (TypeError, ValueError):
                continue
        if len(slot_ids & group_ids) < 2:
            continue

        def win_count(entry: TournamentEntry) -> int:
            return int(wins.get(str(entry.team_id), wins.get(entry.team_id, 0)) or 0)

        return sorted(group_entries, key=lambda entry: (-win_count(entry), entry.seed or 999, entry.id))
    return None


# =============================================================================
# ROUND RESULTS & BRACKET COMPLETION CHECKS
# =============================================================================

def _process_round_results(db: Session, stage: TournamentStage, games: list[TournamentGame]) -> list[Team]:
    """Update series_wins / eliminations from finalized games; return series winners if applicable."""
    if stage.format in _POOL_STAGE_FORMATS or stage.format in _GROUP_STAGE_FORMATS:
        return []

    if stage.format == "best_of_series":
        config = stage.config or {}
        series_wins = config.setdefault("series_wins", {})
        series_length = _best_of_series_length(config)
        if not (config.get("matchups") or []):
            config["matchups"] = [{"games": series_length}]
        winners: list[Team] = []
        for tournament_game in games:
            game = db.get(Game, tournament_game.game_id)
            slot = tournament_game.bracket_slot or "S1"
            wins = series_wins.setdefault(slot, {str(game.home_team_id): 0, str(game.away_team_id): 0})
            winner_id = game.home_team_id if game.home_score > game.away_score else game.away_team_id
            wins[str(winner_id)] = wins.get(str(winner_id), 0) + 1
            if _series_decided(wins, series_length):
                winners.append(db.get(Team, winner_id))
        _save_stage_config(stage, config)
        return winners

    if stage.format not in _BRACKET_FORMATS:
        return []

    round_number = games[0].round_number if games else (stage.current_bracket_round or 1)
    config = stage.config or {}
    series_length = _round_series_length(config, round_number)
    series_wins = config.setdefault("series_wins", {})
    loss_counts = config.setdefault("loss_counts", {})
    loss_limit = _elimination_loss_limit(stage.format)

    for tournament_game in games:
        game = db.get(Game, tournament_game.game_id)
        slot = tournament_game.bracket_slot or _bracket_slot(round_number, 1)
        wins = series_wins.setdefault(slot, {str(game.home_team_id): 0, str(game.away_team_id): 0})
        winner_id = game.home_team_id if game.home_score > game.away_score else game.away_team_id
        loser_id = game.away_team_id if winner_id == game.home_team_id else game.home_team_id
        wins[str(winner_id)] = wins.get(str(winner_id), 0) + 1
        if _series_decided(wins, series_length):
            if _is_multi_elim_format(stage.format, config) and loss_limit is not None:
                # Plain: double/triple elim — count losses; only eliminate at the limit.
                loss_counts[str(loser_id)] = loss_counts.get(str(loser_id), 0) + 1
                if loss_counts[str(loser_id)] >= loss_limit:
                    _set_entry_status(db, stage.id, loser_id, "eliminated")
            else:
                _set_entry_status(db, stage.id, loser_id, "eliminated")

    _save_stage_config(stage, {**config, "series_wins": series_wins, "loss_counts": loss_counts})
    return []


def _pending_round_games(db: Session, tournament_games: list[TournamentGame]) -> list[TournamentGame]:
    """Return tournament games whose underlying Game row is not yet final."""
    if not tournament_games:
        return []
    game_ids = [tournament_game.game_id for tournament_game in tournament_games]
    games = {
        game.id: game
        for game in db.scalars(select(Game).where(Game.id.in_(game_ids))).all()
    }
    return [
        tournament_game
        for tournament_game in tournament_games
        if (game := games.get(tournament_game.game_id)) is not None and game.status != "final"
    ]


def _earliest_incomplete_pool_round(db: Session, stage: TournamentStage) -> int | None:
    """Lowest pool round_number that still has a non-final Game, or None if all final."""
    return db.scalar(
        select(func.min(TournamentGame.round_number))
        .join(Game, Game.id == TournamentGame.game_id)
        .where(
            and_(
                TournamentGame.stage_id == stage.id,
                Game.status != "final",
            )
        )
    )


def _round_games(db: Session, stage: TournamentStage, round_number: int) -> list[TournamentGame]:
    """Tournament games already scheduled for one pool/swiss/classic bracket round."""
    return list(
        db.scalars(
            select(TournamentGame).where(
                and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == round_number)
            )
        ).all()
    )


def _wave_pending_games(db: Session, stage: TournamentStage, wave_slots: list[str]) -> list[TournamentGame]:
    """Unplayed games still sitting on the given multi-elim wave slots."""
    if not wave_slots:
        return []
    rows = list(
        db.scalars(
            select(TournamentGame).where(
                and_(
                    TournamentGame.stage_id == stage.id,
                    TournamentGame.bracket_slot.in_(wave_slots),
                )
            )
        ).all()
    )
    return _pending_round_games(db, rows)


def multi_elim_wave_is_complete(db: Session, stage: TournamentStage, wave_index: int) -> bool:
    """True when a named multi-elim wave has no remaining playable series games."""
    from backend.sim.multi_elim_sim import _wave_complete, ensure_multi_elim_config

    if stage.status == "complete":
        return True
    config = stage.config or {}
    blueprint = ensure_multi_elim_config(db, stage)
    waves = config.get("me_waves") or blueprint.waves
    if wave_index >= len(waves):
        return stage.status == "complete"
    wave_slots = list(waves[wave_index])
    if not wave_slots:
        return stage.status == "complete"
    if _wave_pending_games(db, stage, wave_slots):
        return False
    return _wave_complete(blueprint, config, wave_slots)


def starting_tournament_round_complete(
    db: Session,
    stage: TournamentStage,
    *,
    start_bracket_round: int | None = None,
    start_wave_index: int | None = None,
) -> bool:
    """True when the round/wave that was active at milestone start has no remaining games."""
    if stage.status == "complete":
        return True
    if stage.status == "pending":
        return False
    if _is_multi_elim_format(stage.format, stage.config):
        wave_index = 0 if start_wave_index is None else int(start_wave_index)
        current_wave = int((stage.config or {}).get("me_state", {}).get("current_wave_index", 0))
        # A premature wave-index bump is not done while the starting wave still has series games.
        if not multi_elim_wave_is_complete(db, stage, wave_index):
            return False
        for prior in range(0, min(current_wave, wave_index) + 1):
            if not multi_elim_wave_is_complete(db, stage, prior):
                return False
        return True

    start_round = start_bracket_round if start_bracket_round is not None else (stage.current_bracket_round or 1)
    start_games = _round_games(db, stage, start_round)
    if stage.format in _GROUP_STAGE_FORMATS:
        if not start_games:
            return False
        return len(_pending_round_games(db, start_games)) == 0
    if not _bracket_round_complete(db, stage, start_round):
        return False
    return len(_pending_round_games(db, start_games)) == 0


def is_stage_round_complete(db: Session, stage: TournamentStage) -> bool:
    """True when the active round/wave for this stage has no remaining games to sim."""
    if stage.status == "complete":
        return True
    if stage.status == "pending":
        return False

    if _is_multi_elim_format(stage.format, stage.config):
        current_wave = int((stage.config or {}).get("me_state", {}).get("current_wave_index", 0))
        return starting_tournament_round_complete(db, stage, start_wave_index=current_wave)

    round_num = stage.current_bracket_round or 1
    return starting_tournament_round_complete(db, stage, start_bracket_round=round_num)


def _play_all_pending_pool_games(db: Session, stage: TournamentStage, *, write_logs: bool = True) -> int:
    """Simulate any pool games left scheduled (e.g. after bulk sim without per-game flush)."""
    from backend.sim.engine import build_sim_cache_for_games

    tournament_games = db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()
    pending: list[Game] = []
    for tournament_game in tournament_games:
        game = db.get(Game, tournament_game.game_id)
        if game is None or game.status == "final" or game.game_type != "tournament":
            continue
        pending.append(game)
    day_cache = build_sim_cache_for_games(db, pending)
    if pending:
        simulate_games_batch(db, pending, write_logs=write_logs, flush=False, cache=day_cache)
    if pending:
        db.flush()
    return len(pending)


def _series_wins_from_games(db: Session, stage_id: int, slot: str) -> dict[str, int]:
    """Rebuild series win totals from finalized bracket games for one slot."""
    wins: dict[str, int] = {}
    tournament_games = db.scalars(
        select(TournamentGame).where(
            and_(TournamentGame.stage_id == stage_id, TournamentGame.bracket_slot == slot)
        )
    ).all()
    for tournament_game in tournament_games:
        game = db.get(Game, tournament_game.game_id)
        if game is None or game.status != "final":
            continue
        winner_id = game.home_team_id if game.home_score > game.away_score else game.away_team_id
        wins[str(winner_id)] = wins.get(str(winner_id), 0) + 1
        loser_id = game.away_team_id if winner_id == game.home_team_id else game.home_team_id
        wins.setdefault(str(loser_id), 0)
    return wins


def _round_series_length(config: dict | None, round_number: int) -> int:
    """How many games in a bracket series for this round (from config, default 1)."""
    config = config or {}
    for spec in config.get("rounds", []):
        if spec.get("round") == round_number:
            return max(1, int(spec.get("games", 1)))
    by_round = config.get("matchups_by_round") or {}
    if round_number in by_round:
        return max(1, int(by_round[round_number]))
    if str(round_number) in by_round:
        return max(1, int(by_round[str(round_number)]))
    return max(1, int(config.get("default_games", 1)))


def _bracket_slot(round_number: int, slot_index: int) -> str:
    """Stable string key for a bracket matchup, e.g. R2-M1."""
    return f"R{round_number}-M{slot_index}"


def _round_slot_prefix(round_number: int) -> str:
    """Prefix to filter all matchup slots in one bracket round."""
    return f"R{round_number}-M"


def _slot_team_ids(wins: dict[str, int]) -> tuple[int, int]:
    """Extract the two team IDs from a series_wins slot dict."""
    team_ids = [int(team_id) for team_id in wins]
    return team_ids[0], team_ids[1]


def _series_decided(wins: dict[str, int], series_length: int) -> bool:
    """True when either side has more than half the games needed to win the series."""
    return max(wins.values()) > series_length // 2


def _series_handicap_wins(config: dict | None) -> int:
    """Opt-in head start: series wins credited to the higher seed before game one."""
    try:
        return max(0, int((config or {}).get("higher_seed_series_handicap") or 0))
    except (TypeError, ValueError):
        return 0


def _initial_series_wins(config: dict | None, higher_seed_id: int, lower_seed_id: int) -> dict[str, int]:
    """Fresh series_wins entry for a matchup; the higher seed may start ahead."""
    return {str(higher_seed_id): _series_handicap_wins(config), str(lower_seed_id): 0}


def _bracket_round_complete(db: Session, stage: TournamentStage, round_number: int) -> bool:
    """True when every series (or every game) in this bracket round is decided."""
    config = stage.config or {}
    series_length = _round_series_length(config, round_number)
    series_wins = config.get("series_wins", {})
    prefix = _round_slot_prefix(round_number)
    round_slots = [slot for slot in series_wins if slot.startswith(prefix)]
    if not round_slots:
        current_games = db.scalars(
            select(TournamentGame).where(and_(TournamentGame.stage_id == stage.id, TournamentGame.round_number == round_number))
        ).all()
        if not current_games:
            return False
        return all(db.get(Game, tournament_game.game_id).status == "final" for tournament_game in current_games)
    return all(_series_decided(series_wins[slot], series_length) for slot in round_slots)


def _collect_round_winners(db: Session, stage: TournamentStage, round_number: int) -> list[Team]:
    """List teams that won their series in the given bracket round.

    Slot order is numeric (M2 before M10) so no-reseed fixed-path pairing keeps
    feeder lanes — lexicographic sort breaks Olympics-sized brackets (SIM-399).
    """
    config = stage.config or {}
    series_wins = config.get("series_wins", {})
    prefix = _round_slot_prefix(round_number)
    winners: list[Team] = []
    for slot in sorted(series_wins, key=bracket_slot_sort_key):
        if not slot.startswith(prefix):
            continue
        wins = series_wins[slot]
        winner_id = int(max(wins, key=wins.get))
        team = db.get(Team, winner_id)
        if team is not None:
            winners.append(team)
    return winners


def _teams_advancing_from_round(db: Session, stage: TournamentStage, round_number: int) -> list[Team]:
    """Teams moving on after a round: winners plus multi-elim losers under loss limit."""
    winners = _collect_round_winners(db, stage, round_number)
    if not _is_multi_elim_format(stage.format, stage.config):
        return winners

    config = stage.config or {}
    loss_counts = config.get("loss_counts", {})
    loss_limit = _elimination_loss_limit(stage.format) or 2
    prefix = _round_slot_prefix(round_number)
    survivors: list[Team] = []
    for slot in sorted(config.get("series_wins", {}), key=bracket_slot_sort_key):
        if not slot.startswith(prefix):
            continue
        wins = config["series_wins"][slot]
        if not _series_decided(wins, _round_series_length(config, round_number)):
            continue
        home_id, away_id = _slot_team_ids(wins)
        winner_id = int(max(wins, key=wins.get))
        loser_id = away_id if winner_id == home_id else home_id
        if loss_counts.get(str(loser_id), 0) < loss_limit:
            # Plain: loser still has lives left — they stay in the losers bracket path.
            team = db.get(Team, loser_id)
            if team is not None:
                survivors.append(team)

    seen: set[int] = set()
    advancing: list[Team] = []
    for team in winners + survivors:
        if team.id not in seen:
            seen.add(team.id)
            advancing.append(team)
    return advancing


# =============================================================================
# STAGE-TO-STAGE ADVANCEMENT & TOURNAMENT FINALIZATION
# =============================================================================

def _ordered_group_entries(
    db: Session,
    stage: TournamentStage,
    stage_entries: list[TournamentEntry],
    pool_wins: dict[int, int],
    group_id: int,
) -> list[TournamentEntry]:
    """Standings order for one pool (tiebreakers for pool/swiss, wins for legacy)."""
    group_entries = [entry for entry in stage_entries if entry.group_id == group_id]
    if not group_entries:
        return []
    if stage.format in _POOL_STAGE_FORMATS | _GROUP_STAGE_FORMATS:
        return resolve_group_standings(db, stage, stage_entries, group_id=group_id)
    if stage.format == "best_of_series":
        ordered = _series_result_order(group_entries, (stage.config or {}).get("series_wins") or {})
        if ordered is not None:
            return ordered
    return sorted(group_entries, key=lambda entry: (-pool_wins[entry.team_id], entry.seed or 999))


def _stage_group_ids(stage_entries: list[TournamentEntry]) -> list[int]:
    """Distinct pool group ids on a stage, sorted."""
    return sorted({entry.group_id for entry in stage_entries if entry.group_id is not None})


def _ordered_ungrouped_stage_entries(
    db: Session,
    stage: TournamentStage,
    stage_entries: list[TournamentEntry],
    pool_wins: dict[int, int],
) -> list[TournamentEntry]:
    """One implicit pool for bracket stages whose entries have no group_id."""
    if not stage_entries:
        return []
    config = stage.config or {}
    champion_ids: set[int] = set()
    if stage.format in _BRACKET_FORMATS:
        state = config.get("me_state") or {}
        champion_ids = {
            int(value)
            for value in (state.get("champion_team_ids") or [])
            if value is not None
        }
        single = state.get("champion_team_id")
        if single is not None:
            champion_ids.add(int(single))

    status_rank = {"champion": 0, "advanced": 1, "active": 2, "eliminated": 9}

    def sort_key(entry: TournamentEntry) -> tuple[int, int, int]:
        if entry.status == "champion" or entry.team_id in champion_ids:
            rank = 0
        elif entry.status == "advanced":
            rank = 1
        else:
            rank = status_rank.get(entry.status, 8)
        return (rank, -pool_wins.get(entry.team_id, 0), entry.seed or 999)

    return sorted(stage_entries, key=sort_key)


def _winner_qualifying_entries(
    stage: TournamentStage,
    stage_entries: list[TournamentEntry],
) -> list[TournamentEntry]:
    """Teams that count as bracket winners for winner/series_winner advancement."""
    config = stage.config or {}
    by_team: dict[int, TournamentEntry] = {}
    for entry in stage_entries:
        if entry.status == "champion":
            by_team[entry.team_id] = entry

    if stage.format not in _BRACKET_FORMATS:
        return sorted(by_team.values(), key=lambda entry: (entry.seed or 999, entry.team_id))

    state = config.get("me_state") or {}
    champion_ids = {
        int(value)
        for value in (state.get("champion_team_ids") or [])
        if value is not None
    }
    single = state.get("champion_team_id")
    if single is not None:
        champion_ids.add(int(single))
    for entry in stage_entries:
        if entry.team_id in champion_ids:
            by_team.setdefault(entry.team_id, entry)

    if config.get("advance_after_round"):
        for entry in stage_entries:
            if entry.status == "advanced":
                by_team.setdefault(entry.team_id, entry)

    return sorted(by_team.values(), key=lambda entry: (entry.seed or 999, entry.team_id))


def _effective_winner_spots(stage: TournamentStage, rule_spots: int | None) -> int:
    """Honor independent mini-bracket champion counts when spots is too low."""
    spots = max(1, int(rule_spots or 1))
    if stage.format not in _BRACKET_FORMATS:
        return spots
    config = stage.config or {}
    if not _is_multi_elim_format(stage.format, config):
        return spots
    from backend.sim.multi_elim_sim import _expected_champion_count

    expected = _expected_champion_count(config)
    if expected > 1 and spots < expected:
        return expected
    return spots


def _advance_stage_entries(db: Session, stage: TournamentStage) -> None:
    """Copy qualifying teams from a finished stage into the next per advancement rules."""
    rules = db.scalars(select(TournamentAdvancementRule).where(TournamentAdvancementRule.from_stage_id == stage.id)).all()
    if not rules:
        return

    if stage.format == "best_of_series":
        _ensure_best_of_series_groups(db, stage)

    stage_entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    pool_wins = _pool_stage_wins(db, stage.id)
    # Track entries created in this call before flush so multi-rule advances
    # (e.g. World Cup stage-2 ranks 2–9 → stage 3) keep unique bracket seeds.
    pending_target_entries: dict[int, list[TournamentEntry]] = defaultdict(list)

    for rule in rules:
        to_stage = db.get(TournamentStage, rule.to_stage_id)
        if to_stage is None:
            continue
        selected: list[TournamentEntry] = []
        selected_with_rank: list[tuple[TournamentEntry, int]] = []
        if rule.qualifier_type == "top_n":
            if rule.from_group_id is None:
                group_ids = _stage_group_ids(stage_entries)
                if not group_ids:
                    ordered = _ordered_ungrouped_stage_entries(db, stage, stage_entries, pool_wins)
                    for pool_rank, entry in enumerate(ordered[: rule.spots], start=1):
                        selected.append(entry)
                        selected_with_rank.append((entry, pool_rank))
                else:
                    # Plain: top N from every pool separately (e.g. top 2 per group).
                    for group_id in group_ids:
                        ordered = _ordered_group_entries(db, stage, stage_entries, pool_wins, group_id)
                        for pool_rank, entry in enumerate(ordered[: rule.spots], start=1):
                            selected.append(entry)
                            selected_with_rank.append((entry, pool_rank))
            else:
                ordered = _ordered_group_entries(db, stage, stage_entries, pool_wins, rule.from_group_id)
                for pool_rank, entry in enumerate(ordered[: rule.spots], start=1):
                    selected.append(entry)
                    selected_with_rank.append((entry, pool_rank))
        elif rule.qualifier_type == "rank_n":
            # Plain: take exactly the Nth-place team from each pool (e.g. 3rd place wildcard).
            rank = max(1, rule.spots)
            if rule.from_group_id is None:
                group_ids = _stage_group_ids(stage_entries)
                if not group_ids:
                    ordered = _ordered_ungrouped_stage_entries(db, stage, stage_entries, pool_wins)
                    if len(ordered) >= rank:
                        entry = ordered[rank - 1]
                        selected.append(entry)
                        selected_with_rank.append((entry, rank))
                else:
                    for group_id in group_ids:
                        ordered = _ordered_group_entries(db, stage, stage_entries, pool_wins, group_id)
                        if len(ordered) >= rank:
                            entry = ordered[rank - 1]
                            selected.append(entry)
                            selected_with_rank.append((entry, rank))
            else:
                ordered = _ordered_group_entries(db, stage, stage_entries, pool_wins, rule.from_group_id)
                if len(ordered) >= rank:
                    entry = ordered[rank - 1]
                    selected.append(entry)
                    selected_with_rank.append((entry, rank))
        elif rule.qualifier_type in {"winner", "series_winner"}:
            champions = _winner_qualifying_entries(stage, stage_entries)
            effective_spots = _effective_winner_spots(stage, rule.spots)
            selected = champions[:effective_spots]
            selected_with_rank = [(entry, index) for index, entry in enumerate(selected, start=1)]
        elif rule.qualifier_type == "round_winners":
            round_number = max(1, int(rule.spots or 1))
            winner_teams = _collect_round_winners(db, stage, round_number)
            winner_ids = {team.id for team in winner_teams}
            selected = [entry for entry in stage_entries if entry.team_id in winner_ids]
            if not selected and stage.format in _BRACKET_FORMATS and (stage.config or {}).get("advance_after_round"):
                selected = [entry for entry in stage_entries if entry.status == "advanced"]
            selected_with_rank = [(entry, entry.seed or 999) for entry in selected]
        elif rule.qualifier_type == "race_qualified":
            if rule.from_group_id is None:
                group_ids = _stage_group_ids(stage_entries)
                if not group_ids:
                    ordered = _race_qualified_entries(db, stage, stage_entries)
                    for pool_rank, entry in enumerate(ordered, start=1):
                        selected.append(entry)
                        selected_with_rank.append((entry, pool_rank))
                else:
                    for group_id in group_ids:
                        ordered = _race_qualified_entries(db, stage, stage_entries, group_id=group_id)
                        for pool_rank, entry in enumerate(ordered, start=1):
                            selected.append(entry)
                            selected_with_rank.append((entry, pool_rank))
            else:
                ordered = _race_qualified_entries(db, stage, stage_entries, group_id=rule.from_group_id)
                for pool_rank, entry in enumerate(ordered, start=1):
                    selected.append(entry)
                    selected_with_rank.append((entry, pool_rank))
        else:
            selected = stage_entries[: rule.spots]

        bracket_seeds: dict[int, int] = {}
        to_config = to_stage.config or {}
        existing_target_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == to_stage.id)).all()
        )
        existing_target_entries.extend(pending_target_entries.get(to_stage.id, []))
        bracket_start_seed = 1
        if existing_target_entries and to_stage.format in _SEEDABLE_ADVANCE_FORMATS:
            bracket_start_seed = max((entry.seed or 0 for entry in existing_target_entries), default=0) + 1
        if (
            to_stage.format in _BRACKET_FORMATS
            and rule.qualifier_type == "top_n"
            and selected_with_rank
        ):
            # Plain: map pool finish places to bracket seeds (e.g. 1A vs 2B cross-pool).
            bracket_seeds = assign_bracket_seeds_from_advances(
                db,
                from_stage=stage,
                to_stage=to_stage,
                selected_with_rank=selected_with_rank,
                config=to_config,
                start_seed=bracket_start_seed,
            )
            _save_stage_config(to_stage, to_config)
        elif (
            to_stage.format in _BRACKET_FORMATS
            and selected_with_rank
            and to_config.get("pairing") == "cross_group_play_in"
        ):
            # Plain: Euro play-in / dual-pool stages keep pool ranks as seeds and
            # need source group letters for reverse cross-group pairing + labels.
            record_pool_ranks_in_config(to_config, selected_with_rank)
            record_pool_groups_in_config(db, to_config, selected_with_rank)
            _save_stage_config(to_stage, to_config)
        elif (
            to_stage.format in _BRACKET_FORMATS
            and rule.qualifier_type == "round_winners"
            and selected
            and to_config.get("winners_seeds")
            and to_config.get("entry_by_finish")
        ):
            # Plain: play-in / prior-round winners enter the losers band of a split bracket.
            winners_seeds = max(1, int(to_config.get("winners_seeds") or 1))
            next_seed = max(winners_seeds + 1, bracket_start_seed)
            ordered = sorted(selected, key=lambda entry: entry.seed or 999)
            for entry in ordered:
                bracket_seeds[entry.team_id] = next_seed
                next_seed += 1
            if selected_with_rank:
                record_pool_ranks_in_config(to_config, selected_with_rank)
                _save_stage_config(to_stage, to_config)
        elif selected_with_rank and to_stage.format in _SEEDABLE_ADVANCE_FORMATS:
            # Plain: seed within finish-place bands for rank_n→bracket and pool→pool advances.
            from backend.sim.bracket_seeding import _last_round_seed_map, _rng_for_stage

            seeding = parse_bracket_seeding_config(to_config)
            bracket_seeds = _last_round_seed_map(
                db,
                stage,
                to_stage,
                selected_with_rank,
                start_seed=bracket_start_seed,
                rng=_rng_for_stage(stage, to_stage),
                shuffle_within_band=seeding.shuffle_within_band,
                order_band_by_stage_record=seeding.order_band_by_stage_record,
            )
            if to_stage.format in _BRACKET_FORMATS:
                record_pool_ranks_in_config(to_config, selected_with_rank)
                _save_stage_config(to_stage, to_config)

        existing_target_team_ids = {entry.team_id for entry in existing_target_entries}
        pool_rank_by_team = {entry.team_id: rank for entry, rank in selected_with_rank}

        for entry in selected:
            # Plain: mark the source entry as advanced so panels show ADVANCED, not eliminated.
            if entry.status == "active":
                entry.status = "advanced"
            if entry.team_id in existing_target_team_ids:
                continue
            seed = bracket_seeds.get(
                entry.team_id,
                pool_rank_by_team.get(entry.team_id, entry.seed),
            )
            new_entry = TournamentEntry(
                tournament_id=to_stage.tournament_id,
                stage_id=to_stage.id,
                group_id=rule.to_group_id,
                team_id=entry.team_id,
                seed=seed,
                status="active",
            )
            if not copy_official_elo_snapshot(entry, new_entry):
                tournament = db.get(Tournament, to_stage.tournament_id)
                if tournament is not None and tournament.team_source == "national":
                    official = rating_lookup_at_event_start(db, tournament)
                    apply_official_elo_snapshot(
                        new_entry,
                        rating_for_team(db, db.get(Team, entry.team_id), lookup=official),
                    )
            db.add(new_entry)
            pending_target_entries[to_stage.id].append(new_entry)
            existing_target_team_ids.add(entry.team_id)

    # SIM-568: a finished qualifying tiebreaker wave unlocks the ties waiting on it.
    from backend.sim.berth_backfill import activate_waiting_tiebreakers

    activate_waiting_tiebreakers(db, stage)


def _crown_final_pool_champion_if_needed(db: Session, tournament: Tournament) -> None:
    """Persist table-leader champion on a completed pool final stage (SIM-446)."""
    from backend.tournament_champions import (
        is_pool_like_stage,
        ordered_pool_stage_entries,
        tournament_final_stage,
    )

    final = tournament_final_stage(db, tournament.id)
    if final is None or final.status != "complete" or not is_pool_like_stage(final):
        return
    if db.scalar(
        select(TournamentEntry.id).where(
            and_(TournamentEntry.stage_id == final.id, TournamentEntry.status == "champion")
        )
    ):
        return
    ordered = ordered_pool_stage_entries(db, final)
    if not ordered or ordered[0].team_id is None:
        return
    _mark_stage_champion(db, final, db.get(Team, ordered[0].team_id))


def _finalize_tournament_if_needed(db: Session, stage: TournamentStage) -> None:
    """Mark tournament complete when all stages done; sync downstream qualifier spots."""
    tournament = db.get(Tournament, stage.tournament_id)
    if tournament is None:
        return
    # Plain: flush so this stage's just-set "complete" is visible to the query below.
    db.flush()
    incomplete = db.scalars(
        select(TournamentStage).where(and_(TournamentStage.tournament_id == tournament.id, TournamentStage.status != "complete"))
    ).all()
    if not incomplete:
        if (getattr(tournament, "family_key", None) or "") == "wbl" and int(
            getattr(tournament, "family_tier", 0) or 0
        ) == 1:
            from backend.wbl import crown_conference_i_table_champion

            crown_conference_i_table_champion(db, tournament)
        _crown_final_pool_champion_if_needed(db, tournament)
        tournament.status = "complete"
        sync_qualifier_spots_for_source_tournament(db, tournament.id)
        if tournament.team_source == "national":
            from backend.legacy_ranking import award_tournament_placement_pot

            award_tournament_placement_pot(db, tournament)
        from backend.almanac import write_tournament_almanac
        from backend.record_books import update_tournament_record_book

        write_tournament_almanac(db, tournament.id)
        update_tournament_record_book(db, tournament.id)
        from backend.storylines import close_tournament_storylines

        close_tournament_storylines(db, tournament.id)
        if tournament.age_band:
            from backend.sim.youth_tournaments import apply_draft_stock_nudges

            apply_draft_stock_nudges(db, tournament)


def _mark_stage_champion(db: Session, stage: TournamentStage, team: Team | None) -> None:
    """Set the winning team's TournamentEntry status to champion."""
    if team is None:
        return
    _set_entry_status(db, stage.id, team.id, "champion")


def _finalize_bracket_stage_entries(db: Session, stage: TournamentStage) -> None:
    """Mark all non-champion active entries eliminated after bracket stage ends."""
    if stage.format not in _BRACKET_FORMATS and stage.format != "best_of_series":
        return
    entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
    for entry in entries:
        if entry.status == "champion":
            continue
        if entry.status == "active":
            entry.status = "eliminated"


def _set_entry_status(db: Session, stage_id: int, team_id: int, status: str) -> None:
    """Update one team's entry status (active, eliminated, champion) in a stage."""
    entry = db.scalar(
        select(TournamentEntry).where(and_(TournamentEntry.stage_id == stage_id, TournamentEntry.team_id == team_id))
    )
    if entry is not None:
        entry.status = status


# =============================================================================
# REPAIR & MAINTENANCE UTILITIES
# =============================================================================

def _multi_elim_wave_slot_is_blocked(
    slot_key: str,
    slot_teams: dict[str, list],
    slot_winners: dict[str, int],
    *,
    config: dict | None = None,
    blueprint=None,
) -> bool:
    """True only when a wave slot has no participants and no recorded winner."""
    from backend.sim.multi_elim_sim import (
        is_full_split_vacated_winners_slot,
        is_unused_grand_final_reset_slot,
        is_unused_triple_elim_gf_slot,
        is_vacated_loser_slot,
        play_in_vacated_loser_slot,
        _full_split_empty_winners_opener,
    )

    if blueprint is not None:
        if is_vacated_loser_slot(slot_key, blueprint, config, slot_teams=slot_teams):
            return False
        if config is not None and _full_split_empty_winners_opener(slot_key, blueprint, config):
            return False
        if config is not None and is_full_split_vacated_winners_slot(slot_key, blueprint, config):
            return False
        if is_unused_grand_final_reset_slot(slot_key, blueprint, config):
            return False
        if is_unused_triple_elim_gf_slot(slot_key, blueprint, config):
            return False
    elif play_in_vacated_loser_slot(slot_key, config, slot_teams=slot_teams):
        return False
    if slot_key in slot_winners:
        return False
    teams = slot_teams.get(slot_key)
    if not teams:
        return True
    team_a, team_b = teams[0], teams[1]
    if team_a is not None and team_b is not None:
        return False
    # Bye/play-in slots legitimately have one side unset until feeders resolve.
    if team_a is not None or team_b is not None:
        return False
    return True


def sync_advanced_entry_statuses(db: Session) -> bool:
    """Mark entries advanced once their team is entered in a later stage.

    Heals play-in winners and pool qualifiers whose source-stage entries were
    left active or wrongly flipped to eliminated: a team entered in any later
    stage of the same tournament advanced from this one by definition.
    """
    changed = False
    stages_by_tournament: dict[int, list[TournamentStage]] = defaultdict(list)
    for stage in db.scalars(select(TournamentStage)).all():
        stages_by_tournament[stage.tournament_id].append(stage)

    for stages in stages_by_tournament.values():
        for stage in stages:
            if stage.status != "complete":
                continue
            later_stage_ids = [row.id for row in stages if row.stage_number > stage.stage_number]
            if not later_stage_ids:
                continue
            advanced_team_ids = set(
                db.scalars(
                    select(TournamentEntry.team_id).where(TournamentEntry.stage_id.in_(later_stage_ids))
                ).all()
            )
            if not advanced_team_ids:
                continue
            entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
            for entry in entries:
                # Intermediate multi-elim bracket winners are marked champion;
                # once they appear in a later stage they advanced, not claimed
                # the overall tournament title.
                if entry.team_id in advanced_team_ids and entry.status in {
                    "active",
                    "eliminated",
                    "champion",
                }:
                    entry.status = "advanced"
                    changed = True

    # SIM-446: crown table leaders on completed pool finals that never wrote champion.
    from backend.tournament_champions import is_pool_like_stage, tournament_final_stage

    for tournament in db.scalars(select(Tournament).where(Tournament.status == "complete")).all():
        final = tournament_final_stage(db, tournament.id)
        if final is None or not is_pool_like_stage(final) or final.status != "complete":
            continue
        already = db.scalar(
            select(TournamentEntry.id).where(
                and_(TournamentEntry.stage_id == final.id, TournamentEntry.status == "champion")
            )
        )
        if already is not None:
            continue
        _crown_final_pool_champion_if_needed(db, tournament)
        crowned = db.scalar(
            select(TournamentEntry.id).where(
                and_(TournamentEntry.stage_id == final.id, TournamentEntry.status == "champion")
            )
        )
        if crowned is not None:
            changed = True

    if changed:
        db.flush()
    return changed


def _classic_se_slot_round(slot: str) -> int | None:
    """Parse R{n}-M{m} → n; return None for multi-elim / best-of slots."""
    text = str(slot or "")
    if not text.startswith("R") or "-M" not in text:
        return None
    try:
        return int(text.split("-M", 1)[0][1:])
    except (TypeError, ValueError):
        return None


def _classic_se_slot_team_ids(wins: dict | None, meta: dict | None) -> set[int]:
    """Team IDs referenced by a classic SE series_wins / slot_meta pair."""
    team_ids: set[int] = set()
    for raw in (wins or {}):
        try:
            team_ids.add(int(raw))
        except (TypeError, ValueError):
            continue
    for key in ("higher_seed_id", "lower_seed_id"):
        value = (meta or {}).get(key)
        if value is None:
            continue
        try:
            team_ids.add(int(value))
        except (TypeError, ValueError):
            continue
    return team_ids


def scrub_classic_single_elim_ghost_state(
    config: dict,
    entry_team_ids: set[int],
    *,
    entry_count: int | None = None,
) -> bool:
    """Drop series_wins/slot_meta outsiders and sync team_count to the live field.

    Classic SE only: leftover cloned slots (wrong teams or inflated rounds) make
    preview/scheduling show ghost clubs and mislabel QF/SF tabs on a 4-team field.
    """
    changed = False
    entrant_ids = {int(team_id) for team_id in entry_team_ids}
    resolved_count = int(entry_count) if entry_count is not None else len(entrant_ids)
    authored = int(config.get("team_count") or 0)
    if resolved_count > 0 and authored != resolved_count:
        config["team_count"] = resolved_count
        changed = True

    max_rounds = (
        _single_elim_total_rounds(config, entry_count=resolved_count) if resolved_count >= 2 else 0
    )
    series_wins = dict(config.get("series_wins") or {})
    slot_meta = dict(config.get("slot_meta") or {})

    def _drop_slot(slot: str) -> None:
        nonlocal changed
        if slot in series_wins:
            series_wins.pop(slot, None)
            changed = True
        if slot in slot_meta:
            slot_meta.pop(slot, None)
            changed = True

    for slot in list(series_wins.keys()) + [key for key in slot_meta if key not in series_wins]:
        wins = series_wins.get(slot) or {}
        meta = slot_meta.get(slot) or {}
        round_number = _classic_se_slot_round(slot)
        referenced = _classic_se_slot_team_ids(wins, meta)
        if entrant_ids and referenced and not referenced.issubset(entrant_ids):
            _drop_slot(slot)
            continue
        if max_rounds and round_number is not None and round_number > max_rounds:
            _drop_slot(slot)

    if series_wins:
        config["series_wins"] = series_wins
    elif "series_wins" in config:
        config.pop("series_wins", None)
        changed = True
    if slot_meta:
        config["slot_meta"] = slot_meta
    elif "slot_meta" in config:
        config.pop("slot_meta", None)
        changed = True
    return changed


def sync_single_elim_entry_statuses(db: Session) -> bool:
    """Rebuild classic SE statuses from decided series_wins; scrub ghost slots.

    Mirrors multi-elim sync for classic single-elim (no me_slots): series losers
    become eliminated, survivors stay active mid-bracket, and on a complete stage
    the final decided series winner is champion.
    """
    changed = False
    stages = db.scalars(select(TournamentStage).where(TournamentStage.format == "single_elim")).all()
    for stage in stages:
        config = dict(stage.config or {})
        # Independent / me_slots SE is handled by sync_multi_elim_entry_statuses.
        if _is_multi_elim_format(stage.format, config) or config.get("me_slots"):
            continue

        entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        )
        if not entries:
            continue

        entry_team_ids = {entry.team_id for entry in entries if entry.team_id is not None}
        if scrub_classic_single_elim_ghost_state(
            config, entry_team_ids, entry_count=len(entries)
        ):
            _save_stage_config(stage, config)
            changed = True

        series_wins = config.get("series_wins") or {}
        eliminated: set[int] = set()
        final_winner_id: int | None = None
        max_decided_round = 0

        for slot, wins in series_wins.items():
            round_number = _classic_se_slot_round(slot)
            if round_number is None or not wins:
                continue
            series_length = _round_series_length(config, round_number)
            if not _series_decided(wins, series_length):
                continue
            entrant_wins = {
                int(team_id): int(win_count)
                for team_id, win_count in wins.items()
                if int(team_id) in entry_team_ids
            }
            if not entrant_wins:
                continue
            winner_id = max(entrant_wins.items(), key=lambda item: item[1])[0]
            for team_id in entrant_wins:
                if team_id != winner_id:
                    eliminated.add(team_id)
            if round_number >= max_decided_round:
                max_decided_round = round_number
                final_winner_id = winner_id

        expected_final_round = _single_elim_total_rounds(config, entry_count=len(entries))
        stage_complete = stage.status == "complete"
        # Prefer the expected final-round winner when that series is decided.
        if stage_complete and expected_final_round >= 1:
            final_prefix = _round_slot_prefix(expected_final_round)
            final_slots = [
                slot
                for slot, wins in series_wins.items()
                if str(slot).startswith(final_prefix)
                and _series_decided(wins, _round_series_length(config, expected_final_round))
            ]
            if final_slots:
                wins = series_wins[final_slots[0]]
                entrant_wins = {
                    int(team_id): int(win_count)
                    for team_id, win_count in wins.items()
                    if int(team_id) in entry_team_ids
                }
                if entrant_wins:
                    final_winner_id = max(entrant_wins.items(), key=lambda item: item[1])[0]

        for entry in entries:
            if entry.status == "advanced":
                continue
            team_id = entry.team_id
            if stage_complete:
                if final_winner_id is not None and team_id == final_winner_id:
                    if entry.status != "champion":
                        entry.status = "champion"
                        changed = True
                elif entry.status != "eliminated":
                    entry.status = "eliminated"
                    changed = True
                continue

            if team_id in eliminated:
                if entry.status != "eliminated":
                    entry.status = "eliminated"
                    changed = True
            elif entry.status in {"eliminated", "champion"}:
                # Stale badge from a rewound / repaired bracket.
                entry.status = "active"
                changed = True

    if changed:
        db.flush()
    return changed


def repair_club_postseason_series_configs(db: Session) -> bool:
    """Fix user-created club playoffs with wrong team_count / bye / series length.

    Safe for in-progress and wrongly-completed short finals:
    - Sync team_count to entry count and clear impossible play_in_byes
    - Map default_games into best_of_series matchups / single_elim rounds
    - Re-open CPBL-style one-game "complete" BoN finals and schedule the next game
    - Initialize empty single-elim brackets that never scheduled due to bye bugs
    - Re-open ghost-complete editions that cloned prior-year series_wins with no games
    """
    from backend.sim.postseason_entries import LEAGUE_SOURCED_TYPES
    from backend.tournament_recurrence import strip_stage_runtime_config

    changed = False
    tournaments = db.scalars(
        select(Tournament).where(
            Tournament.type.in_(tuple(LEAGUE_SOURCED_TYPES)),
            Tournament.team_source == "club",
        )
    ).all()
    for tournament in tournaments:
        stages = db.scalars(
            select(TournamentStage)
            .where(TournamentStage.tournament_id == tournament.id)
            .order_by(TournamentStage.stage_number)
        ).all()
        for stage in stages:
            entries = list(
                db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
            )
            entry_count = len(entries)
            if entry_count < 2:
                continue
            config = dict(stage.config or {})
            stage_changed = False

            authored = int(config.get("team_count") or 0)
            if authored and authored < entry_count:
                config["team_count"] = entry_count
                stage_changed = True
            elif not authored:
                config["team_count"] = entry_count
                stage_changed = True

            play_in_byes = int(config.get("play_in_byes") or 0)
            if play_in_byes > 0:
                non_bye = entry_count - play_in_byes
                if play_in_byes >= entry_count or non_bye < 2:
                    config.pop("play_in_byes", None)
                    stage_changed = True
                else:
                    from backend.sim.multi_elim_bracket import bracket_size_for

                    if bracket_size_for(entry_count) == entry_count:
                        config.pop("play_in_byes", None)
                        stage_changed = True

            if stage.format == "best_of_series":
                series_length = _best_of_series_length(config)
                matchups = config.get("matchups") or []
                if not matchups or int((matchups[0] or {}).get("games") or 0) != series_length:
                    config["matchups"] = [{"games": series_length}]
                    config["default_games"] = series_length
                    stage_changed = True
            elif stage.format == "single_elim":
                series = int(
                    config.get("default_games")
                    or ((config.get("rounds") or [{}])[0].get("games") if config.get("rounds") else 0)
                    or 7
                )
                if series in {1, 3, 5, 7}:
                    if int(config.get("default_games") or 0) != series:
                        config["default_games"] = series
                        stage_changed = True
                    if not config.get("rounds"):
                        round_count = max(1, int(math.ceil(math.log2(max(2, entry_count)))))
                        config["rounds"] = [
                            {"round": round_number, "games": series}
                            for round_number in range(1, round_count + 1)
                        ]
                        stage_changed = True

            game_count = db.scalar(
                select(func.count(TournamentGame.id)).where(TournamentGame.stage_id == stage.id)
            ) or 0

            # Ghost-complete: status=complete, zero games, leftover series_wins from a
            # prior-season clone. Re-open, strip runtime state, and resim the series.
            if (
                stage.format in {"best_of_series", "single_elim", "double_elim", "triple_elim"}
                and stage.status == "complete"
                and game_count == 0
            ):
                config = strip_stage_runtime_config(config)
                stage.current_bracket_round = None
                stage.status = "pending"
                tournament.status = "in_progress"
                for entry in entries:
                    entry.status = "active"
                _save_stage_config(stage, config)
                initialize_stage(db, stage.id)
                for _ in range(64):
                    db.refresh(stage)
                    if stage.status == "complete":
                        break
                    simulate_bracket_round(db, stage.id, write_logs=False)
                db.refresh(stage)
                if stage.status == "complete":
                    _finalize_bracket_stage_entries(db, stage)
                    _finalize_tournament_if_needed(db, stage)
                changed = True
                continue

            # Wrongly completed best-of finals that stopped after game 1.
            if (
                stage.format == "best_of_series"
                and stage.status == "complete"
                and game_count > 0
                and not _best_of_series_complete(config)
            ):
                stage.status = "in_progress"
                if tournament.status == "complete":
                    tournament.status = "in_progress"
                for entry in entries:
                    if entry.status in {"champion", "eliminated"}:
                        entry.status = "active"
                stage_changed = True
                _save_stage_config(stage, config)
                _initialize_series_round(db, stage, stage.current_bracket_round or 1)
                changed = True
                continue

            if stage_changed:
                _save_stage_config(stage, config)
                changed = True

            # Empty in-progress single-elim brackets (e.g. ESL with bye bug).
            if (
                stage.format == "single_elim"
                and stage.status in {"pending", "in_progress"}
                and game_count == 0
                and not (config.get("series_wins") or {})
            ):
                if stage.status == "pending":
                    initialize_stage(db, stage.id)
                else:
                    _ensure_play_in_byes(config, entry_count)
                    _save_stage_config(stage, config)
                    _initialize_bracket_round(db, stage, stage.current_bracket_round or 1)
                changed = True

            # Stages already complete with games, but tournament stuck in_progress
            # (e.g. prior ghost repair finished the stage without finalizing).
            if stage.status == "complete" and tournament.status == "in_progress" and game_count > 0:
                _finalize_bracket_stage_entries(db, stage)
                _finalize_tournament_if_needed(db, stage)
                if tournament.status == "complete":
                    changed = True
    if changed:
        db.flush()
    return changed


def _expected_destination_entry_count(
    from_stage: TournamentStage,
    rule: TournamentAdvancementRule,
    to_stage: TournamentStage,
) -> int:
    """How many dest entries this complete source should have produced."""
    dest_config = to_stage.config or {}
    dest_n = int(dest_config.get("team_count") or 0)
    dest_brackets = int(dest_config.get("independent_bracket_count") or 0)
    dest_tpb = int(dest_config.get("teams_per_bracket") or 0)
    if dest_brackets > 1 and dest_tpb:
        dest_n = dest_brackets * dest_tpb

    if rule.qualifier_type in {"winner", "series_winner"}:
        source_n = _effective_winner_spots(from_stage, rule.spots)
    else:
        source_n = max(1, int(rule.spots or 0))
        from_config = from_stage.config or {}
        if (
            rule.qualifier_type == "top_n"
            and int(from_config.get("independent_bracket_count") or 0) > 1
        ):
            from backend.sim.multi_elim_sim import _expected_champion_count

            source_n = max(source_n, _expected_champion_count(from_config))
        # SIM-408: null from_group top_n means top N from *each* pool (e.g. 2×2 → Final Four 4).
        if rule.qualifier_type == "top_n" and rule.from_group_id is None:
            group_count = _authored_or_live_group_count(from_stage)
            if group_count > 1:
                source_n = max(1, int(rule.spots or 0)) * group_count
        elif rule.qualifier_type == "rank_n" and rule.from_group_id is None:
            group_count = _authored_or_live_group_count(from_stage)
            if group_count > 1:
                source_n = group_count

    if dest_n > 0:
        return min(source_n, dest_n) if source_n else dest_n
    return source_n


def _authored_or_live_group_count(stage: TournamentStage) -> int:
    """Count pools from live entries, else authored config.groups."""
    from sqlalchemy.orm import object_session

    db = object_session(stage)
    if db is not None:
        entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        )
        live = len(_stage_group_ids(entries))
        if live > 0:
            return live
    groups = list((stage.config or {}).get("groups") or [])
    named = [group for group in groups if (group.get("name") if isinstance(group, dict) else None)]
    return len(named) if named else len(groups)


def heal_waiting_bracket_stage(db: Session, stage: TournamentStage) -> bool:
    """Fill / schedule a bracket stage stuck waiting on prior-stage advancement (SIM-408).

    Used when calendar hits an empty Final Four mid-session (repair_database skipped)
    or when a ghost-complete dest was reopened but never scheduled.
    """
    if stage.format not in (_BRACKET_FORMATS | frozenset({"best_of_series"})):
        return False

    changed = False
    inbound = list(
        db.scalars(
            select(TournamentAdvancementRule).where(TournamentAdvancementRule.to_stage_id == stage.id)
        ).all()
    )
    for rule in inbound:
        from_stage = db.get(TournamentStage, rule.from_stage_id)
        if from_stage is None or from_stage.status != "complete":
            continue
        entry_count = (
            db.scalar(select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == stage.id))
            or 0
        )
        expected = _expected_destination_entry_count(from_stage, rule, stage)
        underfilled = expected > 0 and entry_count < expected
        if entry_count == 0 or underfilled:
            for entry in db.scalars(
                select(TournamentEntry).where(TournamentEntry.stage_id == from_stage.id)
            ):
                if entry.status in {"eliminated", "champion"}:
                    entry.status = "active"
            _advance_stage_entries(db, from_stage)
            changed = True
            db.flush()

    entry_count = (
        db.scalar(select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == stage.id)) or 0
    )
    game_count = (
        db.scalar(select(func.count(TournamentGame.id)).where(TournamentGame.stage_id == stage.id)) or 0
    )
    tournament = db.get(Tournament, stage.tournament_id)

    if stage.status == "complete" and game_count == 0:
        stage.status = "pending"
        stage.current_bracket_round = None
        if tournament is not None and tournament.status == "complete":
            tournament.status = "in_progress"
        for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)):
            if entry.status in {"eliminated", "champion"}:
                entry.status = "active"
        changed = True
        db.flush()
        entry_count = (
            db.scalar(select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == stage.id))
            or 0
        )

    if entry_count >= 2 and game_count == 0:
        if stage.status == "complete":
            stage.status = "pending"
            stage.current_bracket_round = None
            changed = True
        if tournament is not None and tournament.status == "complete":
            tournament.status = "in_progress"
            changed = True
        # Force pending so initialize_stage always schedules R1 (in_progress+0 games soft-lock).
        if stage.status != "pending":
            stage.status = "pending"
            stage.current_bracket_round = None
        db.flush()
        initialize_stage(db, stage.id)
        changed = True
        db.flush()

    if changed:
        db.flush()
    return changed


def repair_best_of_series_group_advancement(db: Session) -> bool:
    """Repair finished stages that never populated the next stage (incl. ghost-empty dest).

    Covers parallel best-of series missing ``group_id`` (Olympic WC 3rd-place playoffs)
    and any complete source whose advancement rules left the destination empty.
    """
    changed = False

    bos_stages = db.scalars(
        select(TournamentStage).where(
            TournamentStage.format == "best_of_series",
            TournamentStage.status == "complete",
        )
    ).all()
    for stage in bos_stages:
        rules = list(
            db.scalars(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == stage.id
                )
            ).all()
        )
        if not rules or not _best_of_series_complete(stage.config or {}):
            continue
        before_groups = {
            entry.id: entry.group_id
            for entry in db.scalars(
                select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)
            )
        }
        _ensure_best_of_series_groups(db, stage)
        after_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id))
        )
        if any(entry.group_id != before_groups.get(entry.id) for entry in after_entries):
            changed = True

    complete_stages = db.scalars(
        select(TournamentStage).where(TournamentStage.status == "complete")
    ).all()
    for stage in complete_stages:
        rules = list(
            db.scalars(
                select(TournamentAdvancementRule).where(
                    TournamentAdvancementRule.from_stage_id == stage.id
                )
            ).all()
        )
        if not rules:
            continue
        if stage.format == "best_of_series" and not _best_of_series_complete(stage.config or {}):
            continue

        needs_advance = False
        dests_to_unseed: list[TournamentStage] = []
        for rule in rules:
            to_stage = db.get(TournamentStage, rule.to_stage_id)
            if to_stage is None:
                continue
            entry_count = db.scalar(
                select(func.count(TournamentEntry.id)).where(TournamentEntry.stage_id == to_stage.id)
            ) or 0
            game_count = db.scalar(
                select(func.count(TournamentGame.id)).where(TournamentGame.stage_id == to_stage.id)
            ) or 0
            if game_count > 0:
                continue
            expected = _expected_destination_entry_count(stage, rule, to_stage)
            underfilled = expected > 0 and entry_count < expected
            # SIM-408: ghost-complete dest (0 games, status complete) even when
            # entry count already matches — e.g. repair filled Final Four after
            # calendar had already marked the empty SE stage complete.
            ghost_complete = to_stage.status == "complete"
            if entry_count == 0 or underfilled or ghost_complete:
                needs_advance = True
                if to_stage.status == "complete":
                    to_stage.status = "pending"
                    to_stage.current_bracket_round = None
                    tournament = db.get(Tournament, to_stage.tournament_id)
                    if tournament is not None and tournament.status == "complete":
                        tournament.status = "in_progress"
                    changed = True
                if entry_count > 0:
                    dests_to_unseed.append(to_stage)

        if not needs_advance:
            continue

        source_entries = list(
            db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id))
        )
        for entry in source_entries:
            if entry.status in {"eliminated", "champion"}:
                entry.status = "active"
                changed = True

        _advance_stage_entries(db, stage)
        for to_stage in dests_to_unseed:
            dest_config = dict(to_stage.config or {})
            me_state = dict(dest_config.get("me_state") or {})
            if me_state.get("seeded"):
                me_state["seeded"] = False
                me_state["slot_teams"] = {}
                me_state["slot_winners"] = {}
                dest_config["me_state"] = me_state
                dest_config.pop("series_wins", None)
                dest_config.pop("loss_counts", None)
                to_stage.status = "pending"
                to_stage.current_bracket_round = None
                _save_stage_config(to_stage, dest_config)
        changed = True

    if changed:
        db.flush()
    return changed


def repair_stuck_bracket_stages(db: Session) -> bool:
    """Fix duplicate bracket seeds and reset multi-elim stages that cannot advance."""
    from backend.sim.multi_elim_bracket import load_blueprint_from_config
    from backend.sim.group_tiebreakers import resolve_group_standings
    from backend.sim.multi_elim_sim import sync_multi_elim_entry_statuses

    changed = sync_multi_elim_entry_statuses(db)
    # Plain: mark advancers first so the single-elim sync cannot eliminate them.
    changed = sync_advanced_entry_statuses(db) or changed
    changed = sync_single_elim_entry_statuses(db) or changed
    stages = db.scalars(
        select(TournamentStage).where(TournamentStage.format.in_(_BRACKET_FORMATS))
    ).all()
    for stage in stages:
        entries = db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all()
        if not entries:
            continue

        seed_values = [entry.seed for entry in entries if entry.seed is not None]
        duplicate_seeds = len(seed_values) != len(set(seed_values))
        expected = int((stage.config or {}).get("team_count") or len(entries))
        missing_high_seeds = expected > 0 and any(
            seed not in seed_values for seed in range(max(expected - 3, 1), expected + 1)
        )
        # Dual-pool reverse pairings intentionally reuse pool ranks (two "1"s, etc.).
        if (stage.config or {}).get("pairing") == "cross_group_play_in":
            duplicate_seeds = False
            missing_high_seeds = False

        game_count = db.scalar(
            select(func.count(TournamentGame.id)).where(TournamentGame.stage_id == stage.id)
        ) or 0
        config = stage.config or {}
        if duplicate_seeds or missing_high_seeds:
            prior_stage = db.scalar(
                select(TournamentStage)
                .where(
                    TournamentStage.tournament_id == stage.tournament_id,
                    TournamentStage.stage_number == stage.stage_number - 1,
                )
            )
            pool_ranks = config.get("entry_pool_ranks") or {}
            # Unstarted brackets with recorded pool finishes (e.g. WC stage 3):
            # rebuild unique 1..N seeds from finish bands when duplicates slipped in.
            if (
                duplicate_seeds
                and stage.status in {"pending", "in_progress"}
                and game_count == 0
                and pool_ranks
                and (config.get("pairing") != "cross_group_play_in")
            ):
                from backend.sim.bracket_seeding import _last_round_seed_map, _rng_for_stage

                selected_with_rank = [
                    (entry, int(pool_ranks[str(entry.team_id)]))
                    for entry in entries
                    if str(entry.team_id) in pool_ranks
                ]
                if len(selected_with_rank) == len(entries):
                    seeding = parse_bracket_seeding_config(config)
                    from_stage = prior_stage if prior_stage is not None else stage
                    seed_map = _last_round_seed_map(
                        db,
                        from_stage,
                        stage,
                        selected_with_rank,
                        start_seed=1,
                        rng=_rng_for_stage(from_stage, stage),
                        shuffle_within_band=seeding.shuffle_within_band,
                        order_band_by_stage_record=seeding.order_band_by_stage_record,
                    )
                    for entry in entries:
                        if entry.team_id in seed_map:
                            entry.seed = seed_map[entry.team_id]
                    seed_values = [entry.seed for entry in entries if entry.seed is not None]
                    duplicate_seeds = len(seed_values) != len(set(seed_values))
                    missing_high_seeds = expected > 0 and any(
                        seed not in seed_values for seed in range(max(expected - 3, 1), expected + 1)
                    )
                    changed = True
            elif prior_stage is not None and prior_stage.format in _POOL_STAGE_FORMATS:
                prior_entries = db.scalars(
                    select(TournamentEntry).where(TournamentEntry.stage_id == prior_stage.id)
                ).all()
                wildcard_team_ids = {entry.team_id for entry in prior_entries}
                wildcard_advancers = [entry for entry in entries if entry.team_id in wildcard_team_ids]
                direct_advancers = [entry for entry in entries if entry.team_id not in wildcard_team_ids]
                if wildcard_advancers and direct_advancers:
                    # Plain: pool wildcards get bottom seeds ordered by prior pool standings.
                    prior_group = db.scalars(
                        select(TournamentGroup)
                        .where(TournamentGroup.stage_id == prior_stage.id)
                        .limit(1)
                    ).first()
                    group_id = prior_group.id if prior_group is not None else prior_entries[0].group_id
                    ordered_wildcards = resolve_group_standings(
                        db,
                        prior_stage,
                        prior_entries,
                        group_id=group_id,
                    )
                    wildcard_rank = {
                        entry.team_id: index + 1
                        for index, entry in enumerate(ordered_wildcards)
                        if entry.team_id in wildcard_team_ids
                    }
                    next_wildcard_seed = expected - len(wildcard_advancers) + 1
                    for entry in sorted(
                        wildcard_advancers,
                        key=lambda row: wildcard_rank.get(row.team_id, row.seed or 999),
                    ):
                        entry.seed = next_wildcard_seed
                        next_wildcard_seed += 1
                    changed = True

        if not _is_multi_elim_format(stage.format, stage.config):
            continue

        eliminated_before_start = (
            stage.status in {"pending", "in_progress"}
            and game_count == 0
            and any(entry.status == "eliminated" for entry in entries)
        )
        if eliminated_before_start:
            changed = _reset_multi_elim_stage(db, stage) or changed
            continue

        if not config.get("me_waves"):
            continue
        from backend.sim.multi_elim_sim import (
            _current_wave_slots,
            _maybe_apply_losers_round_reseed,
            _maybe_apply_play_in_reseed,
            _maybe_apply_winners_round_reseed,
            _me_state,
            ensure_multi_elim_config,
            repair_grand_final_reset_wave,
            repair_skipped_grand_final_resets,
            repair_triple_elim_finals_if_needed,
            rewind_multi_elim_wave_for_incomplete_slots,
        )

        blueprint = load_blueprint_from_config(config)
        ensure_multi_elim_config(db, stage)
        config = stage.config or {}
        blueprint = load_blueprint_from_config(config)
        me_before = dict((config.get("me_state") or {}))
        _maybe_apply_play_in_reseed(db, stage, blueprint, config)
        _maybe_apply_winners_round_reseed(db, stage, blueprint, config)
        _maybe_apply_losers_round_reseed(db, stage, blueprint, config)
        config = stage.config or {}
        if rewind_multi_elim_wave_for_incomplete_slots(stage, blueprint, config):
            changed = True
        config = stage.config or {}
        if dict((config.get("me_state") or {})) != me_before:
            changed = True
        if repair_skipped_grand_final_resets(db, stage, blueprint, config):
            changed = True
            config = stage.config or {}
        if repair_grand_final_reset_wave(db, stage, blueprint, config):
            changed = True
            config = stage.config or {}
        if repair_triple_elim_finals_if_needed(db, stage, blueprint, config):
            changed = True
            config = stage.config or {}
            blueprint = load_blueprint_from_config(config)
        me_state = _me_state(config)
        current_wave_slots = _current_wave_slots(blueprint, config)
        slot_teams = me_state.get("slot_teams") or {}
        slot_winners = me_state.get("slot_winners") or {}
        blocked_current = [
            slot_key
            for slot_key in current_wave_slots
            if _multi_elim_wave_slot_is_blocked(
                slot_key, slot_teams, slot_winners, config=config, blueprint=blueprint
            )
        ]
        wave0 = (config.get("me_waves") or blueprint.waves)[0]
        blocked_wave0 = [
            slot_key
            for slot_key in wave0
            if _multi_elim_wave_slot_is_blocked(
                slot_key, slot_teams, slot_winners, config=config, blueprint=blueprint
            )
        ]
        stuck_current_wave = (
            stage.status == "in_progress"
            and current_wave_slots
            and len(blocked_current) == len(current_wave_slots)
        )
        # Plain: every slot in the current wave is empty with no winner — bracket cannot progress.
        if not blocked_wave0 and not duplicate_seeds and not missing_high_seeds and not stuck_current_wave:
            continue

        structural_reset_needed = duplicate_seeds or missing_high_seeds
        wave_reset_needed = game_count == 0 and (blocked_wave0 or stuck_current_wave)
        if structural_reset_needed or wave_reset_needed:
            changed = _reset_multi_elim_stage(db, stage) or changed

    if changed:
        db.flush()
    return changed


def _reset_multi_elim_stage(db: Session, stage: TournamentStage) -> bool:
    """Wipe multi-elim games and state; reset entries to active for a clean restart."""
    config = dict(stage.config or {})
    for key in ("me_state", "series_wins", "slot_meta"):
        config.pop(key, None)
    stage.config = config
    flag_modified(stage, "config")

    tournament_games = db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage.id)).all()
    purge_games(db, {tournament_game.game_id for tournament_game in tournament_games})

    for entry in db.scalars(select(TournamentEntry).where(TournamentEntry.stage_id == stage.id)).all():
        if entry.status in {"eliminated", "champion"}:
            entry.status = "active"

    stage.status = "pending"
    stage.current_bracket_round = None
    return True


def repair_pending_tournament_pool_games(db: Session) -> bool:
    """Simulate pool games left scheduled (legacy bulk-sim bug)."""
    stages = db.scalars(
        select(TournamentStage).where(TournamentStage.format.in_(_POOL_STAGE_FORMATS))
    ).all()
    changed = False
    for stage in stages:
        if repair_orphaned_pool_games(db, stage):
            changed = True
        if _play_all_pending_pool_games(db, stage, write_logs=False) > 0:
            changed = True
    if changed:
        db.flush()
    return changed


# =============================================================================
# POOL WINS, BRACKET PAIRING & SCHEDULING HELPERS
# =============================================================================

def _pool_stage_wins(db: Session, stage_id: int) -> dict[int, int]:
    """Count regulation tournament wins per team in a pool stage (excludes tiebreakers)."""
    wins: Counter[int] = Counter()
    tournament_games = db.scalars(select(TournamentGame).where(TournamentGame.stage_id == stage_id)).all()
    for tournament_game in tournament_games:
        game = db.get(Game, tournament_game.game_id)
        if game is None or game.status != "final":
            continue
        if game.game_type == "tiebreaker":
            continue
        winner = game.home_team_id if game.home_score > game.away_score else game.away_team_id
        wins[winner] += 1
    return wins


def _active_stage_teams(db: Session, stage: TournamentStage) -> list[Team]:
    """Active entries in seed order as Team objects."""
    entries = db.scalars(
        select(TournamentEntry).where(and_(TournamentEntry.stage_id == stage.id, TournamentEntry.status == "active"))
    ).all()
    teams = [db.get(Team, entry.team_id) for entry in sorted(entries, key=lambda item: item.seed or 999)]
    return [team for team in teams if team is not None]


def _teams_for_bracket_pairing(
    db: Session,
    stage: TournamentStage,
    teams: list[Team],
    round_number: int,
    config: dict,
) -> list[Team]:
    """Reorder teams for pairing when config says better record gets home after R1."""
    home_policy = config.get("home_advantage", "higher_seed")
    if round_number == 1 or home_policy != "better_record_after_round1":
        return teams
    return sort_teams_by_record(teams)


def _split_entry_round_one_pairings(
    db: Session,
    stage: TournamentStage,
    entries: list[TournamentEntry],
    config: dict,
    series_wins: dict,
) -> list[tuple[int, Team, Team]]:
    """Build round-one bracket slots: play-in, standard seeding, or winners/losers split."""
    winners_seeds = int(config.get("winners_seeds", 0))
    entry_by_finish = config.get("entry_by_finish")
    play_in_byes = int(config.get("play_in_byes") or 0)
    round_number = stage.current_bracket_round or 1
    if round_number == 1:
        _ensure_play_in_byes(config, len(entries))
        play_in_byes = int(config.get("play_in_byes") or 0)
    if play_in_byes and round_number == 1:
        teams_by_id = {team.id: team for team in _active_stage_teams(db, stage)}
        pairings = play_in_first_round_pairings(
            entries,
            teams_by_id,
            play_in_byes=play_in_byes,
            mode=divisional_pairing_mode(config),
        )
        slot_meta = config.setdefault("slot_meta", {})
        slots: list[tuple[int, Team, Team]] = []
        for slot_index, (higher_team, lower_team) in enumerate(pairings, start=1):
            slot = _bracket_slot(1, slot_index)
            series_wins[slot] = _initial_series_wins(config, higher_team.id, lower_team.id)
            slot_meta[slot] = {"higher_seed_id": higher_team.id, "lower_seed_id": lower_team.id}
            slots.append((slot_index, higher_team, lower_team))
        return slots
    if config.get("pairing") == "cross_group_play_in" and round_number == 1:
        teams_by_id = {team.id: team for team in _active_stage_teams(db, stage)}
        raw_groups = config.get("entry_pool_groups") or {}
        pool_groups = {int(team_id): str(letter) for team_id, letter in raw_groups.items()}
        pairings = cross_group_play_in_pairings(
            entries,
            teams_by_id,
            middle_ranks=list(config.get("middle_ranks") or []),
            bottom_ranks=list(config.get("bottom_ranks") or []),
            pool_groups=pool_groups,
        )
        slot_meta = config.setdefault("slot_meta", {})
        slots: list[tuple[int, Team, Team]] = []
        for slot_index, (host_team, guest_team) in enumerate(pairings, start=1):
            slot = _bracket_slot(1, slot_index)
            series_wins[slot] = _initial_series_wins(config, host_team.id, guest_team.id)
            slot_meta[slot] = {"higher_seed_id": host_team.id, "lower_seed_id": guest_team.id}
            slots.append((slot_index, host_team, guest_team))
        return slots
    if not entry_by_finish or not winners_seeds or round_number != 1:
        teams_by_id = {team.id: team for team in _active_stage_teams(db, stage)}
        ordered_entries = sorted(entries, key=lambda entry: entry.seed or 999)
        seeded_teams = [teams_by_id.get(entry.team_id) for entry in ordered_entries]
        seeded_teams = [team for team in seeded_teams if team is not None]
        pairings = _round_one_seed_pairings(seeded_teams, config)
        slot_meta = config.setdefault("slot_meta", {})
        slots: list[tuple[int, Team, Team]] = []
        for slot_index, (higher_team, lower_team) in enumerate(pairings, start=1):
            slot = _bracket_slot(1, slot_index)
            series_wins[slot] = _initial_series_wins(config, higher_team.id, lower_team.id)
            slot_meta[slot] = {"higher_seed_id": higher_team.id, "lower_seed_id": lower_team.id}
            slots.append((slot_index, higher_team, lower_team))
        return slots

    winners_entries = [entry for entry in entries if (entry.seed or 999) <= winners_seeds]
    losers_entries = [entry for entry in entries if (entry.seed or 0) > winners_seeds]
    winners_teams = [db.get(Team, entry.team_id) for entry in winners_entries]
    losers_teams = [db.get(Team, entry.team_id) for entry in losers_entries]
    winners_teams = [team for team in winners_teams if team is not None]
    losers_teams = [team for team in losers_teams if team is not None]

    # Plain: winners / losers bands each get R1 seed pairings (NCAA when reseed off).
    slots: list[tuple[int, Team, Team]] = []
    slot_index = 1
    for home_team, away_team in _round_one_seed_pairings(winners_teams, config):
        slot = _bracket_slot(1, slot_index)
        series_wins[slot] = _initial_series_wins(config, home_team.id, away_team.id)
        slots.append((slot_index, home_team, away_team))
        slot_index += 1
    for home_team, away_team in _round_one_seed_pairings(losers_teams, config):
        slot = _bracket_slot(1, slot_index)
        series_wins[slot] = _initial_series_wins(config, home_team.id, away_team.id)
        slots.append((slot_index, home_team, away_team))
        slot_index += 1
    return slots


def _round_one_seed_pairings(teams: list[Team], config: dict) -> list[tuple[Team, Team]]:
    """R1 seed pairings: NCAA locked slots when reseed off; else 1vN / divisional."""
    mode = divisional_pairing_mode(config)
    seeding = parse_bracket_seeding_config(config)
    if not seeding.reseed_each_round and not mode:
        return locked_bracket_pairings(teams)
    return division_aware_bracket_pairings(teams, mode=mode)


def _seed_pairings(teams: list[Team]) -> list[tuple[Team, Team]]:
    """Classic bracket seeding: 1 vs N, 2 vs N-1, etc."""
    return standard_bracket_pairings(teams)


def _stage_date(stage: TournamentStage, round_number: int):
    """Synthetic calendar date for a tournament round (October base + round offset)."""
    tournament = stage.tournament
    base_date = timedelta(days=round_number - 1)
    season = tournament.season if tournament is not None else date.today().year
    return date(season, 10, 1) + base_date

